"""Fetch scoped University of Melbourne Handbook subject pages."""

import argparse
import hashlib
import json
import re
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urljoin, urlparse
from urllib.robotparser import RobotFileParser

from bs4 import BeautifulSoup
from bs4.element import Tag
from playwright.sync_api import Page, sync_playwright
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

BASE_URL = "https://handbook.unimelb.edu.au"
ROBOTS_URL = f"{BASE_URL}/robots.txt"
PREFIXES = ("MAST", "COMP", "INFO", "SWEN")
SUBJECT_CODE = re.compile(r"([A-Z]{4}\d{5})", re.IGNORECASE)
MIN_DELAY_SECONDS = 1.0
DEFAULT_DELAY_SECONDS = 2.0
FOUNDATIONS_OF_COMPUTING = "COMP10001"
FOUNDATIONS_OF_ALGORITHMS = "COMP10002"
CALCULUS_1 = "MAST10005"
CALCULUS_2 = "MAST10006"
LINEAR_ALGEBRA = "MAST10007"
ALGORITHMS_AND_DATA_STRUCTURES = "COMP20003"
DATABASE_SYSTEMS = "INFO20003"
ELEMENTS_OF_DATA_PROCESSING = "COMP20008"
OBJECT_ORIENTED_SOFTWARE_DEVELOPMENT = "SWEN20003"
PROBABILITY_1 = "MAST20004"
STATISTICS = "MAST20005"
DATA_ANALYSIS = "MAST10010"
HIGH_PRIORITY_SUBJECT_CODES = (
    FOUNDATIONS_OF_COMPUTING,
    FOUNDATIONS_OF_ALGORITHMS,
    CALCULUS_1,
    CALCULUS_2,
    LINEAR_ALGEBRA,
    ALGORITHMS_AND_DATA_STRUCTURES,
    DATABASE_SYSTEMS,
    ELEMENTS_OF_DATA_PROCESSING,
    OBJECT_ORIENTED_SOFTWARE_DEVELOPMENT,
    PROBABILITY_1,
    STATISTICS,
    DATA_ANALYSIS,
)


@dataclass(frozen=True)
class SubjectLink:
    """A Handbook subject page found in search results."""

    code: str
    print_url: str


@dataclass(frozen=True)
class HandbookRecord:
    """Structured fields extracted from one Handbook subject page."""

    year: int
    subject_code: str
    title: str
    source_url: str
    overview: str
    intended_learning_outcomes: list[str]
    prerequisites: str
    corequisites: str
    offerings: list[str]
    assessments: list[dict[str, str]]
    hurdle_requirements: list[str]
    coordinators: list[str]
    contact_hours: list[str]
    contact_emails: list[str]
    last_updated: str


class HandbookAccessError(RuntimeError):
    """Raised when the Handbook denies access or returns a challenge page."""


def build_search_url(year: int, prefix: str) -> str:
    """Build a subject search URL for one supported subject-code prefix."""
    normalized_prefix = prefix.upper()
    if normalized_prefix not in PREFIXES:
        raise ValueError(f"prefix must be one of {', '.join(PREFIXES)}")
    if year < 2017:
        raise ValueError("year must be 2017 or later")

    params = {
        "query": normalized_prefix,
        "types[]": "subject",
        "year": str(year),
    }
    return f"{BASE_URL}/search?{urlencode(params)}"


def build_subject_print_url(year: int, subject_code: str) -> str:
    """Build the full-page URL for one subject."""
    normalized_code = subject_code.upper()
    if year < 2017:
        raise ValueError("year must be 2017 or later")
    if not SUBJECT_CODE.fullmatch(normalized_code):
        raise ValueError("subject_code must be a four-letter prefix and five digits")
    return f"{BASE_URL}/{year}/subjects/{normalized_code.lower()}/print"


def parse_search_results(
    html: str,
    year: int,
    prefix: str,
) -> tuple[list[SubjectLink], str | None]:
    """Extract matching subject print URLs and the next search page."""
    normalized_prefix = prefix.upper()
    soup = BeautifulSoup(html, "html.parser")
    links: list[SubjectLink] = []
    seen_codes: set[str] = set()

    for anchor in soup.find_all("a", href=True):
        href = str(anchor["href"])
        absolute_url = urljoin(BASE_URL, href)
        parsed_url = urlparse(absolute_url)
        if parsed_url.hostname != urlparse(BASE_URL).hostname:
            continue

        match = re.fullmatch(rf"/{year}/subjects/([^/]+)/?", parsed_url.path)
        if not match:
            continue

        code_match = SUBJECT_CODE.fullmatch(match.group(1))
        if not code_match:
            continue

        code = code_match.group(1).upper()
        if not code.startswith(normalized_prefix) or code in seen_codes:
            continue

        seen_codes.add(code)
        print_url = urljoin(BASE_URL, f"/{year}/subjects/{code.lower()}/print")
        links.append(SubjectLink(code=code, print_url=print_url))

    next_url: str | None = None
    for anchor in soup.find_all("a", href=True):
        label = " ".join(anchor.get_text(" ", strip=True).split()).casefold()
        if not label.startswith("next"):
            continue

        candidate = urljoin(BASE_URL, str(anchor["href"]))
        parsed_candidate = urlparse(candidate)
        query = parse_qs(parsed_candidate.query)
        if (
            parsed_candidate.hostname == urlparse(BASE_URL).hostname
            and parsed_candidate.path == "/search"
            and query.get("query") == [normalized_prefix]
            and query.get("types[]") == ["subject"]
            and query.get("year") == [str(year)]
        ):
            next_url = candidate
            break

    return links, next_url


def _find_heading(soup: BeautifulSoup, text: str) -> Tag | None:
    target = text.casefold()
    for heading in soup.find_all(["h2", "h3"]):
        if " ".join(heading.get_text(" ", strip=True).split()).casefold() == target:
            return heading
    return None


def _following_text(heading: Tag | None) -> str:
    if heading is None:
        return ""

    parts: list[str] = []
    sibling = heading.find_next_sibling()
    while sibling is not None:
        if sibling.name in {"h2", "h3"}:
            break
        text = " ".join(sibling.get_text(" ", strip=True).split())
        if text:
            parts.append(text)
        sibling = sibling.find_next_sibling()
    return " ".join(parts)


def _list_after_heading(heading: Tag | None) -> list[str]:
    if heading is None:
        return []

    sibling = heading.find_next_sibling()
    while sibling is not None:
        if sibling.name in {"h2", "h3"}:
            break
        if sibling.name in {"ol", "ul"}:
            return [
                " ".join(item.get_text(" ", strip=True).split())
                for item in sibling.find_all("li", recursive=False)
            ]
        sibling = sibling.find_next_sibling()
    return []


def _table_values(soup: BeautifulSoup, label: str) -> list[str]:
    values: list[str] = []
    target = label.casefold()
    for row in soup.find_all("tr"):
        cells = row.find_all(["th", "td"], recursive=False)
        if len(cells) < 2:
            continue
        row_label = " ".join(cells[0].get_text(" ", strip=True).split()).casefold()
        if row_label == target:
            cell = cells[1]
            parts = cell.find_all(["div", "p", "li"], recursive=False)
            if parts:
                values.extend(
                    " ".join(part.get_text(" ", strip=True).split())
                    for part in parts
                    if part.get_text(" ", strip=True)
                )
            else:
                value = " ".join(cell.get_text(" ", strip=True).split())
                if value:
                    values.append(value)
    return values


def _parse_assessments(section: Tag | None) -> list[dict[str, str]]:
    if section is None:
        return []

    assessments: list[dict[str, str]] = []
    for table in section.find_all("table"):
        rows = table.find_all("tr")
        if not rows:
            continue

        headers = [
            " ".join(cell.get_text(" ", strip=True).split()).casefold()
            for cell in rows[0].find_all("th", recursive=False)
        ]
        semester_heading = table.find_previous("h3")
        semester = ""
        if semester_heading is not None and section in semester_heading.parents:
            semester = " ".join(semester_heading.get_text(" ", strip=True).split())

        for row in rows[1:]:
            cells = [
                " ".join(cell.get_text(" ", strip=True).split())
                for cell in row.find_all("td", recursive=False)
            ]
            if not cells:
                continue
            if headers and len(headers) == len(cells):
                assessment = dict(zip(headers, cells))
            else:
                assessment = {
                    f"column_{index + 1}": value
                    for index, value in enumerate(cells)
                }
            if semester:
                assessment["semester"] = semester
            assessments.append(assessment)
    return assessments


def _parse_hurdle_requirements(section: Tag | None) -> list[str]:
    if section is None:
        return []

    requirements: list[str] = []
    seen_requirements: set[str] = set()

    def add_requirement(value: str) -> None:
        normalized = re.sub(r"^yes\s*,\s*", "", value, flags=re.IGNORECASE)
        key = normalized.casefold()
        if value and key not in seen_requirements:
            requirements.append(value)
            seen_requirements.add(key)

    for marker in section.find_all(string=re.compile(r"hurdle requirement\s*:", re.IGNORECASE)):
        if not isinstance(marker.parent, Tag):
            continue
        value = " ".join(
            (
                sibling.get_text(" ", strip=True)
                if isinstance(sibling, Tag)
                else str(sibling).strip()
            )
            for sibling in marker.parent.next_siblings
            if str(sibling).strip()
        ).strip()
        add_requirement(value)

    for node in section.find_all(["p", "li", "td"]):
        text = " ".join(node.get_text(" ", strip=True).split())
        match = re.search(r"hurdle requirement\s*:\s*(.+)", text, re.IGNORECASE)
        if match:
            add_requirement(match.group(1).strip())
    return requirements


def parse_subject_page(html: str, source_url: str, year: int) -> HandbookRecord:
    """Extract student-facing subject details from a printable Handbook page."""
    soup = BeautifulSoup(html, "html.parser")
    heading = soup.find("h1")
    heading_text = " ".join(heading.get_text(" ", strip=True).split()) if heading else ""
    match = re.fullmatch(r"(.+?)\s+\(([A-Z]{4}\d{5})\)", heading_text, re.IGNORECASE)
    if not match:
        raise ValueError("Handbook subject page has an unexpected title")

    code = match.group(2).upper()
    overview_heading = _find_heading(soup, "Overview")
    overview_container = (
        overview_heading.find_next_sibling() if overview_heading is not None else None
    )
    overview_paragraph = (
        overview_container.find("p") if isinstance(overview_container, Tag) else None
    )
    overview = (
        " ".join(overview_paragraph.get_text(" ", strip=True).split())
        if overview_paragraph is not None
        else ""
    )

    assessment_heading = _find_heading(soup, "Assessment")
    assessment_section = (
        assessment_heading.find_next_sibling()
        if assessment_heading is not None
        else None
    )
    hurdle_requirements = _parse_hurdle_requirements(
        assessment_section if isinstance(assessment_section, Tag) else None
    )

    hurdle_heading = _find_heading(soup, "Hurdle requirements")
    hurdle_text = _following_text(hurdle_heading)
    if hurdle_text and hurdle_text not in hurdle_requirements:
        hurdle_requirements.append(hurdle_text)

    body_text = soup.get_text("\n", strip=True)
    last_updated_match = re.search(r"Last updated:\s*([^\n]+)", body_text, re.IGNORECASE)
    contact_emails = sorted(
        {
            str(anchor["href"]).split(":", 1)[1]
            for anchor in soup.find_all("a", href=True)
            if str(anchor["href"]).lower().startswith("mailto:")
        }
    )
    coordinators: list[str] = []
    for row in soup.find_all("tr"):
        cells = row.find_all(["th", "td"], recursive=False)
        if len(cells) < 2:
            continue
        label = cells[0].get_text(" ", strip=True).casefold()
        value = " ".join(cells[1].get_text(" ", strip=True).split())
        if "coordinator" in label and value and value not in coordinators:
            coordinators.append(value)

    return HandbookRecord(
        year=year,
        subject_code=code,
        title=match.group(1).strip(),
        source_url=source_url,
        overview=overview,
        intended_learning_outcomes=_list_after_heading(
            _find_heading(soup, "Intended learning outcomes")
        ),
        prerequisites=_following_text(_find_heading(soup, "Prerequisites")),
        corequisites=_following_text(_find_heading(soup, "Corequisites")),
        offerings=_table_values(soup, "Availability"),
        assessments=_parse_assessments(
            assessment_section if isinstance(assessment_section, Tag) else None
        ),
        hurdle_requirements=hurdle_requirements,
        coordinators=coordinators,
        contact_hours=_table_values(soup, "Contact hours"),
        contact_emails=contact_emails,
        last_updated=last_updated_match.group(1).strip() if last_updated_match else "",
    )


def _is_challenge_page(title: str, body_text: str) -> bool:
    content = f"{title}\n{body_text}".casefold()
    return any(
        marker in content
        for marker in (
            "pardon our interruption",
            "incapsula incident",
            "request unsuccessful. incapsula",
            "verify you are human",
        )
    )


def _save_snapshot(
    record: HandbookRecord,
    html: str,
    output_dir: Path,
) -> Path:
    content_hash = hashlib.sha256(html.encode("utf-8")).hexdigest()
    relative_snapshot_path = Path(
        str(record.year),
        "snapshots",
        record.subject_code,
        f"{content_hash}.html",
    )
    snapshot_path = output_dir / relative_snapshot_path
    snapshot_path.parent.mkdir(parents=True, exist_ok=True)
    if not snapshot_path.exists():
        temporary_path = snapshot_path.with_suffix(".html.tmp")
        temporary_path.write_text(html, encoding="utf-8")
        temporary_path.replace(snapshot_path)

    entry = asdict(record)
    entry.update(
        {
            "scraped_at": datetime.now(timezone.utc).isoformat(),
            "content_sha256": content_hash,
            "snapshot_path": relative_snapshot_path.as_posix(),
        }
    )
    manifest_path = output_dir / str(record.year) / "subjects.jsonl"
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    entries: list[dict[str, object]] = []
    if manifest_path.exists():
        for line in manifest_path.read_text(encoding="utf-8").splitlines():
            existing_entry = json.loads(line)
            if (
                existing_entry.get("subject_code") != record.subject_code
                or existing_entry.get("content_sha256") != content_hash
            ):
                entries.append(existing_entry)
    entries.append(entry)

    temporary_manifest = manifest_path.with_suffix(".jsonl.tmp")
    temporary_manifest.write_text(
        "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in entries),
        encoding="utf-8",
    )
    temporary_manifest.replace(manifest_path)
    return snapshot_path


def scrape_handbook(
    page: Page,
    year: int,
    subject_codes: tuple[str, ...],
    output_dir: Path,
    delay_seconds: float = DEFAULT_DELAY_SECONDS,
    max_subjects: int | None = None,
) -> int:
    """Fetch selected subjects using paced browser navigation."""
    if delay_seconds < MIN_DELAY_SECONDS:
        raise ValueError(f"delay_seconds must be at least {MIN_DELAY_SECONDS}")
    if max_subjects is not None and max_subjects < 1:
        raise ValueError("max_subjects must be at least 1")

    normalized_codes = tuple(dict.fromkeys(code.upper() for code in subject_codes))
    if not normalized_codes or any(not SUBJECT_CODE.fullmatch(code) for code in normalized_codes):
        raise ValueError("subject_codes must contain valid Handbook subject codes")

    robots = RobotFileParser(ROBOTS_URL)
    robots.read()
    page.set_default_navigation_timeout(60_000)
    seen_codes: set[str] = set()
    request_count = 0
    saved_count = 0

    def navigate(url: str) -> str:
        nonlocal request_count
        if not robots.can_fetch("*", url):
            raise HandbookAccessError(f"robots.txt disallows {url}")
        if request_count:
            time.sleep(delay_seconds)

        response = page.goto(url, wait_until="domcontentloaded")
        request_count += 1
        if response is not None and response.status >= 400:
            raise HandbookAccessError(
                f"Handbook returned HTTP {response.status} for {url}"
            )
        if urlparse(page.url).hostname != urlparse(BASE_URL).hostname:
            raise HandbookAccessError(f"Handbook redirected outside its site: {page.url}")

        try:
            page.locator("h1").first.wait_for(state="visible", timeout=15_000)
        except PlaywrightTimeoutError as error:
            body_text = page.locator("body").inner_text()
            title = page.title()
            if _is_challenge_page(title, body_text):
                raise HandbookAccessError(f"Handbook challenge returned for {url}") from error
            if not title.strip() and not body_text.strip():
                status = response.status if response is not None else "unknown"
                raise HandbookAccessError(
                    f"Handbook returned an empty page (HTTP {status}) for {url}"
                ) from error
            raise HandbookAccessError(f"Handbook page did not render a heading: {url}") from error

        title = page.title()
        body_text = page.locator("body").inner_text()
        if _is_challenge_page(title, body_text):
            raise HandbookAccessError(f"Handbook challenge returned for {url}")
        return page.content()

    for subject_code in normalized_codes:
        if subject_code in seen_codes:
            continue
        seen_codes.add(subject_code)

        print_url = build_subject_print_url(year, subject_code)
        subject_html = navigate(print_url)
        record = parse_subject_page(subject_html, print_url, year)
        if record.subject_code != subject_code:
            raise ValueError(
                f"Requested {subject_code}, received {record.subject_code}"
            )
        _save_snapshot(record, subject_html, output_dir)
        saved_count += 1
        print(f"Saved {record.subject_code}")
        if max_subjects is not None and saved_count >= max_subjects:
            return saved_count

    return saved_count


def main() -> None:
    """Fetch priority 2027 Handbook subjects."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--year", type=int, default=2027, help="Handbook year")
    parser.add_argument(
        "--subject-codes",
        nargs="+",
        choices=HIGH_PRIORITY_SUBJECT_CODES,
        default=HIGH_PRIORITY_SUBJECT_CODES,
        help="Priority subject codes to fetch",
    )
    parser.add_argument(
        "--delay-seconds",
        type=float,
        default=DEFAULT_DELAY_SECONDS,
        help="Minimum pause between page navigations",
    )
    parser.add_argument(
        "--max-subjects",
        type=int,
        help="Stop after saving this many subjects",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("data/raw/handbook"),
        help="Directory for JSONL records and HTML snapshots",
    )
    args = parser.parse_args()
    if args.delay_seconds < MIN_DELAY_SECONDS:
        parser.error(f"--delay-seconds must be at least {MIN_DELAY_SECONDS}")
    if args.max_subjects is not None and args.max_subjects < 1:
        parser.error("--max-subjects must be at least 1")

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            count = scrape_handbook(
                page=page,
                year=args.year,
                subject_codes=tuple(args.subject_codes),
                output_dir=args.output_dir,
                delay_seconds=args.delay_seconds,
                max_subjects=args.max_subjects,
            )
        except HandbookAccessError as error:
            parser.exit(1, f"Handbook ingestion stopped: {error}\n")
        finally:
            browser.close()

    print(f"Saved {count} Handbook subjects to {args.output_dir / str(args.year)}")


if __name__ == "__main__":
    main()
