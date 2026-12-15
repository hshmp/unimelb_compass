"""Fetch filtered City of Melbourne CLUE business establishment records."""

import argparse
import csv
import io
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

API_URL = (
    "https://data.melbourne.vic.gov.au/api/explore/v2.1/catalog/datasets/"
    "business-establishments-with-address-and-industry-classification/exports/csv"
)
AREAS = ("Melbourne (CBD)", "Parkville")
FIELDS = {
    "census_year",
    "clue_small_area",
    "business_address",
    "industry_anzsic4_code",
    "industry_anzsic4_description",
}
SOURCE_URL = (
    "https://data.melbourne.vic.gov.au/explore/dataset/"
    "business-establishments-with-address-and-industry-classification/"
)


def fetch_clue_csv(year: int = 2024) -> bytes:
    """Fetch the CLUE export for Parkville and Melbourne CBD.

    Args:
        year: CLUE census year to fetch.

    Returns:
        The filtered CSV response as bytes.

    Raises:
        ValueError: If the response is empty or does not match the requested filter.
        urllib.error.HTTPError: If the data portal rejects the request.
        urllib.error.URLError: If the request cannot reach the data portal.
    """
    if year < 2002:
        raise ValueError("year must be 2002 or later")

    area_filter = ", ".join(f"'{area}'" for area in AREAS)
    where = (
        f"census_year = date'{year}-01-01' "
        f"AND clue_small_area IN ({area_filter})"
    )
    request = Request(
        f"{API_URL}?{urlencode({'where': where})}",
        headers={"Accept": "text/csv", "User-Agent": "UniMelbCompass/0.1"},
    )
    with urlopen(request, timeout=60) as response:
        payload = response.read()

    text = payload.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text, newline=""), delimiter=";")
    if not reader.fieldnames or not FIELDS.issubset(reader.fieldnames):
        raise ValueError("CLUE returned a CSV with an unexpected schema")

    count = 0
    for row in reader:
        if row["census_year"] != str(year) or row["clue_small_area"] not in AREAS:
            raise ValueError("CLUE returned records outside the requested filter")
        count += 1
    if count == 0:
        raise ValueError(f"CLUE returned no records for {year} in {AREAS}")
    return payload


def main() -> None:
    """Save a filtered CLUE export locally."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--year", type=int, default=2024, help="CLUE census year")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("data/raw/clue"),
        help="Directory for raw CSV exports",
    )
    args = parser.parse_args()

    payload = fetch_clue_csv(args.year)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    output_path = args.output_dir / f"business-establishments-{args.year}-{timestamp}.csv"
    with output_path.open("xb") as output_file:
        output_file.write(payload)
    print(f"Saved filtered CLUE CSV to {output_path}")


if __name__ == "__main__":
    main()
