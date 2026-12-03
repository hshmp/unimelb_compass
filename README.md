# UniMelb Compass

**Connecting what students study with the research and industries shaping
Melbourne.**

UniMelb Compass is a Databricks lakehouse project that brings together
University of Melbourne subject information, academic research, and local
business data. The goal is to help students explore subject pathways and see
how university expertise connects to research activity and Melbourne's
industry landscape.

## Data and architecture

```text
UniMelb Handbook +----\
OpenAlex --------+-----+--> Raw ingestion --> Curated Delta tables --> App
City of Melbourne+----/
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

- A bounded OpenAlex ingestion command fetches a page of up to 100 University
  of Melbourne works and preserves the raw API response.
- A Databricks loader writes raw works to Unity Catalog Delta table
  `workspace.default.openalex_works_raw`. It uses parameterized SQL and merges
  by OpenAlex work ID so rerunning a batch does not duplicate records.
- Databricks Asset Bundles deploy the project to a development workspace.
- Local tests cover the fetch request and Delta merge behavior.

The small initial OpenAlex query can run without an API key. The current
ingester fetches one page; it does not yet implement multi-page extraction.

## Technology

Python, Databricks Asset Bundles, Databricks SDK, Unity Catalog, Delta Lake,
OpenAlex API, and pytest.

## Roadmap

- Add UniMelb Handbook subject ingestion and parser tests.
- Add CLUE business ingestion with attribution and licensing carried through
  derived data.
- Build normalized Silver tables and curated Gold joins across subjects,
  research, and place-based industry data.
- Develop the searchable student-facing application.

## Development checks

```powershell
python -m pip install -e ".[dev]"
python -m pytest
python -m ruff check .
```

Running the Databricks loader or deploying requires an authenticated local
Databricks CLI profile and an available SQL warehouse. Credentials and
workspace-specific settings are kept out of the repository.
