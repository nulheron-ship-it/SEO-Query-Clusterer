# SEO-Query-Clusterer

[![CI](https://github.com/nulheron-ship-it/SEO-Query-Clusterer/actions/workflows/ci.yml/badge.svg)](https://github.com/nulheron-ship-it/SEO-Query-Clusterer/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/nulheron-ship-it/SEO-Query-Clusterer)](https://github.com/nulheron-ship-it/SEO-Query-Clusterer/releases/latest)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)

> **English** | [Русская версия (README.ru.md)](README.ru.md)

**SEO-Query-Clusterer** is an open-source desktop application (CustomTkinter GUI + CLI engine) for two-level semantic clustering of search queries and video titles into a **Category → Subcategory → Queries** taxonomy, complete with drag-and-drop manual curation, traffic & trend analytics, multi-sheet Excel reporting, morphology-aware Topic Markers, Search Console / Webmaster integrations, and an optional AI assistant.

---

## Screenshots

![SEO-Query-Clusterer Results View](docs/screenshots/gui_results.png)

*Topic Markers window (`pymorphy3` lemmatization & continuous numbering):*

![Topic Markers Window](docs/screenshots/topic_markers.png)

---

## Key Features

- **Two-Level Hybrid Clustering (`group_queries.py`)**
  - **Categories (top level):** Deterministic, transparent rule matching (`RULES`) with three built-in profiles: Russian search queries (`queries`), Russian video titles (`titles`), and English queries/titles (`en`).
  - **Subcategories (second level):** Rule-based matching (`SUBRULES`) combined with automatic clustering of remaining items using TF-IDF + TruncatedSVD + KMeans/MiniBatchKMeans with silhouette-based `k` selection (or optional offline semantic embeddings via `model2vec`).
- **Interactive Desktop GUI (`gui_clusterer.py`)**
  - Imports `.xlsx`, `.xls`, `.csv`, and `.txt` (including multi-period traffic tables and URL columns).
  - Tree view with drag-and-drop reorganization, merging, renaming, text filtering, and **20-step Undo**.
  - Save & restore full working sessions (`.csv` / `.xlsx`).
  - Built-in traffic trend filters (`grown`, `fallen`, `awake from zero`, `zero`, `flat`).
- **Topic Markers (`compute_topic_markers`)**
  - Sparse matrix aggregation with `pymorphy3` Russian lemmatization to surface high-precision category and subtopic marker words with continuous numbering.
- **Production Excel & CSV Reporting**
  - Multi-sheet `.xlsx` export: category summary, full subcategory breakdown, trend & zero-growth analysis, native Excel charts, rule-idea suggestions, and automatic sheet splitting above Excel's 1M-row limit.
- **Search Consoles & Streaming Webmaster Index**
  - Official **Google Search Console** & **Yandex.Webmaster** API integration (`search_console.py`) for real impressions, clicks, and average positions ([setup guide](docs/SEARCH_CONSOLES.md)).
  - Memory-efficient streaming parser (`webmaster_index.py`) for multi-gigabyte Yandex.Webmaster URL dumps with a compact local cache.
- **Optional AI Assistant (`ai_engine.py`)**
  - Supports **OpenRouter** and **NVIDIA NIM** for dissolving miscellaneous (`разное`) clusters, generating RegEx rules, and tagging video intents.

---

## Quick Start

### Option A: Windows Prebuilt Executable

1. Download the latest archive (`SEO-Query-Clusterer-v1.19.1-win64.zip`) from [GitHub Releases](https://github.com/nulheron-ship-it/SEO-Query-Clusterer/releases/latest).
2. Extract it and run `SEO_Query_Clusterer\SEO_Query_Clusterer.exe`.

> Prebuilt releases exclude heavy embedding model weights (`~500 MB`) and use TF-IDF + SVD + `pymorphy3` out of the box.

### Option B: Run from Source / Package (Python 3.10+)

```bash
git clone https://github.com/nulheron-ship-it/SEO-Query-Clusterer.git
cd SEO-Query-Clusterer
pip install -e ".[morph]"
```

Launch the desktop GUI:

```bash
seo-clusterer-gui
# or: python gui_clusterer.py
```

Or run the CLI pipeline directly (supports Russian `queries`/`titles` and English `en` profiles):

```bash
seo-clusterer -i queries.csv -o grouped.xlsx --profile en --no-embeddings
# or: python group_queries.py
```

---

## Running Tests

```bash
pip install pytest
pytest -v
```

GitHub Actions CI runs syntax checks and the headless `pytest` suite on every push and pull request across both `ubuntu-latest` and `windows-latest`.

---

## Optional Offline Semantic Embeddings (`model2vec`)

Heavy model weights are intentionally **not** stored in this repository. If you want `model2vec` semantic clustering offline:

```bash
pip install model2vec
python make_embed_model.py
```

This downloads `minishlab/potion-multilingual-128M` into `./embed_model` (gitignored).

---

## Building the Windows `.exe` Locally

```bat
pip install pyinstaller
build_gui.bat
```

By default, `build_gui.bat` produces a compact build at `dist\SEO_Query_Clusterer\SEO_Query_Clusterer.exe` without `embed_model`. Pass `--with-model` to bundle a local `./embed_model` directory.

---

## Security & Portable Storage

All runtime configs and caches are stored strictly **next to the application** (never in `AppData`):

- `ai_config.json` — OpenRouter / NVIDIA NIM API keys (see [ai_config.example.json](ai_config.example.json))
- `search_console_config.json` — Google Search Console / Yandex.Webmaster OAuth credentials
- `webmaster_index_config.json`, `sc_cache/`, `wm_cache/` — index settings and local caches

All credential and cache files are listed in [.gitignore](.gitignore) and excluded from `.exe` builds. See [SECURITY.md](SECURITY.md) for reporting vulnerabilities.

---

## Contributing & Changelog

- Contributions are welcome! Please read [CONTRIBUTING.md](CONTRIBUTING.md) before opening a pull request.
- See [CHANGELOG.md](CHANGELOG.md) for release history.

## Author & License

Developed by **Pavel Rylou** · Licensed under the [MIT License](LICENSE).
