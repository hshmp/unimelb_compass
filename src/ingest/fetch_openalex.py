"""Fetch a bounded page of University of Melbourne works from OpenAlex."""

import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import cast
from urllib.parse import urlencode
from urllib.request import Request, urlopen

API_URL = "https://api.openalex.org/works"
UNIMELB_ROR = "https://ror.org/01ej9dk98"
MAX_PAGE_SIZE = 100


def fetch_works(limit: int = 10, api_key: str | None = None) -> dict[str, object]:
    """Fetch one page of works affiliated with the University of Melbourne.

    Args:
        limit: Maximum number of works to return, from 1 to 100.
        api_key: Optional OpenAlex API key.

    Returns:
        The unmodified OpenAlex response.

    Raises:
        ValueError: If the requested page size is outside the API limit.
        urllib.error.HTTPError: If OpenAlex rejects the request.
        urllib.error.URLError: If the request cannot reach OpenAlex.
    """
    if not 1 <= limit <= MAX_PAGE_SIZE:
        raise ValueError(f"limit must be between 1 and {MAX_PAGE_SIZE}")

    params = {
        "filter": f"institutions.ror:{UNIMELB_ROR}",
        "per-page": str(limit),
    }
    if api_key:
        params["api_key"] = api_key

    request = Request(
        f"{API_URL}?{urlencode(params)}",
        headers={
            "Accept": "application/json",
            "User-Agent": "UniMelbCompass/0.1",
        },
    )
    with urlopen(request, timeout=30) as response:
        payload = json.load(response)

    if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
        raise ValueError("OpenAlex returned an unexpected works response")
    return cast(dict[str, object], payload)


def main() -> None:
    """Fetch a small page and save the raw API response locally."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--limit",
        type=int,
        default=10,
        help=f"Number of works to request, from 1 to {MAX_PAGE_SIZE} (default: 10)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("data/raw/openalex"),
        help="Directory for raw JSON responses (default: data/raw/openalex)",
    )
    args = parser.parse_args()

    payload = fetch_works(args.limit, os.environ.get("OPENALEX_API_KEY"))
    results = payload["results"]
    args.output_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    output_path = args.output_dir / f"works-{timestamp}.json"
    with output_path.open("x", encoding="utf-8") as output_file:
        json.dump(payload, output_file, ensure_ascii=False, indent=2)
        output_file.write("\n")

    print(f"Saved {len(results)} works to {output_path}")


if __name__ == "__main__":
    main()
