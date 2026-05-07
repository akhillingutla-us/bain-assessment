"""
la Madeleine location extractor.

Pulls all US restaurant locations from the la Madeleine WordPress REST API
and writes them to a CSV with the fields specified in the assessment.

Usage:
    python extract_locations.py [--output data/output/locations.csv]

Author: Akhil Lingutla
"""
import argparse
import logging
import sys
from pathlib import Path

import pandas as pd
import requests

API_URL = "https://lamadeleine.com/wp-json/wp/v2/restaurant-locations"
OUTPUT_FIELDS = [
    "locationName", "postalCode", "streetAddress", "streetAddress2",
    "fullAddress", "city", "state", "storeID",
]
REQUEST_TIMEOUT = 30  # seconds
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
log = logging.getLogger(__name__)


# Map state names -> 2-letter codes. Reviews CSV uses 2-letter codes,
# la Madeleine API mixes full names and codes inconsistently -- this
# normalizes everything so the downstream join works.
STATE_NAME_TO_CODE = {
    "Alabama": "AL", "Alaska": "AK", "Arizona": "AZ", "Arkansas": "AR",
    "California": "CA", "Colorado": "CO", "Connecticut": "CT", "Delaware": "DE",
    "Florida": "FL", "Georgia": "GA", "Hawaii": "HI", "Idaho": "ID",
    "Illinois": "IL", "Indiana": "IN", "Iowa": "IA", "Kansas": "KS",
    "Kentucky": "KY", "Louisiana": "LA", "Maine": "ME", "Maryland": "MD",
    "Massachusetts": "MA", "Michigan": "MI", "Minnesota": "MN", "Mississippi": "MS",
    "Missouri": "MO", "Montana": "MT", "Nebraska": "NE", "Nevada": "NV",
    "New Hampshire": "NH", "New Jersey": "NJ", "New Mexico": "NM", "New York": "NY",
    "North Carolina": "NC", "North Dakota": "ND", "Ohio": "OH", "Oklahoma": "OK",
    "Oregon": "OR", "Pennsylvania": "PA", "Rhode Island": "RI", "South Carolina": "SC",
    "South Dakota": "SD", "Tennessee": "TN", "Texas": "TX", "Utah": "UT",
    "Vermont": "VT", "Virginia": "VA", "Washington": "WA", "West Virginia": "WV",
    "Wisconsin": "WI", "Wyoming": "WY", "District of Columbia": "DC",
}


def normalize_state(value: str) -> str:
    """Convert state to 2-letter code. Already-2-letter values pass through."""
    if not value:
        return ""
    cleaned = value.strip()
    if len(cleaned) == 2 and cleaned.isupper():
        return cleaned
    return STATE_NAME_TO_CODE.get(cleaned, cleaned)


def fetch_locations() -> list[dict]:
    """Fetch all restaurant locations from the la Madeleine WP REST API.

    Uses per_page=150 to get all locations in a single request. la Madeleine
    has roughly 85 locations; per_page=150 leaves headroom for growth.
    """
    log.info("Fetching locations from %s", API_URL)
    try:
        resp = requests.get(
            API_URL,
            params={"per_page": 150},
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            timeout=REQUEST_TIMEOUT,
        )
        resp.raise_for_status()
    except requests.exceptions.RequestException as e:
        log.error("API request failed: %s", e)
        raise

    data = resp.json()
    log.info("Received %d location records", len(data))

    total_header = resp.headers.get("X-WP-Total")
    if total_header and int(total_header) != len(data):
        log.warning(
            "Mismatch: header says %s total locations, got %d. "
            "May need pagination handling.",
            total_header, len(data),
        )
    return data


def transform_location(record: dict) -> dict | None:
    """Map one raw API location record to the spec output fields.

    Returns None if the record is missing the locationHero block (defensive
    skip for malformed records) -- those will be logged and counted by the
    caller, never silently dropped.
    """
    hero = record.get("acf", {}).get("locationHero")
    if not hero or not isinstance(hero, dict):
        return None

    addr1 = (hero.get("addressLine1") or "").strip()
    addr2 = (hero.get("addressLine2") or "").strip()
    city = (hero.get("city") or "").strip()
    state = normalize_state(hero.get("state") or "")
    zip_code = (hero.get("zip") or "").strip()

    parts = [addr1]
    if addr2:
        parts.append(addr2)
    parts.append(f"{city}, {state} {zip_code}".strip())
    full_address = ", ".join(p for p in parts if p)

    return {
        "locationName": (hero.get("storeName") or "").strip(),
        "postalCode": zip_code,
        "streetAddress": addr1,
        "streetAddress2": addr2,
        "fullAddress": full_address,
        "city": city,
        "state": state,
        "storeID": str(hero.get("id") or "").strip(),
    }


def write_csv(rows: list[dict], output_path: Path) -> None:
    """Write rows to CSV with exactly the spec fields, in spec order."""
    if not rows:
        log.error("No rows to write -- aborting")
        sys.exit(1)

    df = pd.DataFrame(rows, columns=OUTPUT_FIELDS)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(output_path, index=False, encoding="utf-8")
    log.info("Wrote %d rows to %s", len(df), output_path)

    n_missing_id = (df["storeID"] == "").sum()
    n_dup_ids = df["storeID"].duplicated().sum()
    n_missing_state = (df["state"] == "").sum()
    if n_missing_id or n_dup_ids or n_missing_state:
        log.warning(
            "Data quality summary: missing_storeID=%d, duplicate_storeID=%d, "
            "missing_state=%d. See README for known upstream issues.",
            n_missing_id, n_dup_ids, n_missing_state,
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", type=Path, default=Path("data/output/locations.csv"),
        help="Output CSV path (default: data/output/locations.csv)",
    )
    args = parser.parse_args()

    raw_records = fetch_locations()

    rows = []
    skipped = 0
    for record in raw_records:
        transformed = transform_location(record)
        if transformed is None:
            skipped += 1
            log.warning(
                "Skipped record id=%s slug=%s (missing locationHero)",
                record.get("id"), record.get("slug"),
            )
            continue
        rows.append(transformed)

    log.info("Transformed %d records, skipped %d", len(rows), skipped)
    write_csv(rows, args.output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
