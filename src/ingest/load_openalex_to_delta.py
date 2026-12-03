"""Merge raw OpenAlex works into a Unity Catalog Delta table."""

import argparse
import json
from pathlib import Path
from typing import cast

from databricks.sdk import WorkspaceClient
from databricks.sdk.service.sql import StatementParameterListItem

TABLE_NAME = "workspace.default.openalex_works_raw"
DEFAULT_PROFILE = "UNIMELB_COMPASS"
MAX_WORKS_PER_BATCH = 100


def load_openalex_file(input_path: Path, warehouse_id: str, profile: str) -> int:
    """Idempotently merge the works in a raw OpenAlex response into Unity Catalog.

    Args:
        input_path: Path to a raw response saved by fetch_openalex.
        warehouse_id: ID of an existing SQL warehouse.
        profile: Databricks CLI authentication profile.

    Returns:
        Number of works merged.

    Raises:
        ValueError: If the response does not contain unique OpenAlex work IDs.
        RuntimeError: If a Databricks SQL statement does not succeed.
    """
    with input_path.open(encoding="utf-8") as input_file:
        payload = json.load(input_file)
    if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
        raise ValueError("Input file must contain an OpenAlex works response")

    works = cast(list[object], payload["results"])
    if len(works) > MAX_WORKS_PER_BATCH:
        raise ValueError(f"Input response cannot contain more than {MAX_WORKS_PER_BATCH} works")
    rows: list[tuple[str, str]] = []
    seen_ids: set[str] = set()
    for work in works:
        if not isinstance(work, dict) or not isinstance(work.get("id"), str):
            raise ValueError("Every OpenAlex work must have a string id")
        work_id = cast(str, work["id"])
        if not work_id or work_id in seen_ids:
            raise ValueError(f"OpenAlex work IDs must be non-empty and unique: {work_id!r}")
        seen_ids.add(work_id)
        rows.append((work_id, json.dumps(work, ensure_ascii=False, separators=(",", ":"))))

    if not rows:
        return 0

    client = WorkspaceClient(profile=profile)
    _execute_statement(
        client,
        warehouse_id,
        f"""CREATE TABLE IF NOT EXISTS {TABLE_NAME} (
  work_id STRING NOT NULL,
  retrieved_at TIMESTAMP NOT NULL,
  raw_json STRING NOT NULL
) USING DELTA""",
    )

    source_queries: list[str] = []
    parameters: list[StatementParameterListItem] = []
    for index, (work_id, raw_json) in enumerate(rows):
        source_queries.append(
            f"SELECT :work_id_{index} AS work_id, :raw_json_{index} AS raw_json"
        )
        parameters.extend(
            [
                StatementParameterListItem(
                    name=f"work_id_{index}",
                    value=work_id,
                    type="STRING",
                ),
                StatementParameterListItem(
                    name=f"raw_json_{index}",
                    value=raw_json,
                    type="STRING",
                ),
            ]
        )

    merge_statement = f"""MERGE INTO {TABLE_NAME} AS target
USING (
  {" UNION ALL ".join(source_queries)}
) AS source
ON target.work_id = source.work_id
WHEN MATCHED THEN UPDATE SET
  target.retrieved_at = CURRENT_TIMESTAMP(),
  target.raw_json = source.raw_json
WHEN NOT MATCHED THEN INSERT (work_id, retrieved_at, raw_json)
  VALUES (source.work_id, CURRENT_TIMESTAMP(), source.raw_json)"""
    _execute_statement(client, warehouse_id, merge_statement, parameters)
    return len(rows)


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
    """Load one saved OpenAlex response into the configured Delta table."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="Path to a raw OpenAlex response JSON file")
    parser.add_argument("--warehouse-id", required=True, help="Existing SQL warehouse ID")
    parser.add_argument("--profile", default=DEFAULT_PROFILE, help="Databricks CLI profile")
    args = parser.parse_args()

    count = load_openalex_file(args.input, args.warehouse_id, args.profile)
    print(f"Merged {count} works into {TABLE_NAME}")


if __name__ == "__main__":
    main()
