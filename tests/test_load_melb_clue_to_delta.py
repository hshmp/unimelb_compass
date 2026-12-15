"""Tests for merging filtered CLUE records into Unity Catalog."""

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from ingest import load_melb_clue_to_delta


def test_load_clue_file_merges_records_and_preserves_cc_by_attribution(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    input_path = tmp_path / "clue.csv"
    input_path.write_text(
        "census_year;clue_small_area;trading_name;business_address;"
        "industry_anzsic4_code;industry_anzsic4_description\n"
        "2024;Parkville;Example Cafe;1 Example Road;4511;Cafes and Restaurants\n",
        encoding="utf-8",
    )
    execution = Mock()
    execution.execute_statement.return_value = SimpleNamespace(
        status=SimpleNamespace(state="SUCCEEDED")
    )
    workspace_client = SimpleNamespace(statement_execution=execution)
    client_factory = Mock(return_value=workspace_client)
    monkeypatch.setattr(load_melb_clue_to_delta, "WorkspaceClient", client_factory)

    count = load_melb_clue_to_delta.load_clue_file(
        input_path,
        warehouse_id="warehouse-123",
        profile="test-profile",
    )

    assert count == 1
    client_factory.assert_called_once_with(profile="test-profile")
    assert execution.execute_statement.call_count == 2
    merge_call = execution.execute_statement.call_args
    assert "MERGE INTO workspace.default.melb_clue_establishments_raw" in (
        merge_call.kwargs["statement"]
    )
    parameters = merge_call.kwargs["parameters"]
    assert any(parameter.value == "CC BY 4.0" for parameter in parameters)
    raw_json = next(parameter.value for parameter in parameters if parameter.name == "raw_json_0")
    assert json.loads(raw_json)["trading_name"] == "Example Cafe"


def test_load_clue_file_rejects_records_outside_target_areas(tmp_path: Path) -> None:
    input_path = tmp_path / "clue.csv"
    input_path.write_text(
        "census_year;clue_small_area;business_address;industry_anzsic4_code;"
        "industry_anzsic4_description\n"
        "2024;Carlton;1 Example Road;4511;Cafes and Restaurants\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="unexpected small area"):
        load_melb_clue_to_delta._read_rows(input_path)


def test_load_clue_file_rejects_duplicate_rows(tmp_path: Path) -> None:
    input_path = tmp_path / "clue.csv"
    row = "2024;Parkville;Example Cafe;1 Example Road;4511;Cafes and Restaurants\n"
    input_path.write_text(
        "census_year;clue_small_area;trading_name;business_address;"
        "industry_anzsic4_code;industry_anzsic4_description\n" + row + row,
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="duplicate record"):
        load_melb_clue_to_delta._read_rows(input_path)


def test_load_clue_file_rejects_empty_export(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    input_path = tmp_path / "clue.csv"
    input_path.write_text(
        "census_year;clue_small_area;business_address;industry_anzsic4_code;"
        "industry_anzsic4_description\n",
        encoding="utf-8",
    )
    client_factory = Mock()
    monkeypatch.setattr(load_melb_clue_to_delta, "WorkspaceClient", client_factory)

    with pytest.raises(ValueError, match="no establishment records"):
        load_melb_clue_to_delta.load_clue_file(
            input_path,
            warehouse_id="warehouse-123",
            profile="test-profile",
        )
