# Roadmap do Django Survival Guide

Roadmap de expansão da documentação, montado a partir de pesquisa web profunda
(docs oficiais do Django 6.0, currículos/livros consagrados — Vincent, Two Scoops,
testdriven.io, roadmap.sh — e o ecossistema real: State of Django 2025, djangopackages,
awesome-django).

**Legenda:** `[6.0]` novidade do Django 6.0 · `[plan]` já estava no backlog ·
`[novo]` descoberto na pesquisa · níveis: 🟢 iniciante · 🟡 intermediário · 🔴 avançado ·
status: ✅ coberto em `docs/` · ⏳ pendente.

> **Auditoria (2026-12-26):** quase todo o roadmap já foi implementado em
> `docs/`. Restam apenas **componentes via `django-cotton`/`django-components`**
> (P4) e **screenshots renderizados com Playwright** (P8).

---

## P0 — Novidades do Django 6.0 (crítico p/ um guia "2026")

Um guia que se diz de Django 6.0/2026 sem isto nasce desatualizado.

| Status | Tópico | Onde está | Nível |
| --- | --- | --- | --- |
| ✅ | `[6.0]` **Tasks framework** (background nativo) | `docs/referencia/tasks.md` | 🟡 |
| ✅ | `[6.0]` **Content Security Policy nativa** (`django.middleware.csp`) | `docs/referencia/csp.md` | 🟡 |
| ✅ | `[6.0]` **Template partials** (`{% partialdef %}`/`{% partial %}`) | `docs/referencia/template-partials.md` | 🟢🟡 |
| ✅ | `[6.0]` **Composite primary keys** | `docs/referencia/composite-keys.md` | 🔴 |

## P1 — Fundamentos ausentes (must-have universal)

Citados por **todas** as fontes; antes ausentes ou rasos.

| Status | Tópico | Onde está | Nível |
| --- | --- | --- | --- |
| ✅ | `[novo]` **Custom user model (cedo!)** | `docs/tutorial/custom-user.md`, `docs/referencia/custom-user.md` | 🟡 |
| ✅ | `[novo]` **Reset/troca de senha + envio de e-mail** | `docs/referencia/email-senhas.md` | 🟢🟡 |
| ✅ | `[novo]` **Segurança a fundo** | `docs/referencia/security.md` | 🟡🔴 |
| ✅ | `[plan]` **Permissões detalhadas** + `[novo]` object-level | `docs/referencia/permissions.md` | 🟡 |
| ✅ | `[novo]` **Config/12-factor** | `docs/referencia/config-ambientes.md` | 🟡 |
| ✅ | `[novo]` **Logging + error reporting** | `docs/referencia/logging.md` | 🟡 |
| ✅ | `[plan]` **Performance & otimização** | `docs/referencia/performance.md` | 🟡 |

## P2 — ORM/dados avançado + apps contrib

| Status | Tópico | Onde está | Nível |
| --- | --- | --- | --- |
| ✅ | `[novo]` **Herança de modelos** (abstract/multi-table/proxy) + **custom managers** | `docs/referencia/model-inheritance.md` | 🟡 |
| ✅ | `[novo]` **Full-text search (Postgres)** | `docs/referencia/search-postgres.md` | 🟡🔴 |
| ✅ | `[novo]` **Multi-DB + routers, raw SQL, data migrations (`RunPython`), fixtures, `GeneratedField`** | `docs/referencia/advanced-db.md` | 🟡🔴 |
| ✅ | `[novo]` **`django.contrib.postgres`** | `docs/referencia/contrib-postgres.md` | 🔴 |
| ✅ | `[novo]` **Apps contrib**: sitemaps, syndication (RSS/Atom), humanize, sites, redirects, flatpages | `docs/referencia/contrib-apps.md` | 🟢🟡 |
| ✅ | `[novo]` **Libs de dados**: model-utils, simple-history/auditlog/reversion, import-export, taggit, mptt/treebeard, money, phonenumber | `docs/libs/data-libs.md`, `docs/receitas/data-audit.md` | 🟡 |

## P3 — API moderna

| Status | Tópico | Onde está | Nível |
| --- | --- | --- | --- |
| ✅ | `[novo]` **DRF a fundo** | `docs/advanced/drf-advanced.md` | 🟡🔴 |
| ✅ | `[novo]` **django-ninja** | `docs/libs/django-ninja.md` | 🟡 |
| ✅ | `[novo]` **GraphQL (Strawberry Django)** | `docs/libs/graphql.md` | 🔴 |

## P4 — Frontend / UI

| Status | Tópico | Onde está | Nível |
| --- | --- | --- | --- |
| ✅ | `[plan]` **UI/estilização** (Bootstrap/Tailwind/**crispy-forms**+crispy-bootstrap5) | `docs/frontend/styling.md` | 🟢🟡 |
| ✅ | `[plan]` **HTMX/Alpine** + `[6.0]` partials | `docs/frontend/htmx.md`, `docs/referencia/template-partials.md` | 🟡 |
| ⏳ | `[novo]` **django-cotton / django-components** (componentes de template) | Ainda sem seção dedicada | 🟡 |
| ✅ | `[novo]` **django-tables2** | `docs/libs/ui-libs.md` | 🟡 |
| ✅ | `[novo]` **django-unfold** (admin 2026, Tailwind) | `docs/libs/ui-libs.md` | 🟡 |
| ✅ | `[novo]` **WYSIWYG** (tinymce/ckeditor-5/summernote) + **django-vite/webpack-loader** | `docs/libs/ui-libs.md` | 🟢🟡 |

## P5 — Observabilidade / Ops

| Status | Tópico | Onde está | Nível |
| --- | --- | --- | --- |
| ✅ | `[novo]` **Sentry** (sentry-sdk) | `docs/referencia/observability.md` | 🟢🟡 |
| ✅ | `[novo]` **structlog** | `docs/referencia/observability.md` | 🟡 |
| ✅ | `[novo]` **django-prometheus / OpenTelemetry** | `docs/referencia/observability.md` | 🟡🔴 |
| ✅ | `[novo]` **django-health-check** | `docs/referencia/observability.md` | 🟡 |
| ✅ | `[novo]` **django-silk** (profiling) + `[plan]` **feature flags** (waffle) | `docs/referencia/observability.md`, `docs/referencia/real-world-patterns.md` | 🟡 |

## P6 — Integrações e recursos

| Status | Tópico | Onde está | Nível |
| --- | --- | --- | --- |
| ✅ | `[plan]` **Consumir APIs externas** (requests/httpx sync+async) | `docs/referencia/external-apis.md` | 🟡 |
| ✅ | `[novo]` **Pagamentos/Stripe** (checkout, webhooks) | `docs/libs/payments-stripe.md` | 🟡🔴 |
| ✅ | `[plan]` **Relatórios PDF** (WeasyPrint) + `[novo]` **CSV output** | `docs/referencia/file-generation.md` | 🟡 |
| ✅ | `[plan]` **Scraping com Selenium** | `docs/libs/scraping-selenium.md` | 🟡 |
| ✅ | `[novo]` **File uploads a fundo + conditional GET/ETag** | `docs/referencia/file-uploads.md` | 🟡 |

## P7 — Qualidade e entrega

| Status | Tópico | Onde está | Nível |
| --- | --- | --- | --- |
| ✅ | `[plan]` **Aprofundar testes** | `docs/advanced/testing-advanced.md` | 🟡 |
| ✅ | `[plan]` **Playwright E2E** | `docs/advanced/e2e-playwright.md` | 🟡 |
| ✅ | `[novo]` **pre-commit + CI/CD (ensinar)** | `docs/sobre/ci-cd.md` | 🟢🟡 |
| ✅ | `[novo]` **Deploy PaaS** (Fly/Railway/Render) + Granian (menção) + k8s/secrets | `docs/referencia/deploy-paas.md` | 🟡🔴 |

## P8 — Pedagógico / polimento

| Status | Tópico | Onde está | Nível |
| --- | --- | --- | --- |
| ✅ | `[novo]` **Capstone "projeto real fim-a-fim"** | `docs/advanced/capstone.md` | 🟡 |
| ✅ | `[plan]` **Aprofundar HTML/CSS/JS** | `docs/frontend/html.md`, `css.md`, `javascript.md` | 🟢 |
| ⏳ | `[plan]` **Imagens nos exemplos visuais** (screenshots renderizados via Playwright com legenda) | Ainda sem imagens em `docs/` | 🟢 |
| ✅ | `[plan]` **Padrões do mundo real** | `docs/referencia/real-world-patterns.md` | 🔴 |

---

## O que ainda falta

1. **P4 — `django-cotton` / `django-components`**: adicionar seção/exemplo de componentes de template reutilizáveis (ex.: em `docs/frontend/htmx.md` ou `docs/libs/ui-libs.md`).
2. **P8 — Imagens nos exemplos visuais**: capturar screenshots renderizados (Playwright) das páginas do blog de exemplo e embutir com legenda nas páginas visuais.

## Fontes

- Django 6.0 release notes — <https://docs.djangoproject.com/en/6.0/releases/6.0/>
- Django docs (topics/howto/ref) — <https://docs.djangoproject.com/en/6.0/>
- State of Django 2025 (JetBrains) — <https://blog.jetbrains.com/pycharm/2025/10/the-state-of-django-2025/>
- Top packages 2025 (Wagtail) — <https://wagtail.org/blog/the-2025-state-of-djangos-top-packages/>
- Essential 3rd-party packages (LearnDjango) — <https://learndjango.com/tutorials/essential-django-3rd-party-packages>
- roadmap.sh/django — <https://roadmap.sh/django>
- Two Scoops of Django · William S. Vincent (Beginners/APIs/Professionals) · testdriven.io
