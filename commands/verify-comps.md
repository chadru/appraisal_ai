# Skill: Verify Comparable Sales Against Public Records

Verify every comparable sale against primary public-record sources BEFORE it goes
into an adjustment grid or narrative. Data aggregators (CoStar, MLS exports,
listing sites) are secondary sources and are routinely wrong.

**Real-world hit rate that motivated this skill:** in one 8-comp commercial land
set, aggregator data contained — a sale with NO public record (wrong parcel
number; buyer never took title), a phantom "flip" that never happened, a price
$24,302 different from the recorded deed, an improved building sale mis-filed in
a LAND export, and land-area errors up to 4x. **Five of eight comps had a
material error.** Assume yours do too until verified.

---

## The three-part complete file

Every comparable in the workfile should hold all three, each from its own source:

| Part | Source | What it proves |
|---|---|---|
| Aggregator sheet (CoStar/MLS) | subscription export | the starting claim |
| **Assessor parcel card** | county assessor (authoritative for parcel facts) | legal, acreage, owner, land-use class, sale history |
| **Recorded deed** | county clerk & recorder | parties, legal description, and the PRICE |

A comp missing the deed or the assessor card is an unverified claim, not a comp.

## Step 1 — Assessor card vs. aggregator

For each comp, pull the county assessor record by parcel number and compare:

- **Acreage/SF** — recompute $/SF from the assessor area, not the aggregator's.
  (Aggregator area fields are the most common error; errors of 4x observed.)
- **Sale date** — assessor usually records the DEED date; aggregators mix
  contract/recording dates (off by days).
- **Sale history** — two sales within days of each other on one parcel is a red
  flag: double escrow, assignment, correction deed, or aggregator duplicate.
  Read both deeds before citing either price.
- **Land-use classification vs. zoning** — the assessor's tax classification
  (e.g. "Dry Farm", "Tract") is NOT zoning. Verify zoning separately with the
  governing jurisdiction (city vs. unincorporated county matters — check
  boundary layers first, then the jurisdiction's own zoning map/GIS).
- **Qualified-sale flag** — many assessors flag sales qualified/unqualified
  (e.g. `qu_flg` Q/U). An unqualified flag means the assessor did not treat it
  as a market transaction — find out why before relying on it.

## Step 2 — Deed verification

Pull the recorded deed (reception/document number is usually on the assessor
card or the aggregator sheet — aggregator "Document Number" is typically the
county reception number).

- **Price from the documentary/transfer fee.** In Colorado the state documentary
  fee is $0.01 per $100, so **implied price = doc fee ÷ 0.0001** (e.g. fee
  $363.73 → $3,637,300). Other states have their own transfer-tax rates —
  parameterize. Treat the implied price as strong primary evidence, **not an
  automatic override**: before concluding a discrepancy, reconcile (a) fee
  exemptions and declaration-based filings (states carve out exempt transfer
  classes), (b) whether the deed conveys MORE parcels than the comp (fee covers
  the whole consideration), and (c) non-cash consideration. When the aggregator
  and the reconciled doc-fee price still disagree, report both figures and the
  discrepancy — the appraiser decides which governs.
- **Legal description** — confirm WHICH parcels the deed conveys. A single deed
  can convey multiple lots (blended price!), and the aggregator may attribute
  the price to only one of them.
- **Grantor/grantee vs. aggregator "recorded/true buyer"** — and note
  addresses. Two different buyer LLCs registered at the SAME office suite,
  buying adjacent lots from one seller on the same day with sequential
  reception numbers is a strong **related-disposition indicator** — flag it,
  document the evidence (Secretary of State business registry when relatedness
  matters), and let the appraiser decide whether the sales are independent
  comps or one disposition event.

## Step 3 — Screening rules (apply to every set)

- **Flag "Allocated" prices** — portfolio/multi-property allocations are
  usually accounting artifacts rather than negotiated market prices. Flag them
  with the allocation evidence; inclusion or exclusion is the appraiser's call.
- **Catch improved sales in land exports** — read the transaction notes; if
  they describe a building and a $/SF-of-building price, it is not a land comp
  no matter what export it arrived in.
- **Related-party sellers/buyers** — disclose; anchor-tenant sales (grocery
  pads etc.) are classically non-market.
- **PDF detail sheets beat spreadsheet exports** when they conflict — export
  pipelines mangle areas and dates more often than rendered reports.
- **Traffic counts:** use agency sources (DOT/city/county count programs), not
  aggregator or developer site-plan figures (site-plan ADTs are usually
  build-out projections). When counts conflict: same road AND segment first →
  most recent → corroborated beats lone outlier → bidirectional-to-
  bidirectional → sanity-check against neighboring segments.

## Step 4 — Evidence in the file

For each verified fact, keep the evidence, not just the conclusion:

- Save the assessor card (county print view → PDF) into the comp's folder.
- Save the deed PDF.
- For GIS-verified facts (zoning, jurisdiction), save the query and its
  verbatim response with the source URL and retrieval date.
- Keep EXCLUDED comps in an `EXCLUDED/` folder with a one-line basis — a
  reviewer who asks "why isn't sale X in here?" gets a documented answer.

## Output

Produce/maintain in `Comparables/`:
- `_VERIFICATION.md` — per-comp table: aggregator claim vs. assessor vs. deed,
  with discrepancies called out and resolved values marked authoritative.
- Per-comp folders: aggregator sheet + assessor card + deed + `_RECORD CARD.md`.
- Flag, do not silently fix: where sources disagree, show both and state which
  governs and why. Comp selection and weighting remain the appraiser's.
