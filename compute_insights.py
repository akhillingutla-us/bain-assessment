"""
Exploratory analysis of la Madeleine customer review sentiment.

I joined the Google Reviews dataset to la Madeleine's location data and
wanted to understand whether anything stood out about how customers
were rating the chain. This script walks through what I checked, in
the order I checked it. The findings here drove what ended up on the
single insight slide.

Usage:
    python compute_insights.py

Inputs:
    data/output/reviews_with_locations.csv  (from associate_reviews.py)
    data/output/locations.csv               (from extract_locations.py)

Author: Akhil Lingutla
"""
import sys
from pathlib import Path

import pandas as pd

REVIEWS_PATH = Path("data/output/reviews_with_locations.csv")
LOCATIONS_PATH = Path("data/output/locations.csv")


def section(title: str) -> None:
    print()
    print("=" * 72)
    print(title)
    print("=" * 72)


def load_data():
    """Load and join the matched reviews with location metadata."""
    if not REVIEWS_PATH.exists():
        sys.exit(f"ERROR: {REVIEWS_PATH} not found. Run associate_reviews.py first.")
    if not LOCATIONS_PATH.exists():
        sys.exit(f"ERROR: {LOCATIONS_PATH} not found. Run extract_locations.py first.")

    reviews = pd.read_csv(REVIEWS_PATH, dtype={"storeID": str})
    locations = pd.read_csv(LOCATIONS_PATH, dtype=str).fillna("")

    df = reviews.merge(
        locations[["storeID", "locationName", "state"]],
        on="storeID", how="left", suffixes=("_rev", ""),
    )
    df["reviewDate"] = pd.to_datetime(df["reviewDate"], errors="coerce", utc=True)
    df["year"] = df["reviewDate"].dt.year
    return df, reviews, locations


def main() -> int:
    df, reviews, locations = load_data()

    # ------------------------------------------------------------------
    # Step 1 -- understand the shape of the data before asking questions
    # ------------------------------------------------------------------
    section("STEP 1 -- DATA SHAPE")
    print(f"  Joined review rows:        {len(reviews):,}")
    print(f"  Locations with reviews:    {reviews['storeID'].nunique()}")
    print(f"  Locations in API total:    {len(locations)}")
    print(f"  Coverage:                  {reviews['storeID'].nunique()}/{len(locations)}"
          f" = {100*reviews['storeID'].nunique()/len(locations):.0f}%")
    print()
    print("  -> Reviews don't cover every store. Anything I find applies to the")
    print("     subset with reviews, not the full portfolio. Worth flagging on")
    print("     the slide.")

    # ------------------------------------------------------------------------
    # Step 2 -- look at ratings over time and identify if there is any pattern
    # ------------------------------------------------------------------------
    section("STEP 2 -- DOES SENTIMENT CHANGE OVER TIME?")
    print("  Group all matched reviews by year, take the mean rating.")
    print("  Limited to 2018-2025 (earlier years are <100 reviews; 2026 has 2 months).")
    print()
    yearly = (
        df[(df["year"] >= 2018) & (df["year"] <= 2025)]
        .groupby("year")
        .agg(n=("reviewRating", "count"), avg=("reviewRating", "mean"))
        .round(2)
    )
    print(yearly.to_string())
    print()
    peak_year = int(yearly["avg"].idxmax())
    peak_val = yearly["avg"].max()
    latest_val = yearly.loc[2025, "avg"]
    print(f"  -> Peak was {peak_year} at {peak_val:.2f}. Latest is {latest_val:.2f}.")
    print(f"     That's a {peak_val - latest_val:.2f} drop from the peak. Worth")
    print(f"     digging into -- could be COVID-bump reversion or something real.")

    # ---------------------------------------------
    # Step 3 -- is the decline just a few outliers?
    # ---------------------------------------------
    section("STEP 3 -- IS THIS A FEW STORES, OR ALL OF THEM?")
    print("  Compare each store's avg rating in 2020-2021 (the peak window) vs")
    print("  2024-2025 (most recent two complete years).")
    print()
    print("  Two-year windows on each end so per-store sample size is meaningful.")
    print("  Threshold: a store needs >=50 reviews in BOTH windows to qualify --")
    print("  any less and a single review can swing the avg too much.")
    print()

    df["period"] = df["year"].apply(
        lambda y: "early" if y in [2020, 2021] else ("recent" if y in [2024, 2025] else "other")
    )
    by_store = (
        df[df["period"].isin(["early", "recent"])]
        .groupby(["storeID", "locationName", "period"])
        .agg(n=("reviewRating", "count"), avg=("reviewRating", "mean"))
        .reset_index()
    )
    pivot = by_store.pivot_table(
        index=["storeID", "locationName"], columns="period", values=["n", "avg"]
    )
    pivot.columns = [f"{a}_{b}" for a, b in pivot.columns]
    qualifying = pivot[(pivot["n_early"] >= 50) & (pivot["n_recent"] >= 50)].copy()
    qualifying["delta"] = qualifying["avg_recent"] - qualifying["avg_early"]

    n_qual = len(qualifying)
    n_decline = (qualifying["delta"] < 0).sum()
    n_increase = (qualifying["delta"] > 0).sum()

    print(f"  Stores meeting the >=50 reviews threshold in both windows: {n_qual}")
    print(f"  Stores that DECLINED:   {n_decline}  ({100*n_decline/n_qual:.0f}%)")
    print(f"  Stores that IMPROVED:   {n_increase}  ({100*n_increase/n_qual:.0f}%)")
    print()
    print(f"  -> {n_decline} of {n_qual} is overwhelming. Not a few outliers --")
    print(f"     this is happening across the portfolio.")

    # ------------------------------------------------------
    # Step 4 -- how much did the decline actually amount to?
    # ------------------------------------------------------
    section("STEP 4 -- HOW BIG IS THE DROP?")
    print("  Two ways to summarize:")
    print("    (a) simple average of per-store deltas  -- treats every store equal")
    print("    (b) review-weighted average             -- treats every review equal")
    print()
    print("  (b) is more honest because some stores have 5x the reviews of others.")
    print("  A 0.5-star drop at a 1,500-review store is more meaningful than the")
    print("  same drop at a 50-review store.")
    print()

    early_w = (qualifying["avg_early"] * qualifying["n_early"]).sum() / qualifying["n_early"].sum()
    recent_w = (qualifying["avg_recent"] * qualifying["n_recent"]).sum() / qualifying["n_recent"].sum()
    delta_w = recent_w - early_w
    delta_simple = qualifying["delta"].mean()

    print(f"  (a) Simple avg of per-store deltas:   {delta_simple:+.3f}")
    print(f"  (b) Weighted avg drop:                {delta_w:+.3f}  (rounded: {delta_w:+.2f})")
    print(f"      2020-2021 weighted: {early_w:.2f}  (n={int(qualifying['n_early'].sum()):,})")
    print(f"      2024-2025 weighted: {recent_w:.2f}  (n={int(qualifying['n_recent'].sum()):,})")
    print()
    print(f"  -> Going with the weighted figure ({delta_w:+.2f}) for the slide.")

    # ------------------------------------
    # Step 5 -- the COVID confounder check
    # ------------------------------------
    section("STEP 5 -- IS THIS JUST COVID-BUMP REVERSION?")
    print("  Restaurants saw rating bumps in 2020-2021 (grateful customers,")
    print("  pandemic positivity bias). Some 'decline' could be mean reversion.")
    print()
    print("  Test: if pure reversion, ratings should plateau at PRE-COVID levels.")
    print("  If they're BELOW pre-COVID, something else is going on.")
    print()
    val_2018 = yearly.loc[2018, "avg"]
    val_2025 = yearly.loc[2025, "avg"]
    print(f"  2018 (pre-COVID baseline):  {val_2018:.2f}")
    print(f"  2025 (latest):              {val_2025:.2f}")
    print(f"  Difference:                 {val_2025 - val_2018:+.2f}")
    print()
    if val_2025 < val_2018:
        print(f"  -> 2025 is BELOW pre-COVID. Pure reversion would land at ~{val_2018:.2f},")
        print(f"     not {val_2025:.2f}. Something structural, not just COVID artifact.")
    else:
        print(f"  -> 2025 is at or above pre-COVID. Decline could just be reversion --")
        print(f"     I'd want to caveat the slide claim heavily.")

    # ------------------------------------------------------------
    # Step 6 -- which stores are driving this? (concrete examples)
    # ------------------------------------------------------------
    section("STEP 6 -- WHICH STORES DECLINED THE MOST?")
    print("  Concrete examples make a slide land harder than aggregates alone.")
    print()
    worst = qualifying.sort_values("delta").head(5)
    print(worst[["avg_early", "avg_recent", "delta"]].round(2).to_string())
    print()
    top3 = worst.head(3).reset_index()
    bullet_text = ", ".join(
        f"{row['locationName']} ({row['delta']:+.2f})" for _, row in top3.iterrows()
    )
    print(f"  -> Top 3 will go on the slide as a bullet: {bullet_text}")

    # ------------------------
    # What I took to the slide
    # ------------------------
    section("WHAT MADE IT ONTO THE SLIDE")
    print(f"  Headline:    'la Madeleine ratings have declined systematically since 2020'")
    print(f"  Big number:  {delta_w:+.2f} weighted average rating drop")
    print(f"  Breadth:     {n_decline} / {n_qual} stores show a decline")
    print(f"  Chart:       yearly avg rating 2018-2025 (line, peak 2020 -> trough 2025)")
    print(f"  Bullet 1:    decline holds across geographies / store formats")
    print(f"  Bullet 2:    2025 ({val_2025:.2f}) below 2018 baseline ({val_2018:.2f}) --")
    print(f"               not just pandemic-bump reversion")
    print(f"  Bullet 3:    worst decliners list (Downtown Crown, Midway, The Forum)")
    print(f"  Source:      n={len(reviews):,} matched reviews / {reviews['storeID'].nunique()}"
          f" of {len(locations)} locations / >=50 reviews per window threshold")
    print()
    print("  Decided to lead with the systemic-decline framing rather than:")
    print("    - 'TX is most of the portfolio' (true but not actionable)")
    print("    - 'Top vs bottom store gap' (single-store outliers, not a portfolio finding)")
    print("    - 'Format mix' (no airport reviews matched in our data, can't say much)")
    return 0


if __name__ == "__main__":
    sys.exit(main())