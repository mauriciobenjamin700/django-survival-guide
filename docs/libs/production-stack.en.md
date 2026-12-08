# Production stack: libraries that go together

The other pages in this section introduce **one** library at a time. This one
goes the other way: it starts from a **large Django monolith in production**
(about a hundred apps, a REST API, background tasks, real time, crawlers,
document generation) and sorts everything it installs into the libraries that
are **worth repeating** in a new project — and the ones left out, with the
reason.

The focus is not each library on its own, it is **which ones combine**: picking
one usually pulls in the others from the same group.

!!! quote "Think like a child 🧒"
    Starting a project is like packing a **camping backpack**. The tent is
    useless without the stakes, and the flashlight without batteries. This page
    is the **list from someone who has camped many times**: what always goes in
    the bag together, and what was heavy and never used.

## Use case

You are starting a system that, in a few months, will have:

- an **API** used by a React front end and by integrations;
- a **login** that must resist password attacks and require 2FA for some roles;
- a **history** of who changed what, with undo from the admin;
- Excel and PDF **reports**, some digitally signed;
- scheduled and background **tasks**, plus real-time notifications;
- **Brazilian** data (CPF, CNPJ, CEP, phone numbers).

The question is: what to install, and what usually goes together?

## Possibilities

The map below groups the libraries by **layer**. Each group is a combination
that works together; the arrows show who depends on whom.

```mermaid
flowchart LR
    subgraph API
        DRF[djangorestframework] --> JWT[simplejwt]
        DRF --> FIL[django-filter]
        DRF --> SPEC[drf-spectacular]
        DRF --> NEST[drf-nested-routers]
    end
    subgraph Security
        AXES[django-axes]
        OTP[django-otp] --> TFA[django-two-factor-auth]
        CORS[django-cors-headers]
    end
    subgraph Background
        CEL[celery] --> BEAT[django-celery-beat]
        CEL --> FLOW[flower]
        CH[channels] --> CHR[channels-redis]
        CH --> DAPH[daphne]
    end
    subgraph Data
        REV[django-reversion]
        DIRTY[django-dirtyfields]
        IE[django-import-export]
    end
    REDIS[(Redis)] --- CHR
    REDIS --- CEL
    REDIS --- DR[django-redis]
```

### 1. API: DRF and its crew

[DRF](../advanced/drf.md) almost never travels alone. These libraries are the
"standard kit" found in nearly every project with an API:

| Library | Role in the kit | Learn more |
| --- | --- | --- |
| `djangorestframework` | Serializers, viewsets, permissions | [REST API with DRF](../advanced/drf.md) |
| `djangorestframework-simplejwt` | Token login for SPA/mobile | [Friends](afins.md) |
| `django-filter` | `?status=active&created__gte=...` with no code | [django-filter](django-filter.md) |
| `drf-spectacular` | OpenAPI 3 + Swagger generated from code | [Friends](afins.md) |
| `drf-nested-routers` | URLs like `/posts/1/comments/` | [DRF in depth](../advanced/drf-advanced.md) |
| `rest-framework-generic-relations` | Serialize a `GenericForeignKey` | [Content types](../referencia/contenttypes.md) |

They all meet in the `REST_FRAMEWORK` setting — that is where they plug in:

```python
# config/settings.py
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": (
        "rest_framework_simplejwt.authentication.JWTAuthentication",
        "rest_framework.authentication.SessionAuthentication",
    ),
    "DEFAULT_PERMISSION_CLASSES": ("rest_framework.permissions.IsAuthenticated",),
    "DEFAULT_FILTER_BACKENDS": (
        "django_filters.rest_framework.DjangoFilterBackend",
        "rest_framework.filters.SearchFilter",
        "rest_framework.filters.OrderingFilter",
    ),
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 50,
}
```

!!! tip "Session **and** JWT at the same time"
    Keeping `SessionAuthentication` next to JWT lets the admin and DRF's
    browsable API work with the normal login, while the front end and the
    integrations use tokens. Both live together with no conflict.

### 2. Login security: axes + 2FA + CORS

Three libraries that solve **different** threats, which is why they combine
well:

- **`django-axes`** locks out whoever gets the password wrong too many times
  (brute force).
- **`django-otp` + `django-two-factor-auth`** ask for a second factor (TOTP app,
  backup codes). `django-otp` is the engine; `two-factor-auth` ships the ready
  setup and login screens.
- **`django-cors-headers`** allows only your front end's origins (see
  [Friends](afins.md)).

```bash
uv add "django-axes[ipware]" django-otp django-two-factor-auth django-cors-headers
```

```python
# config/settings.py
INSTALLED_APPS = [
    # ...
    "django_otp",
    "django_otp.plugins.otp_static",
    "django_otp.plugins.otp_totp",
    "two_factor",
    "corsheaders",
    "axes",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django_otp.middleware.OTPMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "axes.middleware.AxesMiddleware",
]

AUTHENTICATION_BACKENDS = [
    "axes.backends.AxesStandaloneBackend",
    "django.contrib.auth.backends.ModelBackend",
]

AXES_FAILURE_LIMIT = 5
AXES_COOLOFF_TIME = 1
LOGIN_URL = "two_factor:login"
```

!!! warning "Order matters"
    `OTPMiddleware` comes **after** `AuthenticationMiddleware` (it needs
    `request.user`), and `AxesMiddleware` goes **last**. The axes backend comes
    **first** in `AUTHENTICATION_BACKENDS`, so it blocks the attempt before the
    password is checked.

!!! note "Magic-link login: `django-sesame`"
    When an outside user needs to open **one** page without a password (approve
    a document, view a report), `django-sesame` builds a link with a signed,
    expiring token. It complements 2FA, it does not replace it: use it for
    small-scope pages.

### 3. Background and real time: Celery + Channels on Redis

Celery and Channels solve different problems (work outside the request vs. an
open connection to the browser), but they usually **share the same Redis**:

| Library | Role | Learn more |
| --- | --- | --- |
| `celery` | Runs tasks outside the request | [Celery](celery.md) |
| `django-celery-beat` | Schedules tasks from the admin (cron in the DB) | [Celery](celery.md) |
| `flower` | Web dashboard for queues and workers | [Containers](containers.md) |
| `channels` + `channels-redis` | WebSocket and groups over Redis | [Channels](channels.md) |
| `daphne` | ASGI server for Channels | [Channels](channels.md) |
| `django-redis` | Cache backend on the same Redis | [Cache](../referencia/cache.md) |

```python
# config/settings.py
REDIS_URL = "redis://localhost:6379"

CELERY_BROKER_URL = f"{REDIS_URL}/0"

CACHES = {
    "default": {
        "BACKEND": "django_redis.cache.RedisCache",
        "LOCATION": f"{REDIS_URL}/1",
    }
}

CHANNEL_LAYERS = {
    "default": {
        "BACKEND": "channels_redis.core.RedisChannelLayer",
        "CONFIG": {"hosts": [f"{REDIS_URL}/2"]},
    }
}
```

!!! tip "One Redis database per job"
    Using `/0`, `/1`, `/2` keeps queue, cache and channel layer apart. That way
    a `cache.clear()` does not wipe Celery's pending tasks.

### 4. Data and audit: reversion + dirtyfields + import-export

| Library | Role | Learn more |
| --- | --- | --- |
| `django-reversion` | Record versions, with "recover" in the admin | [Data libraries](data-libs.md) |
| `django-dirtyfields` | Know **which fields** changed before `save()` | below |
| `django-import-export` | Spreadsheet ↔ model through the admin | [Data libraries](data-libs.md) |
| `django-taggit` | Free-form tags | [Data libraries](data-libs.md) |

`django-dirtyfields` is the small piece missing between the others: reversion
stores **the whole version**, but many business rules only want to know whether
**one specific field** changed.

```python
# apps/blog/models.py
from dirtyfields import DirtyFieldsMixin
from django.db import models


class Post(DirtyFieldsMixin, models.Model):
    """A blog post that notices when its status changes."""

    title = models.CharField(max_length=200)
    status = models.CharField(max_length=20, default="draft")

    def save(self, *args: object, **kwargs: object) -> None:
        """Save the post and react only to a real status change.

        Args:
            *args: Positional arguments forwarded to ``Model.save``.
            **kwargs: Keyword arguments forwarded to ``Model.save``.
        """
        status_changed = "status" in self.get_dirty_fields()
        super().save(*args, **kwargs)
        if status_changed and self.status == "published":
            print(f"Post {self.pk} published")
```

### 5. A better admin: autocomplete and ordering

In a project with dozens of models, the admin becomes the internal team's main
tool. Three libraries fix the most common pain points:

- **`django-autocomplete-light`** (`dal`): a Select2 search field for a
  `ForeignKey` with thousands of rows, in admin forms **and** site forms.
- **`django-admin-autocomplete-filter`**: the same autocomplete, but in the
  admin's **sidebar filter** (the default `list_filter` lists everything and
  hangs). Its last release is from 2021 and breaks on Django 6.1; the
  [recipe](../receitas/admin.md) has the fix.
- **`django-admin-sortable2`**: drag and drop to order records.

```python
# config/settings.py
INSTALLED_APPS = [
    "dal",
    "dal_select2",
    "django.contrib.admin",
    # ...
    "adminsortable2",
    "admin_auto_filters",
]
```

!!! warning "`dal` goes before the admin"
    `dal` and `dal_select2` must come **before** `django.contrib.admin`,
    otherwise the admin templates override its widgets.

!!! note "Do you really need `dal`?"
    The admin already has native `autocomplete_fields`, which is enough for most
    cases inside the admin. Install `dal` when you need autocomplete **outside**
    the admin or with dependent filters (field B filtered by field A's value).

### 6. Documents: spreadsheets and PDFs

The classic mistake is one library per task, ending up with six PDF libraries.
A lean set covers almost everything:

| Task | Library | Why |
| --- | --- | --- |
| Read and reshape tabular data | `pandas` | For analysis, not for writing the final file |
| Read **and** edit `.xlsx` | `openpyxl` | Opens existing files |
| Write large, formatted `.xlsx` | `xlsxwriter` | Faster, write-only |
| HTML + CSS → PDF | `weasyprint` | Reuses Django templates ([guide](../referencia/file-generation.md)) |
| PDF drawn in code | `reportlab` | Labels, payment slips, absolute layout |
| Merge, split, read PDF | `pypdf` | Official successor to PyPDF2 |
| Extract text with position | `pdfminer.six` | When `pypdf` is not enough |
| Digitally sign a PDF | `pyhanko` | PAdES signature with a certificate |
| Fill a `.docx` template | `docxtpl` | Jinja inside Word |

!!! tip "Generate in a task, not in the request"
    Large spreadsheets and PDFs go to a [Celery task](celery.md) that saves the
    file to [storage](../referencia/storages.md) and notifies the user. That way
    the request does not hit its timeout.

### 7. Brazil: documents, phone and text

- **`django-localflavor`**: CPF, CNPJ, CEP and state fields and validators
  (`localflavor.br`).
- **`django-phonenumber-field`**: phone numbers validated and normalized to
  E.164 ([Data libraries](data-libs.md)).
- **`python-dateutil`**: `relativedelta` for "three months from now" and parsing
  loose dates.

```python
# apps/customers/models.py
from django.db import models
from localflavor.br.models import BRCPFField, BRPostalCodeField, BRStateField


class Customer(models.Model):
    """A Brazilian customer with validated document and address fields."""

    name = models.CharField(max_length=200)
    cpf = BRCPFField(unique=True)
    postal_code = BRPostalCodeField()
    state = BRStateField()
```

### 8. External integrations

- **`requests`** (or `httpx`, if you need async) and **`tenacity`** to retry with
  backoff — see [External APIs](../referencia/external-apis.md).
- **`zeep`**: SOAP client. Many government bodies and banks still expose only
  WSDL.
- **`boto3`** + **`django-storages`**: files on S3 ([Storages](../referencia/storages.md)).
- **`python-magic`**: finds a file's real type from its **content**, not its
  extension. Essential for validating uploads ([Validators](../referencia/validators.md)).

### 9. Feature flags: `django-waffle`

Turns features on and off without a deploy, per user, group or percentage.
Covered in [Real-world patterns](../referencia/real-world-patterns.md).

### 10. Development and testing

| Library | Role | Learn more |
| --- | --- | --- |
| `pytest` + `pytest-django` | Test runner | [Testing](../advanced/testing.md) |
| `pytest-xdist` | Runs the suite in parallel (`-n auto`) | [Advanced testing](../advanced/testing-advanced.md) |
| `pytest-mock` | The `mocker` fixture | [Advanced testing](../advanced/testing-advanced.md) |
| `model_bakery` + `faker` | Object factory and fake data | [Advanced testing](../advanced/testing-advanced.md) |
| `time-machine` (or `freezegun`) | Freezes the clock | [Advanced testing](../advanced/testing-advanced.md) |
| `responses` | Mocks `requests` HTTP calls | [Advanced testing](../advanced/testing-advanced.md) |
| `django-debug-toolbar` | SQL per page | [Friends](afins.md) |
| `django-silk` | Request profiling | [Observability](../referencia/observability.md) |
| `pyinstrument` | Function profiler with readable output | [Performance](../referencia/performance.md) |
| `django-extensions` | `shell_plus`, `show_urls` | [Friends](afins.md) |
| `pipdeptree` | Shows **who pulled in** each dependency | below |

```bash
uv add --group dev pytest pytest-django pytest-xdist pytest-mock \
    model-bakery faker freezegun responses django-debug-toolbar pipdeptree
uv run pipdeptree --reverse --packages chardet
```

`pipdeptree --reverse` answers "why is this library installed?" — useful when
deciding whether something can be removed.

### 11. AI

- **`openai`** and **`anthropic`**: the official model SDKs.
- **`mcp`**: the Model Context Protocol SDK, to expose the system's data and
  actions as tools an agent can call.

Model calls are slow I/O: run them in a [task](celery.md) or an
[async](../advanced/sync-vs-async.md) view, never blocking a sync worker.

## Use the built-in first

Each Django release absorbs what used to need a library. Before installing,
check whether your Django already does it:

| Before (library) | Today (built-in) | Since |
| --- | --- | --- |
| `django-redis` | `django.core.cache.backends.redis.RedisCache` | Django 4.0 |
| `DEFAULT_FILE_STORAGE` + `STATICFILES_STORAGE` | `STORAGES` (one dict, many backends) | Django 4.2 |
| `django-csp` | `ContentSecurityPolicyMiddleware` + `SECURE_CSP` | Django 6.0 |
| `pytz` | the stdlib `zoneinfo` | Django 4.0 |
| `dal` (inside the admin) | `autocomplete_fields` | Django 2.0 |
| `django-celery-beat` (fixed schedule) | `CELERY_BEAT_SCHEDULE` in settings | Celery |

```python
# config/settings.py
from celery.schedules import crontab
from django.utils.csp import CSP

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": "redis://localhost:6379/1",
    }
}

STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"
    },
}

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "django.middleware.csp.ContentSecurityPolicyMiddleware",
]

SECURE_CSP = {
    "default-src": [CSP.SELF],
    "script-src": [CSP.SELF, CSP.NONCE],
    "img-src": [CSP.SELF, "data:"],
}

PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher",
]

CELERY_BEAT_SCHEDULE = {
    "archive-old-projects": {
        "task": "apps.projects.tasks.archive_old_projects",
        "schedule": crontab(hour=3, minute=0),
    }
}
```

What each block does:

- **`RedisCache`** only needs the `redis` package. `django-redis` still does
  more (compression, `delete_pattern`), but you only need it when you use those
  extras.
- **`STORAGES`** sets the upload storage and the static storage in one place.
  [WhiteNoise](../referencia/static-media.md) serves static files without nginx.
- **`SECURE_CSP`** sends the `Content-Security-Policy` header, which blocks
  injected scripts. With `CSP.NONCE`, each of your `<script>` tags carries
  `nonce="{{ csp_nonce }}"` (enable the
  `django.template.context_processors.csp` context processor). Start with
  `SECURE_CSP_REPORT_ONLY` to see what would break before blocking.
- **`Argon2PasswordHasher`** first: new passwords use Argon2 (install it with
  `uv add "django[argon2]"`). The hashers after it still verify old passwords,
  and Django rewrites them as Argon2 on the next login.
- **`CELERY_BEAT_SCHEDULE`**: a fixed schedule, versioned in git and reviewed in
  a PR.

!!! tip "Beat in code or in the database?"
    `CELERY_BEAT_SCHEDULE` is enough when the schedule changes together with the
    code. Use `django-celery-beat` when someone needs to change a time or pause a
    task from the admin **without a deploy**.

!!! note "Built-in tasks in Django 6.0"
    Django 6.0 added the `django.tasks` framework (the `@task` decorator and
    `enqueue()`). The bundled backends are only for dev and tests; running it in
    production still needs an external backend. For a serious queue,
    [Celery](celery.md) is still the choice.

## What was left out (and why)

The same project also installs libraries that are **not** worth repeating. Each
row is a maintenance lesson:

| Library | Problem | Use instead |
| --- | --- | --- |
| `PyPDF2` | Deprecated, became `pypdf` | `pypdf` |
| `pdfkit` | Depends on `wkhtmltopdf`, an archived project | `weasyprint` |
| `xhtml2pdf`, `fpdf` (1.x) | Redundant with WeasyPrint/ReportLab; `fpdf` 1.x stalled | `weasyprint` or `reportlab` |
| `xlrd` 1.x | New versions only read old `.xls` | `openpyxl` |
| `pyexcelerate` | A third Excel-writing library | `xlsxwriter` |
| `bs4` (package `0.0.1`) | Empty package that only pulls in another | `beautifulsoup4` directly |
| `bleach` | Deprecated by Mozilla in 2023 | `nh3` |
| `pytz` | Django 4+ uses the stdlib `zoneinfo` | `zoneinfo` |
| `django-mptt` | No active maintenance | `django-treebeard` ([Data libraries](data-libs.md)) |
| `unicodecsv` | Built for Python 2 | the stdlib `csv` module |
| `undetected-chromedriver`, `2captcha` | Bypassing site protection: fragile and legally risky | official API or an agreement with the site |
| `plotly`, `seaborn`, `networkx`… | Installed and barely used | remove |
| `react-bootstrap` **and** `reactstrap` | Two UI libraries for the same job | pick one |

!!! danger "The hidden cost of an old pin"
    Stalled libraries force **other** libraries to stay on old versions. In the
    source project, the old `scrapy` held back `twisted` and `w3lib`, and
    `requests` 2.31 held back `chardet`. Each of those pins is a security update
    postponed.

!!! warning "Check the license"
    `unidecode` is **GPL**. If your product is closed-source and distributed,
    prefer `anyascii` or `text-unidecode`, or clear it with legal first.

## Recap

- Libraries **travel in groups**: DRF pulls in simplejwt, filter and
  spectacular; Celery and Channels share Redis with the cache.
- Login security is **layered**: axes (brute force) + OTP/2FA + CORS, with care
  for middleware order.
- `django-dirtyfields` completes `reversion` when a rule depends on **one**
  field; `dal` and `admin-sortable2` keep the admin usable at scale.
- Documents: a lean set (`openpyxl`, `xlsxwriter`, `weasyprint`, `reportlab`,
  `pypdf`, `pyhanko`) covers almost everything.
- **Use the built-in first**: Redis cache, `STORAGES`, CSP, Argon2 and beat in
  settings need no library.
- What was left out teaches as much as what went in: a stalled library becomes
  an old pin, and an old pin becomes security debt.

For a step-by-step on each library, with a complete example and a link to
the official docs, see the **[Recipes](../receitas/index.md)**.

Back to the [ecosystem map](index.md).
