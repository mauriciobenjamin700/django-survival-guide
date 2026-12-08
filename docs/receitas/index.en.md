# Recipes: an examples guide for the libraries

The [Ecosystem libraries](../libs/index.md) section explains **what** each
library does, and [Production stack](../libs/production-stack.md) shows **which
ones go together**. This section is the next step: **how to use each one day to
day**, with complete examples on the guide's blog and the traps that only show up
when the library runs in production.

!!! quote "Think like a child 🧒"
    The library catalog is the **list of ingredients**. The recipes are
    **grandma's notebook**: the right amount, the order things go into the pot,
    and the note in the margin ("don't let it boil, or it curdles"). Those notes
    come from someone who already got it wrong.

## How to read a recipe

Every library follows the same format:

1. **📖 Official documentation**: the link to the source. When the recipe and
   the docs disagree, the official docs win.
2. **Installation** with `uv add` and the minimum settings.
3. **A complete example** you can copy and run in the `example/` project.
4. **Warnings** (`warning`, `tip`, `danger`) with what tends to go wrong in real
   systems: middleware order, pinned versions, slow queries, security holes.
5. **Goes well with**: the libraries that usually come along.

## The recipe map

| Recipe | Libraries |
| --- | --- |
| [API](api.md) | DRF, simplejwt, django-filter, drf-spectacular, drf-nested-routers, generic-relations, cors-headers |
| [Login security](login-security.md) | django-axes, django-otp, two-factor-auth, django-sesame, allauth, role-permissions, Argon2, waffle |
| [Background and real time](background.md) | Celery, celery-beat, Flower, Channels, channels-redis, Daphne, Redis cache |
| [Data and audit](data-audit.md) | django-reversion, django-dirtyfields, django-import-export, django-taggit |
| [A better admin](admin.md) | django-autocomplete-light, admin-autocomplete-filter, admin-sortable2 |
| [Documents](documents.md) | pandas, openpyxl, xlsxwriter, WeasyPrint, ReportLab, pypdf, pdfminer.six, pyHanko, docxtpl |
| [Brazil](brazil.md) | django-localflavor, phonenumber-field, python-dateutil, Babel, money in cents |
| [External integrations](integrations.md) | requests, httpx, tenacity, zeep, django-storages, python-magic |
| [Testing and dev](testing-dev.md) | pytest-django, xdist, model_bakery, factory_boy, time-machine, debug-toolbar, silk, ruff |
| [AI](ai.md) | openai, anthropic, mcp |

!!! tip "Don't install the whole recipe"
    Each page brings several libraries for the same theme, but you rarely need
    all of them. Start with Django's built-in feature (see
    [Use the built-in first](../libs/production-stack.md#use-the-built-in-first))
    and add a library when the problem shows up.

## Recap

- The catalog says **what** it is; a recipe says **how** to use it and **where**
  it tends to break.
- Every recipe links to the official docs, has a complete example and warnings
  from production use.
- Choose by the problem, not by the list: built-in first, a library when needed.

Start with the one almost every project has: the [API](api.md).
