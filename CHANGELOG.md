# Changelog

All notable changes to **SEO-Query-Clusterer** will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- English-first `README.md` (with `README.ru.md` preserved), `CONTRIBUTING.md`, `SECURITY.md`, and `CHANGELOG.md`.
- GitHub Issue/PR templates and Dependabot configuration (`.github/dependabot.yml`).
- Cross-platform headless `pytest` suite (`tests/test_core.py`) and GitHub Actions CI workflow (`.github/workflows/ci.yml`) running on Ubuntu and Windows.

## [1.19.1] - 2026-12-14

### Added
- Initial public open-source release of **SEO-Query-Clusterer**.
- Two-level semantic & rule-based clustering (`group_queries.py`) with search-query and video-title profiles.
- CustomTkinter desktop GUI (`gui_clusterer.py`) with drag-and-drop editing, 20-step Undo, session save/load, and traffic trend filters.
- Topic Markers window with configurable `min_df` / `top_n` / `subtopic_max` thresholds, continuous numbering across rubric and subtopic markers, and `pymorphy3` lemmatization.
- Streaming multi-sheet Excel (`.xlsx`) and CSV export with automatic 1M-row sheet splitting and native Excel charts.
- Official Yandex.Webmaster and Google Search Console API integration (`search_console.py`) and streaming multi-GB Webmaster archive indexer (`webmaster_index.py`).
- Optional AI assistant (`ai_engine.py`) supporting OpenRouter and NVIDIA NIM.
- GitHub Actions automated Windows `.exe` release build workflow (`.github/workflows/release.yml`, built without heavy `embed_model`).
