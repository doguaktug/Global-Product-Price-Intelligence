"""The labelled listing test set stays well-formed and scoreable."""

from __future__ import annotations

import pytest

from gp_price_intel.catalog.repository import CatalogRepository
from gp_price_intel.evaluation.listing_match import (
    Case,
    Label,
    Report,
    Result,
    RulesJudge,
    evaluate,
    format_report,
    load_cases,
)


def _case(case_id: str) -> Case:
    return next(case for case in load_cases() if case.id == case_id)


def test_dataset_rows_are_unique_and_point_at_real_builds() -> None:
    cases = load_cases()
    catalog = CatalogRepository()

    assert len({case.id for case in cases}) == len(cases)
    assert len({(case.search, case.title) for case in cases}) == len(cases)
    assert {case.label for case in cases} == set(Label)
    assert all(catalog.get_variant(case.target_variant_id) for case in cases)
    assert all(case.title.strip() and case.why.strip() for case in cases)


def test_any_colour_scope_leaves_colour_open() -> None:
    scope = RulesJudge().scope(_case("s25p-01"))

    assert "colour" not in scope.constraints
    assert scope.constraints["storage_gb"] == 256


@pytest.mark.asyncio
async def test_rules_judge_runs_the_real_pipeline() -> None:
    judge = RulesJudge()

    assert await judge(_case("s26u-01")) == Label.RIGHT
    assert await judge(_case("s26u-11")) == Label.WRONG  # S26+ is not an Ultra
    assert await judge(_case("s26u-20")) == Label.WRONG  # used, buyer asked for new


@pytest.mark.asyncio
async def test_any_judge_can_be_scored() -> None:
    async def always_right(case: Case) -> Label:
        return Label.RIGHT

    cases = [_case("s26u-01"), _case("s26u-13")]
    report = await evaluate(always_right, cases)

    assert report.correct == 1
    assert report.count(Label.WRONG, Label.RIGHT) == 1
    assert [result.case.id for result in report.errors] == ["s26u-13"]


def test_report_handles_a_label_with_no_rows() -> None:
    report = Report(results=[Result(case=_case("s26u-01"), predicted=Label.RIGHT)])

    assert "Wrong products shown as right:   0/0" in format_report(report)
