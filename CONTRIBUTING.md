# Contributing to SEO-Query-Clusterer

Thank you for your interest in contributing to **SEO-Query-Clusterer**!

## Ways to Contribute

- **Bug reports:** Use the [Bug Report template](.github/ISSUE_TEMPLATE/bug_report.md) and include your OS, Python version (or `.exe` release version), reproduction steps, and logs.
- **Feature requests:** Use the [Feature Request template](.github/ISSUE_TEMPLATE/feature_request.md).
- **Rule & taxonomy improvements:** Extend `RULES`, `SUBRULES`, `TITLE_RULES_EXTRA`, or `TITLE_SUBRULES` in `group_queries.py` with clean, tested regular expressions.
- **Code & tests:** Submit focused pull requests with tests covering your changes.

## Local Development Setup

Python **3.10+** is required.

```bash
git clone https://github.com/nulheron-ship-it/SEO-Query-Clusterer.git
cd SEO-Query-Clusterer
python -m venv .venv
# Linux/macOS: source .venv/bin/activate
# Windows: .venv\Scripts\activate
pip install --upgrade pip
pip install -r requirements.txt pytest
```

## Running Checks Before Submitting a PR

1. **Syntax check:**
   ```bash
   python -m py_compile gui_clusterer.py group_queries.py ai_engine.py search_console.py webmaster_index.py make_embed_model.py
   ```
2. **Automated test suite:**
   ```bash
   pytest -v
   ```

## Coding & Hygiene Guidelines

- Keep changes targeted and avoid unnecessary refactoring outside the scope of your PR.
- Keep all generated configs, caches, and logs **portable next to the application** (`_writable_dir()` / `USER_DIR`); do not write to `AppData` or OS user directories.
- **Never commit** API keys, OAuth tokens, `ai_config.json`, `search_console_config.json`, `embed_model/`, `dist/`, `build/`, or sample user datasets.
- Do not include proprietary company branding or personal local file paths.
