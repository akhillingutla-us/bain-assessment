# Bain Web Data — la Madeleine Technical Assessment

**Akhil Lingutla** · Submission for Web Data Operations Specialist role
Contact: akhil.lingutla@gmail.com · GitHub: [@akhillingutla-us](https://github.com/akhillingutla-us)

---

## What's in this repo

| File | Purpose |
|------|---------|
| `extract_locations.py` | Step 1 — Pull all la Madeleine locations into a spec-compliant CSV |
| `associate_reviews.py` | Step 2 — Join Google Reviews to locations via a 3-stage match |
| `compute_insights.py`  | Step 3 — Exploratory analysis that drove the slide |
| `insights.pptx`        | Step 3 — Single-slide insight deliverable |
| `data/output/locations.csv` | 87 la Madeleine US locations, spec fields only |
| `data/output/reviews_with_locations.csv` | 41,570 reviews tagged with `storeID` and `match_stage` |
| `data/output/_unmatched.csv` | 7,860 reviews that couldn't be matched (kept for inspection) |

---

## Quick start

The provided `googleReview.csv` should be placed in `data/input/` before running.

\`\`\`bash
pip install -r requirements.txt
python extract_locations.py
python associate_reviews.py
python compute_insights.py
\`\`\`

Each script is independent and can be re-run on demand. The two scripts that fetch from `lamadeleine.com` need an unblocked outbound IP — most cloud and CI environments are 403'd by the site's CDN. Local machines work fine. (See **Operational notes** below.)

Tested on Python 3.11 / pandas 2.3 / requests 2.32.

---

## Step 1 — Locations CSV

### Approach

The la Madeleine locations page is a JavaScript-rendered SPA — fetching the raw HTML returns essentially nothing useful. Rather than spinning up a headless browser, I inspected the page's network traffic and found the underlying data source:

```
https://lamadeleine.com/wp-json/wp/v2/restaurant-locations?per_page=150
```

This is a public WordPress REST endpoint (no auth required) that returns all 87 location records in a single call. Every field the spec asks for is nested under `acf.locationHero` in each record (`storeName`, `addressLine1`, `addressLine2`, `city`, `state`, `zip`, `id`).

Hitting an API directly is faster, more reliable, and produces structured output without any HTML parsing fragility. It also makes the quarterly re-run trivial — no headless browser to maintain, no DOM selectors to update if the page redesigns.

### Output

`data/output/locations.csv` — 87 rows, exactly the spec fields in the spec order:

```
locationName, postalCode, streetAddress, streetAddress2, fullAddress, city, state, storeID
```

### Data quality notes (la Madeleine source)

These issues exist in la Madeleine's source data. Surfacing them rather than silently masking them:

1. **Duplicate storeID**: Mt. Juliet (TN) and Gates of Prosper (TX) both carry storeID `35263`. Logged as a warning at extraction time; not deduped because both are valid distinct locations.
2. **Inconsistent state field**: Source mixes full names (`"Texas"`) and 2-letter codes (`"TX"`) for the same state. Extractor normalizes to 2-letter codes.
3. **Trailing whitespace in storeName**: Some entries (e.g., `"Montfort "`, `"Spring "`) have trailing spaces. Extractor strips these.
4. **Multi-era storeID format**: Source contains 3-digit zero-padded legacy IDs (`001`, `019`, `027`), small unpadded IDs (`52`, `155`, `247`), and modern 5-digit IDs (`35248`, `35263`). Likely the result of CMS migrations.
5. **Source CMS typo**: One location is named `"Fountains at Farrah"` in the la Madeleine API; the actual venue is `"Fountains at Farah"` (one R, as appears in Google Reviews). Preserved verbatim — it's not the extractor's job to silently correct upstream typos.

---

## Step 2 — Joining reviews to locations

### Approach

49,430 review rows need to be tagged with the right `storeID`. Three matching strategies in descending order of confidence:

| Stage | Strategy | Confidence |
|-------|----------|------------|
| **A** | Parse `lamadeleine.com/locations/<slug>` from the review's `website` field, exact-match on slug | High |
| **B** | Match on `(postalCode + leading street number)` after backfilling missing fields from `fullAddress` | Medium |
| **C** | Match on phone number normalized to digits-only | Lower |

Each matched review is tagged with the stage that produced the match, so any downstream consumer can audit by confidence.

The key insight in Stage B: rather than fight the `N`/`North`/`Blvd`/`Boulevard` normalization mess, I match on **(ZIP + street number)** alone. ZIP plus street number is functionally a unique key — collisions are extremely rare — and it sidesteps the abbreviation problem entirely.

### Results

```
Stage A (slug match):           32,232  (65.2%)
Stage B (ZIP + street number):   9,338  (18.9%)
Stage C (phone digits):              0  (0.0%)
UNMATCHED:                       7,860  (15.9%)
```

84.1% match rate, all 7,860 unmatched rows preserved in `data/output/_unmatched.csv` for inspection.

**Why Stage C caught zero matches:** the unmatched phones genuinely aren't in la Madeleine's API — they're either airport general numbers (DFW), closed-location holdovers, or other-business phones that Google Places attributes to la Madeleine. This is a true negative, not a bug. Stage C stays in the code as defensive logic for future quarterly runs where the data may shift.

### Unmatched analysis
 
**How the investigation was conducted.** The first thing I checked was the cardinality of the unmatched set. Grouping the 7,860 rows by `fullAddress` showed they collapse to just **11 unique addresses** — meaning the residual is concentrated, not scattered, and the investigation reduces from 7,860 row-level checks to 11 address-level checks.
 
For each of the 11 addresses, I examined four signals from the unmatched row — `fullAddress`, `phone`, `website`, and the row count — and then cross-referenced each one against la Madeleine's 87-location API output, searching for near-matches on (city, ZIP, street name, street number). The match outcome put each address into one of three buckets:
 
- **No near-match found in la Madeleine's API** → likely a closed location that Google still has listed
- **Clear near-match in API but addresses differ** → same physical store, different address attribution between Google and la Madeleine
- **Near-match with one differing field** (off-by-one street number, different ZIP) → address variant or upstream data quality issue
I deliberately did not force-match anything. Each unmatched row has a documented reason it didn't join, and that's more valuable than a 100% join rate built on guesses.
 
### The 11 addresses, categorized
 
1. **Closed locations still appearing on Google (~3,000 rows).** No corresponding entry exists in la Madeleine's current API. Examples: Cedar Park (3419 El Salido Pkwy), Lubbock (4210 82nd St), Phoenix Luhrs Tower (11 W Jefferson). Active Google listings, no longer in the CMS.
2. **Same store, different address attribution (~4,800 rows).** Clear near-match in la Madeleine's API, but Google and la Madeleine disagree on what street to call it. Most notably DFW Airport: Google lists the airport's general address (2400 Aviation Dr); la Madeleine's CMS lists the kiosk's actual location (3200 E. Airfield Dr). Same physical store, two valid addresses.
3. **Address variants and ZIP mismatches (~60 rows).** Near-match exists in the API but a single field disagrees. Tulsa Hills appears at ZIP 74132 in Google vs 74107 in la Madeleine; Tanglewood at 5895 San Felipe vs 5885. Likely Google Places data quality issues.
For portfolio-level sentiment analysis, 84% match coverage is sufficient and the residual is fully documented. Manual mapping would be appropriate if the use case requires 100% coverage — the categorization above tells whoever takes that on exactly which rows fall into which bucket.

---

## Step 3 — Insight slide

### Headline finding

**la Madeleine ratings have declined systematically since 2020.**

- **−0.24** weighted-average rating drop (2020-2021 vs 2024-2025)
- **28 of 31** stores meeting the sample-size threshold show a decline
- 2025 average (4.10★) sits **below** the pre-COVID 2018 baseline (4.20★) — rules out pure pandemic-bump reversion

### How the analysis was built

`compute_insights.py` walks through the analysis step-by-step in the order I actually ran it: data shape → time pattern → outlier-vs-systemic test → magnitude (simple vs weighted average) → COVID confounder check → worst decliners. The script ends with a `WHAT MADE IT ONTO THE SLIDE` section showing how each on-slide number traces back to the analysis.

Run it to reproduce every figure on the slide:

```bash
python compute_insights.py
```

### Why this insight, not another

I considered three other framings before committing:
- *"Texas concentration"* — true (29 of 36 reviewed stores in TX) but not actionable.
- *"Top vs bottom store gap"* — single-store outliers, not a portfolio finding.
- *"Format mix" (airport vs neighborhood)* — no airport reviews matched in our data, so the comparison can't be made cleanly.

The decline finding wins on three criteria: magnitude (0.24 stars on a 5-star scale is real), breadth (90% of qualifying stores moving the same direction is hard to dismiss), and actionability (a consulting team analyzing competitive sentiment would want to know this).

### Methodology choices, defended

- **Two-year windows** (2020-2021 vs 2024-2025) — single-year windows would drop the qualifying-stores count below 15 and inflate noise; longer windows would dilute recency.
- **≥50 reviews per store per window threshold** — below this a single review can swing the per-store average by 0.05+ stars.
- **Weighted average rather than simple average** — a 0.5-star drop at a 1,500-review store is more meaningful than the same drop at a 50-review store. Simple average gave −0.32; weighted gave −0.24. Reporting the more conservative (weighted) figure.

---

## Step 4 — XPaths and Regex

Targets the la Madeleine locator results page after a search:
`https://lamadeleine.com/locations` (search a ZIP, e.g., `75201`).

Each location card uses BEM-style class names (`location__name`, `location__hours`, etc.). The XPaths below use `contains(@class, ...)` rather than exact equality so they remain valid if additional classes are appended in future markup changes.

### XPaths (return all cards on the page)

| Field | XPath |
|-------|-------|
| `locationName` | `//div[contains(@class, "location__name")]` |
| `hours`        | `//p[contains(@class, "location__hours")]` |
| `phoneNumber`  | `//div[contains(@class, "location__phone")]/a` |
| `distance`     | `//div[contains(@class, "location__distance")]` |
| Directions href (for lat/lng) | `//p[contains(@class, "location__directions")]/a/@href` |

Verified live with Chrome DevTools `$x(...)`. Each XPath returned 6 nodes for a 75201 search, matching the 6 visible cards.

### Regex for Latitude / Longitude

The Get Directions href has the format:
`https://www.google.com/maps/dir/?api=1&destination=LAT,LNG`

To extract both coordinates:

```python
import re
PATTERN = r"destination=(-?\d+\.\d+),(-?\d+\.\d+)"

m = re.search(PATTERN, href)
if m:
    latitude  = float(m.group(1))   # e.g.,  32.7875067
    longitude = float(m.group(2))   # e.g., -96.7975695
```

Pattern notes:
- Anchored on `destination=` so it won't accidentally match other decimal pairs in the URL.
- `-?` allows the leading minus sign required for US longitudes (continental US: roughly −67 to −125) and for southern-hemisphere latitudes if la Madeleine ever expands.
- Two capture groups: latitude first, longitude second (per Google Maps URL convention).

---

## Operational notes

### IP blocking

Both `extract_locations.py` and `associate_reviews.py` make HTTP calls to `lamadeleine.com`. The site's CDN aggressively blocks cloud and datacenter IPs with HTTP 403 (verified during testing in cloud sandbox environments (AWS-class IPs returned 403)). Residential IPs work without issue.

For production quarterly runs, this means either:
- Run from an unblocked IP (residential, mobile, or whitelisted with la Madeleine), or
- Route through a residential proxy

The scripts will surface a clear `403` error if the IP is blocked, rather than failing silently.

### Project layout

```
bain-assessment/
├── README.md                    ← this file
├── requirements.txt
├── extract_locations.py         ← Step 1
├── associate_reviews.py         ← Step 2
├── compute_insights.py          ← Step 3 analysis
├── insights.pptx                ← Step 3 deliverable
└── data/
    ├── input/
    │   └── googleReview.csv     ← provided
    └── output/
        ├── locations.csv         ← 87 rows, spec fields only
        ├── reviews_with_locations.csv  ← 41,570 matched reviews
        └── _unmatched.csv        ← 7,860 unmatched, for inspection
```

Files prefixed with `_` (like `_unmatched.csv`) are diagnostic outputs, not deliverables.