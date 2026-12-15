"""Tests for upserting Handbook manifests into Unity Catalog."""

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from ingest import load_handbook_to_delta


def _entry(code: str = "COMP10001") -> dict[str, object]:
    return {
        "year": 2027,
        "subject_code": code,
        "title": "Foundations of Computing",
        "source_url": (
            "https://handbook.unimelb.edu.au/2027/subjects/comp10001/print"
        ),
        "content_sha256": "a" * 64,
        "scraped_at": "2026-12-03T07:00:00+00:00",
        "overview": "Subject overview",
    }


def test_load_handbook_manifest_merges_on_year_and_subject_code(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    input_path = tmp_path / "subjects.jsonl"
    input_path.write_text(json.dumps(_entry()), encoding="utf-8")
    execution = Mock()
    execution.execute_statement.return_value = SimpleNamespace(
        status=SimpleNamespace(state="SUCCEEDED")
    )
    client_factory = Mock(
        return_value=SimpleNamespace(statement_execution=execution)
    )
    monkeypatch.setattr(load_handbook_to_delta, "WorkspaceClient", client_factory)

    count = load_handbook_to_delta.load_handbook_manifest(
        input_path,
        warehouse_id="warehouse-123",
        profile="test-profile",
    )

    assert count == 1
    assert execution.execute_statement.call_count == 2
    merge_call = execution.execute_statement.call_args
    statement = merge_call.kwargs["statement"]
    assert f"MERGE INTO {load_handbook_to_delta.TABLE_NAME}" in statement
    assert "target.year = source.year AND target.subject_code = source.subject_code" in statement
    assert "WHEN MATCHED THEN UPDATE SET" in statement
    parameters = merge_call.kwargs["parameters"]
    raw_json = next(parameter.value for parameter in parameters if parameter.name == "raw_json_0")
    assert json.loads(raw_json)["subject_code"] == "COMP10001"


def test_load_handbook_manifest_rejects_duplicate_subjects(tmp_path: Path) -> None:
    input_path = tmp_path / "subjects.jsonl"
    entry = _entry()
    input_path.write_text(
        json.dumps(entry) + "\n" + json.dumps(entry),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="Duplicate Handbook subject"):
        load_handbook_to_delta._read_rows(input_path)


def test_load_handbook_manifest_rejects_non_handbook_urls(tmp_path: Path) -> None:
    input_path = tmp_path / "subjects.jsonl"
    entry = _entry()
    entry["source_url"] = "https://example.com/subject"
    input_path.write_text(json.dumps(entry), encoding="utf-8")

    with pytest.raises(ValueError, match="Invalid Handbook URL"):
        load_handbook_to_delta._read_rows(input_path)


def test_load_handbook_manifest_rejects_empty_input(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    input_path = tmp_path / "subjects.jsonl"
    input_path.write_text("", encoding="utf-8")
    client_factory = Mock()
    monkeypatch.setattr(load_handbook_to_delta, "WorkspaceClient", client_factory)

    with pytest.raises(ValueError, match="no subject records"):
        load_handbook_to_delta.load_handbook_manifest(
            input_path,
            warehouse_id="warehouse-123",
            profile="test-profile",
        )
    client_factory.assert_not_called()
