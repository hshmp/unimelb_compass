"""Merge a filtered CLUE CSV export into Unity Catalog."""

import argparse
import csv
import hashlib
import json
from pathlib import Path
from typing import cast

from databricks.sdk import WorkspaceClient
from databricks.sdk.service.sql import StatementParameterListItem

from ingest.fetch_melb_clue import AREAS, SOURCE_URL

TABLE_NAME = "workspace.default.melb_clue_establishments_raw"
DEFAULT_PROFILE = "UNIMELB_COMPASS"
LICENSE = "CC BY 4.0"
LICENSE_URL = "https://creativecommons.org/licenses/by/4.0/"
BATCH_SIZE = 100


def load_clue_file(input_path: Path, warehouse_id: str, profile: str) -> int:
    """Idempotently merge filtered CLUE rows into Unity Catalog.

    Args:
        input_path: Path to a CLUE export saved by fetch_melb_clue.
        warehouse_id: ID of an existing SQL warehouse.
        profile: Databricks CLI authentication profile.

    Returns:
        Number of CLUE establishments processed.

    Raises:
        ValueError: If the CSV contains invalid rows or an unexpected schema.
        RuntimeError: If a Databricks SQL statement does not succeed.
    """
    rows = _read_rows(input_path)
    if not rows:
        raise ValueError("CLUE export contains no establishment records")

    client = WorkspaceClient(profile=profile)
    _execute_statement(
        client,
        warehouse_id,
        f"""CREATE TABLE IF NOT EXISTS {TABLE_NAME} (
  record_hash STRING NOT NULL,
  census_year STRING NOT NULL,
  clue_small_area STRING NOT NULL,
  first_seen_at TIMESTAMP NOT NULL,
  last_seen_at TIMESTAMP NOT NULL,
  source_url STRING NOT NULL,
  source_license STRING NOT NULL,
  license_url STRING NOT NULL,
  raw_json STRING NOT NULL
) USING DELTA""",
    )

    for offset in range(0, len(rows), BATCH_SIZE):
        _merge_batch(
            client,
            warehouse_id,
            rows[offset : offset + BATCH_SIZE],
        )
    return len(rows)


def _read_rows(input_path: Path) -> list[tuple[str, str, str, str]]:
    """Read, validate, and fingerprint rows from a CLUE export."""
    required_fields = {
        "census_year",
        "clue_small_area",
        "business_address",
        "industry_anzsic4_code",
        "industry_anzsic4_description",
    }
    rows: list[tuple[str, str, str, str]] = []
    seen_hashes: set[str] = set()
    with input_path.open(encoding="utf-8-sig", newline="") as input_file:
        reader = csv.DictReader(input_file, delimiter=";")
        if not reader.fieldnames or not required_fields.issubset(reader.fieldnames):
            raise ValueError("CLUE export has an unexpected schema")

        for row in reader:
            if row["clue_small_area"] not in AREAS:
                raise ValueError("CLUE export contains an unexpected small area")
            raw_json = json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            record_hash = hashlib.sha256(raw_json.encode("utf-8")).hexdigest()
            if record_hash in seen_hashes:
                raise ValueError(f"CLUE export contains a duplicate record: {record_hash}")
            seen_hashes.add(record_hash)
            rows.append(
                (
                    record_hash,
                    cast(str, row["census_year"]),
                    cast(str, row["clue_small_area"]),
                    raw_json,
                )
            )
    return rows


def _merge_batch(
    client: WorkspaceClient,
    warehouse_id: str,
    rows: list[tuple[str, str, str, str]],
) -> None:
    """Merge a parameterized batch of CLUE rows."""
    source_queries: list[str] = []
    parameters: list[StatementParameterListItem] = []
    for index, (record_hash, census_year, small_area, raw_json) in enumerate(rows):
        source_queries.append(
            f"""SELECT :record_hash_{index} AS record_hash,
       :census_year_{index} AS census_year,
       :small_area_{index} AS clue_small_area,
       :raw_json_{index} AS raw_json"""
        )
        parameters.extend(
            [
                StatementParameterListItem(
                    name=f"record_hash_{index}",
                    value=record_hash,
                    type="STRING",
                ),
                StatementParameterListItem(
                    name=f"census_year_{index}",
                    value=census_year,
                    type="STRING",
                ),
                StatementParameterListItem(
                    name=f"small_area_{index}",
                    value=small_area,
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
ON target.record_hash = source.record_hash
WHEN MATCHED THEN UPDATE SET target.last_seen_at = CURRENT_TIMESTAMP()
WHEN NOT MATCHED THEN INSERT (
  record_hash, census_year, clue_small_area, first_seen_at, last_seen_at,
  source_url, source_license, license_url, raw_json
) VALUES (
  source.record_hash, source.census_year, source.clue_small_area,
  CURRENT_TIMESTAMP(), CURRENT_TIMESTAMP(), :source_url, :source_license,
  :license_url, source.raw_json
)"""
    parameters.extend(
        [
            StatementParameterListItem(name="source_url", value=SOURCE_URL, type="STRING"),
            StatementParameterListItem(name="source_license", value=LICENSE, type="STRING"),
            StatementParameterListItem(name="license_url", value=LICENSE_URL, type="STRING"),
        ]
    )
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
    """Load a saved CLUE export into the configured Delta table."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="Path to a filtered CLUE CSV export")
    parser.add_argument("--warehouse-id", required=True, help="Existing SQL warehouse ID")
    parser.add_argument("--profile", default=DEFAULT_PROFILE, help="Databricks CLI profile")
    args = parser.parse_args()

    count = load_clue_file(args.input, args.warehouse_id, args.profile)
    print(f"Merged {count} CLUE establishments into {TABLE_NAME}")


if __name__ == "__main__":
    main()
