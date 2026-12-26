# Listing-match evaluation

Question scored: **is this marketplace listing what the buyer asked for?**

```bash
python -m gp_price_intel.evaluation.listing_match            # scores
python -m gp_price_intel.evaluation.listing_match --errors   # plus every mistake
```

## Test set

`data/eval/listing_match.csv`: 167 search/listing pairs over 12 products (phones, laptops, tablets) in 7 languages.

| Label | Meaning | Rows |
| --- | --- | --- |
| `right` | The product asked for. Nothing in the title contradicts the search. | 45 |
| `close` | Same model, but a stated difference (storage, memory, colour, chip, size, radio, region, carrier lock), or a key detail is not stated. | 46 |
| `wrong` | Should not be shown for this search: another model, an accessory, a part, an empty box, a broken or locked device, or a used one when the buyer wants new. | 76 |

"Key detail" means storage always, colour if the buyer chose one, memory and chip on laptops, and Wi-Fi/cellular on tablets.

## Baseline: current rules

Each title goes through the real `EbayAdapter` (canned HTTP response) and `ProductMatcher`. `identical` counts as `right`, `similar` as `close`, `unmatched` or filtered out as `wrong`.

| Measure | Result |
| --- | --- |
| Correct overall | 87/167 (52%) |
| Always guessing `wrong` | 76/167 (46%) |
| Wrong products shown as right | 25/76 (33%) |
| Wrong products shown at all | 43/76 (57%) |
| Right products recognised | 37/45 (82%) |
| Right products hidden | 3/45 (7%) |

| actual \ predicted | right | close | wrong |
| --- | --- | --- | --- |
| **right** | 37 | 5 | 3 |
| **close** | 5 | 17 | 24 |
| **wrong** | 25 | 18 | 33 |

## Limits

- **Draft labels.** The titles and labels were AI-drafted; the `reviewed` column says which a person has checked (currently none).
- **Written titles, not collected ones.** They imitate marketplace wording and were written after reading the matcher, with hard cases deliberately over-represented. Use the scores to compare judges on the same rows, not as an estimate of accuracy on live eBay traffic.
- **Title and condition only.** Seller-filled aspects, price and images are not in the rows, so a judge that uses them gets no credit here.
- **Catalog-bound.** The matcher can only label builds that exist in the catalog, so much of the `close` → `wrong` cell is real builds the catalog does not list.
- **Do not tune on these rows.** Rules or models adjusted against them need fresh rows to be scored fairly.
