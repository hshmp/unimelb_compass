"""Tests for scoped Handbook search and subject extraction."""

import json
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

from ingest.fetch_handbook import (
    HandbookRecord,
    _is_challenge_page,
    _save_snapshot,
    build_search_url,
    build_subject_print_url,
    parse_search_results,
    parse_subject_page,
)


def test_build_search_url_filters_by_subject_prefix_and_year() -> None:
    url = build_search_url(2027, "mast")

    assert urlparse(url).path == "/search"
    assert parse_qs(urlparse(url).query) == {
        "query": ["MAST"],
        "types[]": ["subject"],
        "year": ["2027"],
    }


def test_build_search_url_rejects_unapproved_prefix() -> None:
    with pytest.raises(ValueError, match="prefix must be one of"):
        build_search_url(2027, "BIOL")


def test_build_subject_print_url_uses_year_and_code() -> None:
    assert build_subject_print_url(2027, "comp10001") == (
        "https://handbook.unimelb.edu.au/2027/subjects/comp10001/print"
    )


def test_build_subject_print_url_rejects_invalid_code() -> None:
    with pytest.raises(ValueError, match="subject_code"):
        build_subject_print_url(2027, "COMPUTING")


def test_parse_search_results_keeps_only_matching_subject_codes() -> None:
    html = """
    <a href="/2027/subjects/mast10001">MAST10001</a>
    <a href="/2027/subjects/comp10002">COMP10002</a>
    <a href="/2027/subjects/ahis20003">History of Mathematics</a>
    <a href="/2026/subjects/mast10004">MAST10004</a>
    <a href="/2027/subjects/mast10001">Duplicate</a>
    <a href="/search?page=2&amp;query=MAST&amp;types%5B%5D=subject&amp;year=2027">
      Next ›
    </a>
    """

    links, next_url = parse_search_results(html, 2027, "MAST")

    assert [link.code for link in links] == ["MAST10001"]
    assert links[0].print_url == (
        "https://handbook.unimelb.edu.au/2027/subjects/mast10001/print"
    )
    assert next_url == (
        "https://handbook.unimelb.edu.au/search?"
        "page=2&query=MAST&types%5B%5D=subject&year=2027"
    )


def test_parse_subject_page_extracts_project_fields() -> None:
    html = """
    <h1>Introduction to Mathematics (MAST10001)</h1>
    <h2>Overview</h2>
    <div><table></table><p>Subject overview.</p></div>
    <h2>Intended learning outcomes</h2>
    <p>On completion, students should be able to:</p>
    <ul><li>Use mathematical models.</li><li>Explain results.</li></ul>
    <h2>Eligibility and requirements</h2>
    <div>
      <h3>Prerequisites</h3><p>Calculus 1</p>
      <h3>Corequisites</h3><p>None</p>
    </div>
    <h2>Assessment</h2>
    <div>
      <table>
        <tr><th>Description</th><th>Timing</th><th>Percentage</th></tr>
        <tr>
          <td>Exam. <strong>Hurdle requirement:</strong> Pass required</td>
          <td>Exam period</td><td>60%</td>
        </tr>
        <tr><td>Quiz</td><td>Week 10</td><td>40%</td></tr>
      </table>
    </div>
    <h2>Dates &amp; times</h2>
    <table>
      <tr>
        <th>Availability</th>
        <td><div>Semester 1 - On Campus</div><div>Semester 2 - On Campus</div></td>
      </tr>
      <tr><th>Principal coordinator</th><td>Alex Smith</td></tr>
      <tr><th>Contact hours</th><td>36 hours</td></tr>
    </table>
    <a href="mailto:alex@example.edu">Alex</a>
    <p>Last updated: 1 December 2026</p>
    """

    record = parse_subject_page(
        html,
        "https://handbook.unimelb.edu.au/2027/subjects/mast10001/print",
        2027,
    )

    assert record.subject_code == "MAST10001"
    assert record.title == "Introduction to Mathematics"
    assert record.overview == "Subject overview."
    assert record.intended_learning_outcomes == [
        "Use mathematical models.",
        "Explain results.",
    ]
    assert record.prerequisites == "Calculus 1"
    assert record.corequisites == "None"
    assert record.offerings == ["Semester 1 - On Campus", "Semester 2 - On Campus"]
    assert record.assessments == [
        {
            "description": "Exam. Hurdle requirement: Pass required",
            "timing": "Exam period",
            "percentage": "60%",
        },
        {"description": "Quiz", "timing": "Week 10", "percentage": "40%"},
    ]
    assert record.hurdle_requirements == ["Pass required"]
    assert record.coordinators == ["Alex Smith"]
    assert record.contact_hours == ["36 hours"]
    assert record.contact_emails == ["alex@example.edu"]
    assert record.last_updated == "1 December 2026"


def test_parse_subject_page_collects_assessments_for_each_semester() -> None:
    html = """
    <h1>Sample Subject (COMP10001)</h1>
    <h2>Assessment</h2>
    <div>
      <h3>Semester 1</h3>
      <table>
        <tr><th>Description</th><th>Percentage</th></tr>
        <tr><td>Exam</td><td>60%</td></tr>
      </table>
      <h3>Semester 2</h3>
      <table>
        <tr><th>Description</th><th>Percentage</th></tr>
        <tr><td>Project</td><td>100%</td></tr>
      </table>
    </div>
    """

    record = parse_subject_page(
        html,
        "https://handbook.unimelb.edu.au/2027/subjects/comp10001/print",
        2027,
    )

    assert record.assessments == [
        {"description": "Exam", "percentage": "60%", "semester": "Semester 1"},
        {"description": "Project", "percentage": "100%", "semester": "Semester 2"},
    ]


def test_following_text_includes_all_prerequisite_content() -> None:
    record = parse_subject_page(
        """
        <h1>Sample Subject (COMP10001)</h1>
        <h3>Prerequisites</h3>
        <p>One of</p>
        <ul><li>COMP10001</li><li>COMP10002</li></ul>
        <h3>Corequisites</h3>
        <p>None</p>
        """,
        "https://handbook.unimelb.edu.au/2027/subjects/comp10001/print",
        2027,
    )

    assert record.prerequisites == "One of COMP10001 COMP10002"


def test_parse_subject_page_rejects_unrecognized_title() -> None:
    with pytest.raises(ValueError, match="unexpected title"):
        parse_subject_page("<h1>Not a subject page</h1>", "https://example.test", 2027)


@pytest.mark.parametrize(
    "title,body",
    [
        ("Pardon Our Interruption", "Please try again"),
        ("Error", "Incapsula incident"),
        ("Error", "Request unsuccessful. Incapsula"),
    ],
)
def test_challenge_page_is_detected(title: str, body: str) -> None:
    assert _is_challenge_page(title, body)


def test_save_snapshot_keeps_content_addressed_html_and_jsonl_manifest(
    tmp_path: Path,
) -> None:
    record = HandbookRecord(
        year=2027,
        subject_code="MAST10001",
        title="Introduction to Mathematics",
        source_url="https://handbook.unimelb.edu.au/2027/subjects/mast10001/print",
        overview="Subject overview.",
        intended_learning_outcomes=[],
        prerequisites="None",
        corequisites="None",
        offerings=["Semester 1"],
        assessments=[],
        hurdle_requirements=[],
        coordinators=[],
        contact_hours=[],
        contact_emails=[],
        last_updated="",
    )
    html = "<h1>Introduction to Mathematics (MAST10001)</h1>"

    first_path = _save_snapshot(record, html, tmp_path)
    second_path = _save_snapshot(record, html, tmp_path)
    manifest = tmp_path / "2027" / "subjects.jsonl"
    entries = [json.loads(line) for line in manifest.read_text(encoding="utf-8").splitlines()]

    assert first_path == second_path
    assert first_path.exists()
    assert len(entries) == 1
    assert entries[0]["snapshot_path"].startswith("2027/snapshots/MAST10001/")
