"""
Associate Google Reviews with la Madeleine locations.

Joins each review row in googleReview.csv to a la Madeleine storeID by
trying multiple match strategies in order of confidence:

  Stage A -- slug match: parse 'website' for /locations/<slug>
  Stage B -- (ZIP + street number) match
  Stage C -- phone match (lowest confidence)

Each match is labeled with the stage that produced it. Unmatched rows are
written to data/output/_unmatched.csv for inspection.

Usage:
    python associate_reviews.py

Author: Akhil Lingutla
"""
import logging
import re
import sys
from pathlib import Path

import pandas as pd
import requests

REVIEWS_PATH = Path("data/input/googleReview.csv")
OUTPUT_PATH = Path("data/output/reviews_with_locations.csv")
UNMATCHED_PATH = Path("data/output/_unmatched.csv")
API_URL = "https://lamadeleine.com/wp-json/wp/v2/restaurant-locations"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger(__name__)


def fetch_locations_with_slugs() -> pd.DataFrame:
    """Re-fetch the API to get slugs alongside storeIDs.

    The deliverable locations.csv intentionally excludes the slug per spec
    ('exclude any extra data fields'). For the join we need the slug, so
    we re-fetch here. One extra HTTP call, ~1 second.
    """
    log.info("Fetching location metadata from API for slug join")
    resp = requests.get(
        API_URL,
        params={"per_page": 150},
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
        timeout=30,
    )
    resp.raise_for_status()
    records = resp.json()

    rows = []
    for r in records:
        hero = r.get("acf", {}).get("locationHero")
        if not hero:
            continue
        rows.append({
            "slug": r.get("slug", ""),
            "storeID": str(hero.get("id") or "").strip(),
            "locationName": (hero.get("storeName") or "").strip(),
            "streetAddress": (hero.get("addressLine1") or "").strip(),
            "postalCode": (hero.get("zip") or "").strip(),
            "phone": (hero.get("phone") or "").strip(),
        })
    df = pd.DataFrame(rows)
    log.info("Loaded %d locations with slug metadata", len(df))
    return df


SLUG_RE = re.compile(r"lamadeleine\.com/locations/([^/?#]+)")
LEADING_NUMBER_RE = re.compile(r"^(\d+)")
PHONE_DIGITS_RE = re.compile(r"\D+")


def extract_slug(website: str) -> str:
    """Pull the location slug from a la Madeleine website URL."""
    if not isinstance(website, str):
        return ""
    m = SLUG_RE.search(website)
    return m.group(1) if m else ""


def extract_street_number(address: str) -> str:
    """Pull leading digits from a street address."""
    if not isinstance(address, str):
        return ""
    m = LEADING_NUMBER_RE.match(address.strip())
    return m.group(1) if m else ""


def normalize_phone(phone: str) -> str:
    """Reduce a phone string to 10 digits, stripping country code."""
    if not isinstance(phone, str) or not phone:
        return ""
    digits = PHONE_DIGITS_RE.sub("", phone)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    return digits if len(digits) == 10 else ""


def match_reviews_to_locations(reviews: pd.DataFrame, locations: pd.DataFrame) -> pd.DataFrame:
    """Run the staged join and return reviews enriched with storeID + match_stage."""

    # Build lookup tables once (O(N+M) instead of O(N*M))
    slug_to_id = dict(zip(locations["slug"], locations["storeID"]))

    locations["zip_str"] = locations["postalCode"].astype(str).str.strip()
    locations["street_num"] = locations["streetAddress"].apply(extract_street_number)
    zipnum_to_id = dict(zip(
        locations["zip_str"] + "|" + locations["street_num"],
        locations["storeID"]
    ))

    locations["phone_digits"] = locations["phone"].apply(normalize_phone)
    valid_phones = locations[locations["phone_digits"] != ""]
    phone_to_id = dict(zip(valid_phones["phone_digits"], valid_phones["storeID"]))

    # Pre-compute review-side keys
    review_slugs = reviews["website"].apply(extract_slug)
    review_zips = (
        reviews["postalCode"].fillna("").astype(str)
        .str.replace(r"\.0$", "", regex=True).str.strip()
    )
    review_street_nums = reviews["streetAddress"].fillna("").apply(extract_street_number)
    # Backfill from fullAddress if structured fields are empty.
    # Critical: the ZIP regex matches the LAST 5-digit sequence (which is always
    # the ZIP in US address format), not the first. Without `findall(...)[-1]`,
    # we'd grab a 5-digit street number like "14028" as the ZIP.
    review_street_nums_fallback = reviews["fullAddress"].fillna("").apply(extract_street_number)
    review_street_nums = review_street_nums.where(review_street_nums != "", review_street_nums_fallback)

    def last_zip(addr: str) -> str:
        if not isinstance(addr, str):
            return ""
        zips = re.findall(r"\b(\d{5})(?:-\d{4})?\b", addr)
        return zips[-1] if zips else ""

    zip_in_address = reviews["fullAddress"].fillna("").apply(last_zip)
    review_zips = review_zips.where(review_zips != "", zip_in_address)
    review_phones = reviews["phone"].apply(normalize_phone)

    store_ids, stages = [], []
    for slug, zp, sn, ph in zip(review_slugs, review_zips, review_street_nums, review_phones):
        if slug and slug in slug_to_id:
            store_ids.append(slug_to_id[slug]); stages.append("A_slug"); continue
        key = f"{zp}|{sn}"
        if zp and sn and key in zipnum_to_id:
            store_ids.append(zipnum_to_id[key]); stages.append("B_zip_street"); continue
        if ph and ph in phone_to_id:
            store_ids.append(phone_to_id[ph]); stages.append("C_phone"); continue
        store_ids.append(""); stages.append("UNMATCHED")

    out = reviews.copy()
    out["storeID"] = store_ids
    out["match_stage"] = stages
    return out


def report_and_write(matched: pd.DataFrame) -> None:
    total = len(matched)
    by_stage = matched["match_stage"].value_counts().to_dict()

    log.info("=" * 60)
    log.info("Join report (out of %d reviews)", total)
    for stage in ["A_slug", "B_zip_street", "C_phone", "UNMATCHED"]:
        n = by_stage.get(stage, 0)
        pct = 100 * n / total if total else 0
        log.info("  %-15s %6d  (%5.1f%%)", stage, n, pct)
    log.info("=" * 60)

    matched_ok = matched[matched["match_stage"] != "UNMATCHED"]
    unmatched = matched[matched["match_stage"] == "UNMATCHED"]

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    matched_ok.to_csv(OUTPUT_PATH, index=False, encoding="utf-8")
    log.info("Wrote %d matched reviews to %s", len(matched_ok), OUTPUT_PATH)

    if len(unmatched):
        unmatched.to_csv(UNMATCHED_PATH, index=False, encoding="utf-8")
        log.warning("Wrote %d unmatched reviews to %s for inspection", len(unmatched), UNMATCHED_PATH)


def main() -> int:
    if not REVIEWS_PATH.exists():
        log.error("Reviews file not found at %s", REVIEWS_PATH)
        return 1
    reviews = pd.read_csv(REVIEWS_PATH, encoding="utf-8-sig")
    log.info("Loaded %d review rows", len(reviews))
    locations = fetch_locations_with_slugs()
    matched = match_reviews_to_locations(reviews, locations)
    report_and_write(matched)
    return 0


if __name__ == "__main__":
    sys.exit(main())
