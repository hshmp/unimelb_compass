"""Fetch University of Melbourne works from OpenAlex."""

import argparse
import json
import os
from datetime import date, datetime, timezone
from pathlib import Path
from typing import cast
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from dotenv import load_dotenv

API_URL = "https://api.openalex.org/works"
UNIMELB_ROR = "https://ror.org/01ej9dk98"
MAX_PAGE_SIZE = 100


def default_start_date() -> str:
    """Return the date five years before today."""
    today = date.today()
    try:
        start = today.replace(year=today.year - 5)
    except ValueError:
        start = today.replace(year=today.year - 5, day=28)
    return start.isoformat()


def fetch_works(
    limit: int = 10,
    api_key: str | None = None,
    from_date: str | None = None,
    cursor: str | None = None,
) -> dict[str, object]:
    """Fetch one page of works affiliated with the University of Melbourne.

    Args:
        limit: Maximum number of works to return, from 1 to 100.
        api_key: Optional OpenAlex API key.
        from_date: Optional inclusive publication date in ISO format.
        cursor: Optional OpenAlex cursor for pagination.

    Returns:
        The unmodified OpenAlex response.

    Raises:
        ValueError: If the requested page size is outside the API limit.
        ValueError: If from_date is not a valid ISO date.
        urllib.error.HTTPError: If OpenAlex rejects the request.
        urllib.error.URLError: If the request cannot reach OpenAlex.
    """
    if not 1 <= limit <= MAX_PAGE_SIZE:
        raise ValueError(f"limit must be between 1 and {MAX_PAGE_SIZE}")

    filters = [f"institutions.ror:{UNIMELB_ROR}"]
    if from_date:
        try:
            date.fromisoformat(from_date)
        except ValueError as error:
            raise ValueError("from_date must be a valid ISO date") from error
        filters.append(f"from_publication_date:{from_date}")

    params = {
        "filter": ",".join(filters),
        "per-page": str(limit),
    }
    if api_key:
        params["api_key"] = api_key
    if cursor:
        params["cursor"] = cursor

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


def fetch_all_works(
    from_date: str,
    api_key: str | None,
    output_dir: Path,
    per_page: int = MAX_PAGE_SIZE,
) -> tuple[int, int]:
    """Fetch all matching works into resumable page files.

    Args:
        from_date: Inclusive publication date in ISO format.
        api_key: OpenAlex API key required for cursor pagination.
        output_dir: Directory for page files and the resume checkpoint.
        per_page: Number of works to request per page, from 1 to 100.

    Returns:
        Number of pages and works fetched during this invocation.

    Raises:
        ValueError: If the date or page size is invalid, or the key is missing.
        urllib.error.HTTPError: If OpenAlex rejects a page request.
        urllib.error.URLError: If a page request cannot reach OpenAlex.
    """
    date.fromisoformat(from_date)
    if not api_key:
        raise ValueError("OPENALEX_API_KEY is required for cursor pagination")
    if not 1 <= per_page <= MAX_PAGE_SIZE:
        raise ValueError(f"per_page must be between 1 and {MAX_PAGE_SIZE}")

    output_dir.mkdir(parents=True, exist_ok=True)
    checkpoint_path = output_dir / "checkpoint.json"
    if checkpoint_path.exists():
        checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8"))
        if checkpoint.get("from_date") != from_date:
            raise ValueError("Checkpoint date does not match the requested from_date")
        if checkpoint.get("per_page") != per_page:
            raise ValueError("Checkpoint page size does not match the requested per_page")
        if checkpoint.get("complete"):
            return 0, 0
        cursor = checkpoint.get("next_cursor")
        page_number = checkpoint.get("next_page", 1)
    else:
        cursor = "*"
        page_number = 1

    pages_fetched = 0
    works_fetched = 0
    while cursor:
        payload = fetch_works(
            limit=per_page,
            api_key=api_key,
            from_date=from_date,
            cursor=cursor,
        )
        results = payload["results"]
        if not isinstance(results, list):
            raise ValueError("OpenAlex returned an unexpected works response")
        meta = payload.get("meta")
        if not isinstance(meta, dict):
            raise ValueError("OpenAlex returned an unexpected works metadata object")
        next_cursor = meta.get("next_cursor")
        if next_cursor is not None and not isinstance(next_cursor, str):
            raise ValueError("OpenAlex returned an invalid cursor")

        page_path = output_dir / f"works-page-{page_number:05}.json"
        temp_path = page_path.with_suffix(".json.tmp")
        with temp_path.open("w", encoding="utf-8") as page_file:
            json.dump(payload, page_file, ensure_ascii=False)
            page_file.write("\n")
        os.replace(temp_path, page_path)

        complete = not next_cursor or not results
        checkpoint = {
            "from_date": from_date,
            "per_page": per_page,
            "next_cursor": None if complete else next_cursor,
            "next_page": page_number + 1,
            "complete": complete,
        }
        temp_checkpoint = checkpoint_path.with_suffix(".json.tmp")
        with temp_checkpoint.open("w", encoding="utf-8") as checkpoint_file:
            json.dump(checkpoint, checkpoint_file)
            checkpoint_file.write("\n")
        os.replace(temp_checkpoint, checkpoint_path)

        pages_fetched += 1
        works_fetched += len(results)
        page_number += 1
        cursor = None if complete else next_cursor

    return pages_fetched, works_fetched


def main() -> None:
    """Fetch an OpenAlex page or a resumable five-year backfill."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--limit",
        type=int,
        help=f"Works per page, from 1 to {MAX_PAGE_SIZE}",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Fetch all matching works using cursor pagination",
    )
    parser.add_argument(
        "--from-date",
        default=default_start_date(),
        help="Inclusive publication date in ISO format (default: five years ago)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("data/raw/openalex"),
        help="Directory for raw JSON responses (default: data/raw/openalex)",
    )
    args = parser.parse_args()

    load_dotenv()
    limit = args.limit if args.limit is not None else (MAX_PAGE_SIZE if args.all else 10)
    api_key = os.environ.get("OPENALEX_API_KEY")
    if args.all:
        run_dir = args.output_dir / f"from-{args.from_date}"
        pages, works = fetch_all_works(args.from_date, api_key, run_dir, limit)
        print(f"Fetched {works} works across {pages} pages into {run_dir}")
        return

    payload = fetch_works(
        limit=limit,
        api_key=api_key,
        from_date=args.from_date,
    )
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
