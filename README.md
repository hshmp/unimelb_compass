# UniMelb Compass

**Connecting what students study with the research and industries shaping
Melbourne.**

UniMelb Compass is a Databricks lakehouse project that brings together
University of Melbourne subject information, academic research, and local
business data. The goal is to help students explore subject pathways and see
how university expertise connects to research activity and Melbourne's
industry landscape.

## Data and architecture

```mermaid
flowchart LR
    H[UniMelb Handbook] --> I[Raw ingestion]
    O[OpenAlex] --> I
    C[City of Melbourne CLUE] --> I
    I --> D[Delta tables]
    D --> A[Exploration app]
```

- **Handbook:** subject codes, prerequisites, semester offerings, contact
  hours, assessment and hurdle requirements, learning outcomes, and
  coordinators.
- **OpenAlex:** University of Melbourne publications, citations, and research
  topics, filtered by ROR `01ej9dk98`.
- **City of Melbourne CLUE:** business locations and industry classifications
  in Parkville and Melbourne CBD, including technology, biotechnology, finance,
  and engineering.

## Implemented

- OpenAlex supports resumable cursor pagination for the rolling five-year
  University of Melbourne publication window. The full backfill requires a
  free OpenAlex API key in the local, Git-ignored `.env` file.
- CLUE's 2024 export is filtered to Parkville and Melbourne CBD. All 11,197
  records are loaded into `workspace.default.melb_clue_establishments_raw` with
  CC BY 4.0 attribution.
- Raw OpenAlex pages load into `workspace.default.openalex_works_5y_raw` with
  parameterized SQL and an idempotent merge by work ID. The initial three-work
  test batch remains in `workspace.default.openalex_works_raw`.
- The Handbook scraper starts with 12 priority undergraduate subjects across
  computing, software, mathematics, and data. It opens subject print pages
  directly by code, checks `robots.txt`, waits two seconds between pages, and
  stops if access is denied.
- Handbook JSONL manifests upsert into
  `workspace.default.handbook_subjects_raw` by year and subject code, retaining
  the latest content hash and raw record.
- Databricks Asset Bundles deploy the project to a development workspace.
- Local tests cover source filters, paging, Handbook extraction, and idempotent
  Delta merges.

The scraper writes Handbook records and content-addressed HTML snapshots
locally under `data/raw/handbook/2027`. The JSONL manifest can be merged into
Unity Catalog with the Handbook loader.

## Technology

Python, Playwright, Beautiful Soup, Databricks Asset Bundles, Databricks SDK,
Unity Catalog, Delta Lake, OpenAlex API, and pytest.

## Next

- Complete the five-year OpenAlex backfill.
- Load Handbook snapshots into Unity Catalog and compare historical changes.
- Build normalized Silver tables and curated Gold joins across subjects,
  research, and place-based industry data.
- Develop the searchable student-facing application.

## Development checks

```powershell
python -m pip install -e ".[dev]"
python -m pytest
python -m ruff check .
```

For the OpenAlex backfill, copy `.env.example` to `.env`, add your free API key,
and run:

```powershell
python -m ingest.fetch_openalex --all
$runDir = Get-ChildItem data\raw\openalex\from-* -Directory |
    Sort-Object LastWriteTime -Descending |
    Select-Object -First 1 -ExpandProperty FullName
python -m ingest.load_openalex_to_delta $runDir `
    --warehouse-id "your-warehouse-id" `
    --profile UNIMELB_COMPASS
```

Install Chromium once, then scrape the priority subjects:

```powershell
python -m playwright install chromium
python -m ingest.fetch_handbook --year 2027
python -m ingest.load_handbook_to_delta `
    data\raw\handbook\2027\subjects.jsonl `
    --warehouse-id "your-warehouse-id" `
    --profile UNIMELB_COMPASS
```

The Handbook scraper waits two seconds between navigations by default. Select
individual priority subjects with `--subject-codes COMP10001 MAST10005`.

Do not commit `.env`.

Running Databricks loaders requires an authenticated local Databricks CLI
profile and an available SQL warehouse. Credentials and workspace-specific
settings are kept out of the repository.
