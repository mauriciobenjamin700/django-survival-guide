# AGENTS.md

Instructions for AI coding agents contributing to **Django Survival Guide**.

## Repository structure

- `docs/` — Bilingual MkDocs Material guide (PT-BR default `page.md` + English `page.en.md`).
- `example/` — Runnable Django 6 + DRF blog app taught across the guide (`config/`, `apps/blog/`, `apps/accounts/`, `apps/core/`).
- `example_async/` — Standalone async Django example referenced by the async pages.
- `scripts/` — Repository tooling (`check_doc_blocks.py`, `build_llms_txt.py`, `capture_screenshots.py`).
- `mkdocs.yml` — Site configuration, `nav:`, and `nav_translations:` (under `i18n` → `en`).

## Setup and quality gates

```bash
uv sync --all-groups
make check        # lint + docs-lint + imports + type + test
make docs-build   # mkdocs build --strict + scripts/build_llms_txt.py
```

Both `make check` and `make docs-build` must pass cleanly before committing.

## Documentation rules

- Every page exists in **both** languages: `docs/<section>/<page>.md` (PT-BR) and `docs/<section>/<page>.en.md` (EN).
- Internal links always point to the PT filename (never include `.en` in markdown links).
- Register every new page in **both** `nav:` and `nav_translations:` in `mkdocs.yml`.
- Follow the FastAPI/tiangolo didactic style: short intro, `!!! quote "Pensa como criança 🧒"` / `"Think like a child 🧒"`, use case, complete runnable examples, admonitions, and `## Recap`.
- Code blocks must be complete, include imports, and pass import sorting (`make docs-lint`; autofix with `make docs-fix`).
- Python code uses double quotes, full type annotations, Google-style docstrings **in English**, and no inline comments (except a leading `# path/to/file.py` header comment).
- Images in `docs/img/` are generated: never edit them by hand, run `make docs-screenshots` after changing the example's templates. A localized image adds the `.en` suffix (`name.en.png`) and is still linked as `name.png`.

## Privacy

- Never mention real private projects, companies, or clients.
- Ground every example in the blog domain in `example/`.

## Publishing

- Documentation publishing is **local only**: run `make docs-deploy`.
- Never create GitHub Actions workflows in `.github/workflows/` or run `gh workflow run`.

## Commits

- Use Conventional Commits (`feat:`, `fix:`, `docs:`, `test:`, `refactor:`, `chore:`).
- Do **not** add any AI co-author trailer (no `Co-Authored-By`).
