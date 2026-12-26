"""
Score "is this listing what the buyer wanted?" against a labelled test set.

    python -m gp_price_intel.evaluation.listing_match
    python -m gp_price_intel.evaluation.listing_match --errors

The rules baseline is not a re-implementation: every title goes through the real
eBay adapter (with a canned HTTP response) and the real ``ProductMatcher``. Any
other judge can be scored on the same rows by passing a different ``Judge``.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
from collections import Counter
from collections.abc import Awaitable, Callable
from enum import Enum
from pathlib import Path
from typing import ClassVar

import httpx
from pydantic import BaseModel

from gp_price_intel.adapters.ebay import EbayAdapter
from gp_price_intel.catalog.repository import CatalogRepository
from gp_price_intel.config import DATA_DIR, Settings
from gp_price_intel.domain.models import MatchKind, SearchScope
from gp_price_intel.matching.matcher import ProductMatcher
from gp_price_intel.normalize.confirmation import filter_variants

DEFAULT_DATASET = DATA_DIR / "eval" / "listing_match.csv"


class Label(str, Enum):
    RIGHT = "right"  # the product the buyer asked for
    CLOSE = "close"  # same model, but a stated difference or an unstated key detail
    WRONG = "wrong"  # should not be shown for this search


class Case(BaseModel):
    id: str
    search: str
    title: str
    label: Label
    why: str
    reviewed: bool
    category: str
    language: str
    marketplace_condition: str
    any_colour: bool
    include_used: bool
    target_variant_id: str


Judge = Callable[[Case], Awaitable[Label]]


def load_cases(path: Path = DEFAULT_DATASET) -> list[Case]:
    # utf-8-sig: the file carries a BOM so spreadsheets show non-Latin titles correctly.
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return [Case.model_validate(row) for row in csv.DictReader(handle)]


class RulesJudge:
    """The app's current behaviour on one live eBay listing."""

    _LABELS: ClassVar[dict[MatchKind, Label]] = {
        MatchKind.IDENTICAL: Label.RIGHT,
        MatchKind.SIMILAR: Label.CLOSE,
        MatchKind.DIFFERENT: Label.WRONG,
        MatchKind.UNMATCHED: Label.WRONG,
    }

    def __init__(self, catalog: CatalogRepository | None = None) -> None:
        self.catalog = catalog or CatalogRepository()
        self.matcher = ProductMatcher(self.catalog)
        self.settings = Settings(ebay_app_id="offline", ebay_cert_id="offline")

    def scope(self, case: Case) -> SearchScope:
        """The scope the app holds once the buyer has confirmed the target build."""
        target = self.catalog.get_variant(case.target_variant_id)
        if target is None:
            raise ValueError(f"{case.id}: unknown variant {case.target_variant_id!r}")
        family = self.catalog.get_family(target.family_id)
        category = self.catalog.get_category(family.category_id)
        constraints = {
            key: target.attribute(key)
            for key in [*category.identity_keys, *category.optional_keys]
            if target.attribute(key) is not None and not (key == "colour" and case.any_colour)
        }
        variants = filter_variants(self.catalog.list_variants(family.id), constraints)
        return SearchScope(
            family_id=family.id,
            constraints=constraints,
            unconstrained_keys=["colour"] if case.any_colour else [],
            variant_ids=[variant.id for variant in variants],
        )

    async def __call__(self, case: Case) -> Label:
        scope = self.scope(case)
        transport = httpx.MockTransport(lambda request: self._respond(request, case))
        async with httpx.AsyncClient(transport=transport) as client:
            adapter = EbayAdapter(catalog=self.catalog, settings=self.settings, client=client)
            offers = await adapter.search(scope, "TR", include_used=case.include_used)
        if not offers:
            return Label.WRONG  # dropped before matching, e.g. used when new was asked for
        return self._LABELS[self.matcher.match(offers, scope)[0].match_kind]

    @staticmethod
    def _respond(request: httpx.Request, case: Case) -> httpx.Response:
        if request.url.path.endswith("/oauth2/token"):
            return httpx.Response(200, json={"access_token": "offline", "expires_in": 3600})
        item = {
            "itemId": case.id,
            "title": case.title,
            "itemWebUrl": "https://example.com/item",
            "price": {"value": "1000", "currency": "USD"},
            "condition": case.marketplace_condition or None,
        }
        return httpx.Response(200, json={"itemSummaries": [item]})


class Result(BaseModel):
    case: Case
    predicted: Label

    @property
    def correct(self) -> bool:
        return self.case.label == self.predicted


class Report(BaseModel):
    results: list[Result]

    def count(self, actual: Label, predicted: Label) -> int:
        return sum(r.case.label == actual and r.predicted == predicted for r in self.results)

    def actual(self, label: Label) -> int:
        return sum(r.case.label == label for r in self.results)

    @property
    def correct(self) -> int:
        return sum(r.correct for r in self.results)

    @property
    def errors(self) -> list[Result]:
        return [r for r in self.results if not r.correct]

    def by(self, field: str) -> dict[str, tuple[int, int]]:
        """``{value: (correct, total)}``, weakest first."""
        totals = Counter(getattr(r.case, field) for r in self.results)
        hits = Counter(getattr(r.case, field) for r in self.results if r.correct)
        ordered = sorted(totals, key=lambda key: (hits[key] / totals[key], key))
        return {key: (hits[key], totals[key]) for key in ordered}


async def evaluate(judge: Judge, cases: list[Case]) -> Report:
    return Report(results=[Result(case=case, predicted=await judge(case)) for case in cases])


def _share(part: int, whole: int) -> str:
    return f"{part}/{whole} ({part / whole:.0%})" if whole else "0/0"


def format_report(report: Report, *, show_errors: bool = False) -> str:
    wrong = report.actual(Label.WRONG)
    as_right = report.count(Label.WRONG, Label.RIGHT)
    as_close = report.count(Label.WRONG, Label.CLOSE)
    right = report.actual(Label.RIGHT)
    total = len(report.results)
    majority = max(report.actual(label) for label in Label)
    lines = [
        f"Correct overall:                 {_share(report.correct, total)}",
        f"  always guessing one label:     {_share(majority, total)}",
        f"Wrong products shown as right:   {_share(as_right, wrong)}",
        f"Wrong products shown at all:     {_share(as_right + as_close, wrong)}",
        f"Right products recognised:       {_share(report.count(Label.RIGHT, Label.RIGHT), right)}",
        f"Right products hidden:           {_share(report.count(Label.RIGHT, Label.WRONG), right)}",
        f"Labels checked by a person:      {_share(sum(r.case.reviewed for r in report.results), total)}",
        "",
        "actual \\ predicted" + "".join(f"{label.value:>8}" for label in Label),
    ]
    for actual in Label:
        cells = "".join(f"{report.count(actual, predicted):>8}" for predicted in Label)
        lines.append(f"{actual.value:<18}{cells}")
    for field in ("category", "language"):
        lines += ["", f"By {field}:"]
        lines += [f"  {key:<14}{_share(*counts)}" for key, counts in report.by(field).items()]
    if show_errors:
        lines += ["", "Mistakes:"]
        lines += [
            f"  {r.case.id:<9}{r.case.label.value:>6} -> {r.predicted.value:<6} {r.case.title}  [{r.case.why}]"
            for r in report.errors
        ]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Score listing matching on the labelled test set.")
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--errors", action="store_true", help="list every mistake")
    args = parser.parse_args()
    report = asyncio.run(evaluate(RulesJudge(), load_cases(args.dataset)))
    print(format_report(report, show_errors=args.errors))


if __name__ == "__main__":
    main()
