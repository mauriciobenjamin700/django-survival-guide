.PHONY: help install docs-serve docs-build docs-deploy docs-lint docs-fix docs-screenshots imports run migrate seed test lint format fix type check

PORT ?= 8000

help:  ## Lista os comandos disponíveis
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-17s\033[0m %s\n", $$1, $$2}'

install:  ## Instala dependências (app + docs + dev)
	uv sync --all-groups

docs-serve:  ## Sobe o servidor de docs MkDocs (use PORT=8001 para trocar a porta)
	uv run mkdocs serve -a 127.0.0.1:$(PORT)

docs-build:  ## Compila o site de docs em modo estrito e gera os llms.txt
	uv run mkdocs build --strict
	uv run --group docs python scripts/build_llms_txt.py

docs-deploy:  ## Publica o site na branch gh-pages (build local, sem Actions)
	uv run --group docs mkdocs build --strict
	uv run --group docs python scripts/build_llms_txt.py
	uv run --group docs ghp-import -n -o -p -f site

docs-lint:  ## Confere a ordem dos imports nos blocos de código da doc
	uv run python scripts/check_doc_blocks.py

docs-fix:  ## Ordena os imports nos blocos de código da doc
	uv run python scripts/check_doc_blocks.py --fix

docs-screenshots:  ## Recaptura as imagens de docs/img com Playwright
	uv run --with playwright playwright install chromium
	uv run --with playwright python scripts/capture_screenshots.py

run:  ## Sobe o servidor Django (use PORT=8001 para trocar a porta)
	cd example && uv run python manage.py runserver $(PORT)

migrate:  ## Aplica as migrações do banco
	cd example && uv run python manage.py migrate

seed:  ## Popula o blog com dados de exemplo
	cd example && uv run python manage.py seed_blog

test:  ## Roda a suíte de testes
	uv run pytest -q

lint:  ## Verifica lint (ruff), sem alterar
	uv run ruff check .

format:  ## Formata o código (ruff format)
	uv run ruff format .

fix:  ## Aplica todo autofix do ruff + formata (código e blocos da doc)
	uv run ruff check --fix .
	uv run ruff format .
	uv run python scripts/check_doc_blocks.py --fix

imports:  ## Confere os contratos de import entre apps (import-linter)
	cd example && uv run lint-imports --config ../pyproject.toml

type:  ## Checagem de tipos (mypy + django-stubs)
	uv run mypy example
	uv run mypy example_async

check: lint docs-lint imports type test  ## Roda todos os portões (lint + doc + tipos + testes)
