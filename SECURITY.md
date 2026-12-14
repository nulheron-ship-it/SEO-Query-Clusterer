# Security Policy

## Supported Versions

| Version | Supported |
|---|---|
| `1.19.x` | Yes |
| `< 1.19` | No |

## Reporting a Vulnerability

Please **do not** report security vulnerabilities through public GitHub issues.

If you discover a security issue (for example, credential leakage, unsafe deserialization, or formula/path injection), please report it privately using GitHub's **Security Advisories** feature (`Security` → `Advisories` → `Report a vulnerability` on this repository).

Please include:
- A clear description of the vulnerability and affected file/function.
- Steps to reproduce or a minimal proof of concept.
- Potential impact.

## Security Design Notes

- **Local-only credentials:** API keys (`ai_config.json`) and Search Console OAuth tokens (`search_console_config.json`) are stored locally next to the executable/script, ignored by `.gitignore`, and never bundled into `.exe` builds.
- **No telemetry:** The application sends network requests only when you explicitly invoke the AI assistant, Search Console APIs, or optional model downloads.
- **Excel export safety:** Text columns are sanitized before XLSX serialization via `sanitize_for_excel()` in `group_queries.py`.
