"""Tests for merging raw OpenAlex responses into Unity Catalog."""

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from ingest import load_openalex_to_delta


def test_load_openalex_file_creates_and_merges_with_bound_parameters(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    input_path = tmp_path / "works.json"
    works = [
        {"id": "https://openalex.org/W1", "title": "Researcher's paper"},
        {"id": "https://openalex.org/W2", "title": "Second paper"},
    ]
    input_path.write_text(json.dumps({"results": works}), encoding="utf-8")
    execution = Mock()
    execution.execute_statement.return_value = SimpleNamespace(
        status=SimpleNamespace(state="SUCCEEDED")
    )
    workspace_client = SimpleNamespace(statement_execution=execution)
    client_factory = Mock(return_value=workspace_client)
    monkeypatch.setattr(load_openalex_to_delta, "WorkspaceClient", client_factory)

    count = load_openalex_to_delta.load_openalex_file(
        input_path,
        warehouse_id="warehouse-123",
        profile="test-profile",
    )

    assert count == 2
    client_factory.assert_called_once_with(profile="test-profile")
    assert execution.execute_statement.call_count == 2
    merge_call = execution.execute_statement.call_args
    assert "MERGE INTO workspace.default.openalex_works_5y_raw" in merge_call.kwargs["statement"]
    assert len(merge_call.kwargs["parameters"]) == 4
    assert merge_call.kwargs["parameters"][0].value == "https://openalex.org/W1"
    assert "Researcher's paper" in merge_call.kwargs["parameters"][1].value


def test_load_openalex_file_rejects_duplicate_work_ids(tmp_path: Path) -> None:
    input_path = tmp_path / "works.json"
    work = {"id": "https://openalex.org/W1", "title": "Same work"}
    input_path.write_text(json.dumps({"results": [work, work]}), encoding="utf-8")

    with pytest.raises(ValueError, match="non-empty and unique"):
        load_openalex_to_delta.load_openalex_file(
            input_path,
            warehouse_id="warehouse-123",
            profile="test-profile",
        )


def test_load_openalex_file_rejects_missing_work_id(tmp_path: Path) -> None:
    input_path = tmp_path / "works.json"
    input_path.write_text(json.dumps({"results": [{"title": "No ID"}]}), encoding="utf-8")

    with pytest.raises(ValueError, match="must have a string id"):
        load_openalex_to_delta.load_openalex_file(
            input_path,
            warehouse_id="warehouse-123",
            profile="test-profile",
        )


def test_load_openalex_file_returns_zero_for_empty_batch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    input_path = tmp_path / "works.json"
    input_path.write_text(json.dumps({"results": []}), encoding="utf-8")
    client_factory = Mock()
    monkeypatch.setattr(load_openalex_to_delta, "WorkspaceClient", client_factory)

    count = load_openalex_to_delta.load_openalex_file(
        input_path,
        warehouse_id="warehouse-123",
        profile="test-profile",
    )

    assert count == 0
    client_factory.assert_not_called()


def test_load_openalex_directory_merges_completed_pages_once(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for page_number, work_id in enumerate(("W1", "W2"), start=1):
        page_path = tmp_path / f"works-page-{page_number:05}.json"
        page_path.write_text(
            json.dumps({"results": [{"id": f"https://openalex.org/{work_id}"}]}),
            encoding="utf-8",
        )
    (tmp_path / "checkpoint.json").write_text(
        json.dumps({"complete": True, "next_page": 3}),
        encoding="utf-8",
    )
    execution = Mock()
    execution.execute_statement.return_value = SimpleNamespace(
        status=SimpleNamespace(state="SUCCEEDED")
    )
    client_factory = Mock(
        return_value=SimpleNamespace(statement_execution=execution)
    )
    monkeypatch.setattr(load_openalex_to_delta, "WorkspaceClient", client_factory)

    count = load_openalex_to_delta.load_openalex_directory(
        tmp_path,
        warehouse_id="warehouse-123",
        profile="test-profile",
    )

    assert count == 2
    assert execution.execute_statement.call_count == 3
    assert "CREATE TABLE IF NOT EXISTS" in execution.execute_statement.call_args_list[0].kwargs[
        "statement"
    ]


def test_load_openalex_directory_rejects_incomplete_backfill(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / "checkpoint.json").write_text(
        json.dumps({"complete": False}),
        encoding="utf-8",
    )
    client_factory = Mock()
    monkeypatch.setattr(load_openalex_to_delta, "WorkspaceClient", client_factory)

    with pytest.raises(ValueError, match="incomplete"):
        load_openalex_to_delta.load_openalex_directory(
            tmp_path,
            warehouse_id="warehouse-123",
            profile="test-profile",
        )
    client_factory.assert_not_called()
