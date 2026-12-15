"""Merge a Handbook JSONL manifest into a Unity Catalog Delta table."""

import argparse
import json
import re
from pathlib import Path
from urllib.parse import urlparse

from databricks.sdk import WorkspaceClient
from databricks.sdk.service.sql import StatementParameterListItem

TABLE_NAME = "workspace.default.handbook_subjects_raw"
DEFAULT_PROFILE = "UNIMELB_COMPASS"
BATCH_SIZE = 10
SUBJECT_CODE_PATTERN = re.compile(r"[A-Z]{4}\d{5}")
CONTENT_HASH_PATTERN = re.compile(r"[0-9a-f]{64}")


def load_handbook_manifest(
    input_path: Path,
    warehouse_id: str,
    profile: str,
) -> int:
    """Upsert subject records from a saved Handbook manifest.

    Args:
        input_path: JSONL manifest written by fetch_handbook.
        warehouse_id: ID of an existing SQL warehouse.
        profile: Databricks CLI authentication profile.

    Returns:
        Number of subject records merged.

    Raises:
        ValueError: If the manifest contains invalid or duplicate records.
        RuntimeError: If a Databricks SQL statement does not succeed.
    """
    rows = _read_rows(input_path)
    if not rows:
        raise ValueError("Handbook manifest contains no subject records")

    client = WorkspaceClient(profile=profile)
    _execute_statement(
        client,
        warehouse_id,
        f"""CREATE TABLE IF NOT EXISTS {TABLE_NAME} (
  year INT NOT NULL,
  subject_code STRING NOT NULL,
  title STRING NOT NULL,
  source_url STRING NOT NULL,
  content_sha256 STRING NOT NULL,
  first_seen_at TIMESTAMP NOT NULL,
  last_seen_at TIMESTAMP NOT NULL,
  raw_json STRING NOT NULL
) USING DELTA""",
    )

    for offset in range(0, len(rows), BATCH_SIZE):
        _merge_batch(client, warehouse_id, rows[offset : offset + BATCH_SIZE])
    return len(rows)


def _read_rows(input_path: Path) -> list[tuple[int, str, str, str, str, str]]:
    """Validate manifest entries and serialize complete records."""
    rows: list[tuple[int, str, str, str, str, str]] = []
    seen_keys: set[tuple[int, str]] = set()
    for line_number, line in enumerate(input_path.read_text(encoding="utf-8").splitlines(), 1):
        try:
            entry = json.loads(line)
        except json.JSONDecodeError as error:
            raise ValueError(f"Invalid JSON on manifest line {line_number}") from error
        if not isinstance(entry, dict):
            raise ValueError(f"Manifest line {line_number} must contain a JSON object")

        year = entry.get("year")
        code = entry.get("subject_code")
        title = entry.get("title")
        source_url = entry.get("source_url")
        content_hash = entry.get("content_sha256")
        if not isinstance(year, int) or isinstance(year, bool) or year < 2017:
            raise ValueError(f"Invalid Handbook year on manifest line {line_number}")
        if not isinstance(code, str) or not SUBJECT_CODE_PATTERN.fullmatch(code):
            raise ValueError(f"Invalid subject code on manifest line {line_number}")
        if not isinstance(title, str) or not title.strip():
            raise ValueError(f"Missing subject title on manifest line {line_number}")
        if (
            not isinstance(source_url, str)
            or urlparse(source_url).hostname != "handbook.unimelb.edu.au"
        ):
            raise ValueError(f"Invalid Handbook URL on manifest line {line_number}")
        if not isinstance(content_hash, str) or not CONTENT_HASH_PATTERN.fullmatch(content_hash):
            raise ValueError(f"Invalid content hash on manifest line {line_number}")

        key = (year, code)
        if key in seen_keys:
            raise ValueError(f"Duplicate Handbook subject in manifest: {year} {code}")
        seen_keys.add(key)
        rows.append(
            (
                year,
                code,
                title.strip(),
                source_url,
                content_hash,
                json.dumps(entry, ensure_ascii=False, separators=(",", ":")),
            )
        )
    return rows


def _merge_batch(
    client: WorkspaceClient,
    warehouse_id: str,
    rows: list[tuple[int, str, str, str, str, str]],
) -> None:
    """Upsert one validated batch by Handbook year and subject code."""
    source_queries: list[str] = []
    parameters: list[StatementParameterListItem] = []
    for index, (year, code, title, source_url, content_hash, raw_json) in enumerate(rows):
        source_queries.append(
            f"""SELECT :year_{index} AS year,
       :subject_code_{index} AS subject_code,
       :title_{index} AS title,
       :source_url_{index} AS source_url,
       :content_sha256_{index} AS content_sha256,
       :raw_json_{index} AS raw_json"""
        )
        parameters.extend(
            [
                StatementParameterListItem(
                    name=f"year_{index}",
                    value=str(year),
                    type="INT",
                ),
                StatementParameterListItem(
                    name=f"subject_code_{index}",
                    value=code,
                    type="STRING",
                ),
                StatementParameterListItem(
                    name=f"title_{index}",
                    value=title,
                    type="STRING",
                ),
                StatementParameterListItem(
                    name=f"source_url_{index}",
                    value=source_url,
                    type="STRING",
                ),
                StatementParameterListItem(
                    name=f"content_sha256_{index}",
                    value=content_hash,
                    type="STRING",
                ),
                StatementParameterListItem(
                    name=f"raw_json_{index}",
                    value=raw_json,
                    type="STRING",
                ),
            ]
        )

    statement = f"""MERGE INTO {TABLE_NAME} AS target
USING (
  {" UNION ALL ".join(source_queries)}
) AS source
ON target.year = source.year AND target.subject_code = source.subject_code
WHEN MATCHED THEN UPDATE SET
  target.title = source.title,
  target.source_url = source.source_url,
  target.content_sha256 = source.content_sha256,
  target.last_seen_at = CURRENT_TIMESTAMP(),
  target.raw_json = source.raw_json
WHEN NOT MATCHED THEN INSERT (
  year, subject_code, title, source_url, content_sha256,
  first_seen_at, last_seen_at, raw_json
) VALUES (
  source.year, source.subject_code, source.title, source.source_url,
  source.content_sha256, CURRENT_TIMESTAMP(), CURRENT_TIMESTAMP(), source.raw_json
)"""
    _execute_statement(client, warehouse_id, statement, parameters)


def _execute_statement(
    client: WorkspaceClient,
    warehouse_id: str,
    statement: str,
    parameters: list[StatementParameterListItem] | None = None,
) -> None:
    """Execute one SQL statement and report non-success states."""
    response = client.statement_execution.execute_statement(
        statement=statement,
        warehouse_id=warehouse_id,
        catalog="workspace",
        schema="default",
        wait_timeout="50s",
        parameters=parameters,
    )
    status = response.status
    if status is None:
        raise RuntimeError("Databricks returned no SQL statement status")
    state = status.state
    if state != "SUCCEEDED" and getattr(state, "value", None) != "SUCCEEDED":
        error = getattr(status, "error", None)
        message = getattr(error, "message", None) or "No additional error details"
        raise RuntimeError(f"Databricks SQL statement ended in {state}: {message}")


def main() -> None:
    """Load a Handbook manifest into Unity Catalog."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="Path to a Handbook JSONL manifest")
    parser.add_argument("--warehouse-id", required=True, help="Existing SQL warehouse ID")
    parser.add_argument("--profile", default=DEFAULT_PROFILE, help="Databricks CLI profile")
    args = parser.parse_args()

    count = load_handbook_manifest(args.input, args.warehouse_id, args.profile)
    print(f"Merged {count} Handbook subjects into {TABLE_NAME}")


if __name__ == "__main__":
    main()
