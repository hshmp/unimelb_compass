"""Tests for the bounded OpenAlex ingestion request."""

import json
from io import BytesIO
from pathlib import Path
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
        assert timeout == 30
        return BytesIO(json.dumps(expected).encode())

    monkeypatch.setattr(fetch_openalex, "urlopen", mock_urlopen)

    result = fetch_openalex.fetch_works(api_key="test-key")

    assert result == expected
    params = parse_qs(urlparse(requested[0].full_url).query)
    assert params["api_key"] == ["test-key"]


def test_fetch_works_adds_date_filter_and_cursor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requested: list[Request] = []

    def mock_urlopen(request: Request, timeout: int) -> BytesIO:
        requested.append(request)
        assert timeout == 30
        return BytesIO(json.dumps({"results": []}).encode())

    monkeypatch.setattr(fetch_openalex, "urlopen", mock_urlopen)

    fetch_openalex.fetch_works(
        api_key="test-key",
        from_date="2021-12-03",
        cursor="cursor-token",
    )

    params = parse_qs(urlparse(requested[0].full_url).query)
    assert params["filter"] == [
        "institutions.ror:https://ror.org/01ej9dk98,from_publication_date:2021-12-03"
    ]
    assert params["cursor"] == ["cursor-token"]


def test_fetch_all_works_saves_pages_and_resumes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    responses = [
        {
            "meta": {"next_cursor": "next-cursor"},
            "results": [{"id": "https://openalex.org/W1"}],
        },
        {
            "meta": {"next_cursor": None},
            "results": [{"id": "https://openalex.org/W2"}],
        },
    ]
    requests: list[dict[str, object]] = []

    def mock_fetch_works(
        limit: int = 10,
        api_key: str | None = None,
        from_date: str | None = None,
        cursor: str | None = None,
    ) -> dict[str, object]:
        requests.append(
            {
                "limit": limit,
                "api_key": api_key,
                "from_date": from_date,
                "cursor": cursor,
            }
        )
        return responses.pop(0)

    monkeypatch.setattr(fetch_openalex, "fetch_works", mock_fetch_works)

    pages, works = fetch_openalex.fetch_all_works(
        from_date="2021-12-03",
        api_key="test-key",
        output_dir=tmp_path,
        per_page=1,
    )

    assert (pages, works) == (2, 2)
    assert [request["cursor"] for request in requests] == ["*", "next-cursor"]
    assert json.loads((tmp_path / "works-page-00001.json").read_text()) == {
        "meta": {"next_cursor": "next-cursor"},
        "results": [{"id": "https://openalex.org/W1"}],
    }
    assert json.loads((tmp_path / "checkpoint.json").read_text())["complete"] is True
    assert fetch_openalex.fetch_all_works(
        from_date="2021-12-03",
        api_key="test-key",
        output_dir=tmp_path,
        per_page=1,
    ) == (0, 0)
    assert len(requests) == 2


def test_fetch_all_works_requires_api_key(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="OPENALEX_API_KEY"):
        fetch_openalex.fetch_all_works(
            from_date="2021-12-03",
            api_key=None,
            output_dir=tmp_path,
        )


def test_fetch_all_works_rejects_checkpoint_with_different_date(
    tmp_path: Path,
) -> None:
    (tmp_path / "checkpoint.json").write_text(
        json.dumps({"from_date": "2021-01-01", "per_page": 100}),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="does not match"):
        fetch_openalex.fetch_all_works(
            from_date="2021-12-03",
            api_key="test-key",
            output_dir=tmp_path,
        )


@pytest.mark.parametrize("limit", [0, 101])
def test_fetch_works_rejects_out_of_range_limit(limit: int) -> None:
    with pytest.raises(ValueError, match="limit must be between 1 and 100"):
        fetch_openalex.fetch_works(limit=limit)


def test_fetch_works_rejects_invalid_from_date() -> None:
    with pytest.raises(ValueError, match="from_date must be a valid ISO date"):
        fetch_openalex.fetch_works(from_date="not-a-date")
