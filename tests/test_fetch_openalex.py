"""Tests for the bounded OpenAlex ingestion request."""

import json
from io import BytesIO
from urllib.parse import parse_qs, urlparse
from urllib.request import Request

import pytest

from ingest import fetch_openalex


def test_fetch_works_requests_unimelb_and_preserves_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    expected = {"meta": {"count": 1}, "results": [{"id": "https://openalex.org/W1"}]}
    requested: list[Request] = []

    def mock_urlopen(request: Request, timeout: int) -> BytesIO:
        requested.append(request)
        assert timeout == 30
        return BytesIO(json.dumps(expected).encode())

    monkeypatch.setattr(fetch_openalex, "urlopen", mock_urlopen)

    result = fetch_openalex.fetch_works(limit=3)

    assert result == expected
    assert len(requested) == 1
    params = parse_qs(urlparse(requested[0].full_url).query)
    assert params["filter"] == ["institutions.ror:https://ror.org/01ej9dk98"]
    assert params["per-page"] == ["3"]
    assert "api_key" not in params


def test_fetch_works_adds_optional_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    expected = {"results": []}
    requested: list[Request] = []

    def mock_urlopen(request: Request, timeout: int) -> BytesIO:
        requested.append(request)
        return BytesIO(json.dumps(expected).encode())

    monkeypatch.setattr(fetch_openalex, "urlopen", mock_urlopen)

    result = fetch_openalex.fetch_works(api_key="test-key")

    assert result == expected
    params = parse_qs(urlparse(requested[0].full_url).query)
    assert params["api_key"] == ["test-key"]


@pytest.mark.parametrize("limit", [0, 101])
def test_fetch_works_rejects_out_of_range_limit(limit: int) -> None:
    with pytest.raises(ValueError, match="limit must be between 1 and 100"):
        fetch_openalex.fetch_works(limit=limit)
