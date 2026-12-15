"""Tests for the filtered City of Melbourne CLUE export."""

from io import BytesIO
from urllib.parse import parse_qs, urlparse
from urllib.request import Request

import pytest

from ingest import fetch_melb_clue


def test_fetch_clue_csv_requests_latest_target_areas(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    csv_data = (
        "\ufeffcensus_year;clue_small_area;business_address;"
        "industry_anzsic4_code;industry_anzsic4_description\n"
        "2024;Parkville;Example Road;1000;Example Industry\n"
    ).encode()
    requested: list[Request] = []

    def mock_urlopen(request: Request, timeout: int) -> BytesIO:
        requested.append(request)
        assert timeout == 60
        return BytesIO(csv_data)

    monkeypatch.setattr(fetch_melb_clue, "urlopen", mock_urlopen)

    result = fetch_melb_clue.fetch_clue_csv()

    assert result == csv_data
    params = parse_qs(urlparse(requested[0].full_url).query)
    assert params["where"] == [
        "census_year = date'2024-01-01' "
        "AND clue_small_area IN ('Melbourne (CBD)', 'Parkville')"
    ]


def test_fetch_clue_csv_rejects_rows_outside_requested_scope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    csv_data = (
        "census_year;clue_small_area;business_address;"
        "industry_anzsic4_code;industry_anzsic4_description\n"
        "2023;Parkville;Example Road;1000;Example Industry\n"
    ).encode()
    requested: list[Request] = []

    def mock_urlopen(request: Request, timeout: int) -> BytesIO:
        requested.append(request)
        assert timeout == 60
        return BytesIO(csv_data)

    monkeypatch.setattr(fetch_melb_clue, "urlopen", mock_urlopen)

    with pytest.raises(ValueError, match="outside the requested filter"):
        fetch_melb_clue.fetch_clue_csv()
    assert len(requested) == 1


def test_fetch_clue_csv_rejects_year_before_dataset_range() -> None:
    with pytest.raises(ValueError, match="2002 or later"):
        fetch_melb_clue.fetch_clue_csv(year=2001)
