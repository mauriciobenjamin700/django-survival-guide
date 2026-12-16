# Names that are contracts

!!! quote "Think like a child 🧒"
    You renamed your dog from "Rex" to "Thor". At home, everyone learns it in a
    day. But the tag on the collar still says "Rex", the vet has the file under
    "Rex", and the neighbour who looks after him on holidays will shout "Rex!"
    in the park. Renaming isn't just changing the word in your head: it's
    telling **everyone who already calls the dog by the old name** — or
    teaching the dog to answer to both for a while.

Renaming code feels safe: the editor changes everything, the tests pass,
`import-linter` stays green. The problem is that some names **aren't read only
by your code**. They're read by the Celery queue, by Redis, by the server's
`.env`, by the payment partner's dashboard, by someone's cron, by the frontend
that shipped yesterday. Those names are **contracts**, and a contract doesn't
change with find-and-replace.

This page was born from a large translation — a Django + DRF + Celery + Redis
+ Postgres project, with a React client generated from OpenAPI, renamed
entirely from Portuguese to English. It shows **what not to rename blindly**
and **how to rename safely** when you must.

!!! info "What about migrations?"
    Renaming a model, field, `choices` value or permission touches the database
    and has its own recipe: see [Safe renames](safe-renames.md). This page is
    about everything that is **not** a migration.

## Use case

Your shop is live. The payments app has a gateway configured through `.env`,
a Celery task that polls pending payments every minute, an
`importar_produtos` command that cron runs every night, and a callback
endpoint registered on the payment aggregator's dashboard. You decide that
all code is going to be in English.

The PR looks beautiful. You deploy and, over the next few minutes:

- the worker logs `Received unregistered task of type 'apps.payments.tasks.consultar_pendentes'`
  and drops the messages that were already queued;
- the production `.env` still says `PAYMENTS_GATEWAY=apps.payments.gateways.cartao.GatewayCartao`
  and the process won't boot;
- Redis gives back an `AttributeError` instead of "not found", because the
  object stored there was a pickle of a class that no longer exists;
- the 3 a.m. cron fails with `Unknown command: 'importar_produtos'` and nobody
  notices;
- the aggregator calls `/pagamentos/retorno/`, which is now a 404, and payments
  stay pending forever.

None of this shows up in tests, because they all run with the new code on
both sides. The rule to avoid it fits in one sentence:

> **If a name is read by something that doesn't ship in the same deploy as
> you, it's a contract.** Either it stays, or it gets a transition period in
> which both names work.

```mermaid
flowchart TD
    A["I want to rename X"] --> B{"Who reads X?"}
    B -->|"Only code shipped<br/>in the same deploy"| C["Rename freely"]
    B -->|"Queue, cache, database,<br/>.env, cron, partner, human"| D{"Can the reader<br/>change too?"}
    D -->|"Yes (e.g. frontend<br/>in the same PR)"| E["Change both in the same PR"]
    D -->|"No"| F["Keep the name<br/>or accept both for a while"]
    F --> G["Write it in the deploy notes"]
    E --> G
```

## Possibilities

### 1. The inventory: what is a contract

Before renaming anything, make the list. Everything here is read by someone
who is **not** your freshly deployed code:

| Name | Who reads it | What happens if you rename it |
| --- | --- | --- |
| Webhook/callback URL | The partner (registered on their dashboard) | Silent 404; lost events |
| HTTP header name (`X-Signature`) | The signing partner, nginx | Signature never matches |
| Key/HMAC derivation string | Every signature already issued | Every derived secret changes |
| Idempotency key sent to the partner | The partner (deduplicates by it) | A retry becomes a **new charge** |
| Reference prefix (`PAG-123`) | The partner, reconciliation, statements | Reconciliation finds nothing |
| Environment variable / setting name | `.env`, Terraform, CI, PaaS dashboard | Value ignored or process won't boot |
| Dotted path in `.env` | `import_string` in production | `ImportError` at boot |
| Celery task name | Messages already in the queue | Unregistered task; message lost |
| Class stored as a pickle in the cache | Entries already in Redis | Exception on read, not a "miss" |
| Management command name | Cron, scripts, README, the team's fingers | Nightly job fails silently |
| Session key (`request.session["carrinho"]`) | Sessions already open | Every cart empties |
| Cookie name | Users' browsers | Preferences/logins vanish |
| Authentication backend path | Every open session (`_auth_user_backend`) | Everyone signed out on deploy |
| Token generator `key_salt` | Password/confirmation links already sent | Every link already sent stops working |
| Page path quoted in an e-mail | Users' inboxes | Password reset link returns 404 |
| Attempt counter key | Running counters in the cache | Every lockout resets; a fresh window for an attack |
| `upload_to` folder already stored | nginx rules, bucket rules, backups | New files land elsewhere |
| Django group name | The admin (it's data, not code) | Permissions stop matching |
| Stored value an external system reads | BI, reports, partner | Report breaks; see [migrations](safe-renames.md) |
| Public page path (`/catalogo`) | Google, bookmarks, links in emails | 404 for anyone who had the link |

Some of these have a one-line fix. A callback URL, for instance, can answer on
both paths while you update the registration at the partner:

```python
# apps/payments/urls.py
from django.urls import path

from apps.payments.views import PaymentCallbackView

app_name = "payments"

urlpatterns = [
    path("callback/", PaymentCallbackView.as_view(), name="callback"),
    # Path registered on the aggregator's panel before the rename. It stays until
    # the panel points to the new one; the aggregator keeps calling it meanwhile.
    path("retorno/", PaymentCallbackView.as_view(), name="callback-legacy"),
]
```

Others **never** change, because no transition is possible. The string that
derives a secret is the classic case:

```python
# apps/payments/conf.py
import hashlib

from django.conf import settings


def get_callback_secret() -> str:
    """Return the secret that signs payment callbacks.

    Without an explicit setting it is derived from ``SECRET_KEY``. The derivation
    prefix is part of the secret: changing its text changes every signature, so
    it is not translated together with the rest of the code.
    """
    configured: str = getattr(settings, "PAYMENTS_CALLBACK_SECRET", "")
    if configured:
        return configured
    seed: str = f"callback-de-pagamento:{settings.SECRET_KEY}"
    return hashlib.sha256(seed.encode()).hexdigest()
```

!!! danger "An idempotency key is money"
    If you send `idempotency_key=f"reembolso-{refund.pk}"` to the partner and
    translate it to `f"refund-{refund.pk}"`, the next retry of a refund that
    already went through reaches the partner as **a new refund**. Keep the old
    format, or change it only for objects created after the deploy.

!!! tip "Renamed a setting? Read both names for a while"
    If the environment variable name has to change, read the new one and fall
    back to the old one:
    `env("PAYMENTS_TIMEOUT", default=env("PAGAMENTOS_TIMEOUT", default=15))`.
    Update each environment's `.env` calmly, and only then delete the fallback.
    More on per-environment settings in
    [Per-environment configuration](../referencia/config-ambientes.md).

### 2. Dotted paths in settings and `.env`

A common pattern is choosing the implementation through configuration:

```bash
# production .env, written before the translation
PAYMENTS_GATEWAY=apps.payments.gateways.cartao.GatewayCartao
```

After the rename, the `cartao.py` module became `card.py` and the class
became `CardGateway`. Each server's `.env` is a contract you **don't** update
at the exact moment of the deploy. The way out is a map of legacy paths,
resolved before `import_string`:

```python
# apps/payments/conf.py
from django.conf import settings
from django.utils.module_loading import import_string

from apps.payments.gateways.base import Gateway

DEFAULT_GATEWAY: str = "apps.payments.gateways.fake.FakeGateway"

# Dotted paths written in .env files before the modules got English names. They
# keep working so a deploy does not break a server that still names them.
LEGACY_GATEWAY_PATHS: dict[str, str] = {
    "apps.payments.gateways.falso.GatewayFalso": DEFAULT_GATEWAY,
    "apps.payments.gateways.cartao.GatewayCartao": (
        "apps.payments.gateways.card.CardGateway"
    ),
}


def get_gateway_path() -> str:
    """Return the configured gateway path, translating a legacy one."""
    path: str = getattr(settings, "PAYMENTS_GATEWAY", DEFAULT_GATEWAY)
    return LEGACY_GATEWAY_PATHS.get(path, path)


def get_gateway() -> Gateway:
    """Instantiate the configured gateway."""
    gateway_class: type[Gateway] = import_string(get_gateway_path())
    return gateway_class()
```

There's a second, more dangerous trap: the **safety checks** that look at
that name. If the production settings refuse fake gateways by checking the
suffix, the check has to know **both** names — otherwise an old `.env` with
`GatewayFalso` slips past the guard and the site "charges" through the fake
gateway in production.

```python
# config/settings/prod.py
import os

from django.core.exceptions import ImproperlyConfigured

# Both the current and the pre-rename class names: a .env that still names the
# old fake is still a fake, and production must refuse it.
FAKE_GATEWAY_SUFFIXES: tuple[str, ...] = (".FakeGateway", ".GatewayFalso")

PAYMENTS_GATEWAY: str = os.environ.get("PAYMENTS_GATEWAY", "")
if not PAYMENTS_GATEWAY or PAYMENTS_GATEWAY.endswith(FAKE_GATEWAY_SUFFIXES):
    raise ImproperlyConfigured("PAYMENTS_GATEWAY missing or fake in production.")
```

A test makes sure the map and the guard don't drift apart on the next rename:

```python
# apps/payments/tests/test_conf.py
from apps.payments.conf import DEFAULT_GATEWAY, LEGACY_GATEWAY_PATHS
from config.settings.prod import FAKE_GATEWAY_SUFFIXES


def test_every_legacy_fake_is_refused_in_production() -> None:
    """A legacy path that resolves to the fake must also match the guard."""
    for legacy, current in LEGACY_GATEWAY_PATHS.items():
        if current == DEFAULT_GATEWAY:
            assert legacy.endswith(FAKE_GATEWAY_SUFFIXES)
```

!!! note "Importing `config.settings.prod` in a test"
    If your `prod.py` requires environment variables at import time, move the
    tuple to a side-effect-free module (for example
    `config/settings/guards.py`) and import it from there in both places.

### 3. Pickles in the cache

Django's cache backend stores values with `pickle`. A pickle doesn't store
"loose" data: it stores **the class path**
(`apps.payments.gateways.registro.Cobranca`). When you rename the class or the
module, reading the old entry doesn't return `None` — it **raises**
`AttributeError` or `ModuleNotFoundError` inside `cache.get()`. Code that
expected a "miss" now takes the request down.

Two ways out, which combine well:

**Change the key prefix together with the rename.** Old entries become
invisible garbage that expires (or sits there, harmless):

```python
# apps/payments/gateways/shared.py
# Not the prefix used before the rename ("pagamentos:registro"): entries under it
# are pickles of classes that no longer exist, and reading them would raise
# instead of answering "no such charge".
CACHE_PREFIX: str = "payments:charges:v2"
```

**For shared state, store JSON, not objects.** A plain dictionary carries no
class name, so it survives any code rename:

```python
# apps/payments/gateways/shared.py
import dataclasses
import json

from django.core.cache import cache

CACHE_PREFIX: str = "payments:charges:v2"


@dataclasses.dataclass(frozen=True)
class Charge:
    """A charge as the shared fake gateway remembers it."""

    reference: str
    amount_cents: int
    status: str


def save_charge(charge: Charge) -> None:
    """Store the charge as JSON, so the stored value carries no class path."""
    key: str = f"{CACHE_PREFIX}:{charge.reference}"
    cache.set(key, json.dumps(dataclasses.asdict(charge)), timeout=None)


def load_charge(reference: str) -> Charge | None:
    """Load a charge, or ``None`` when there is none."""
    raw: str | None = cache.get(f"{CACHE_PREFIX}:{reference}")
    return Charge(**json.loads(raw)) if raw else None
```

!!! warning "`CACHES['default']['VERSION']` is the nuclear option"
    Bumping the cache `VERSION` invalidates **every** key in the project at
    once — cached sessions, rate limits, everything. It works, but change only
    the prefix of what was renamed. And write in the deploy notes that the
    prefix changed: someone will look at Redis and wonder about the old keys.
    More on the cache API in [Cache](../referencia/cache.md).

### 4. Celery task names

A Celery task is called **by name**, not by function. The default name is the
module path + the function name: `apps.payments.tasks.consultar_pendentes`.
When you call `.delay()`, that string is what goes to Redis/RabbitMQ.

Rename the function to `poll_pending_payments` and deploy: messages already in
the queue — and the ones scheduled with `countdown`/`eta` for hours from now —
reach a worker that no longer knows that name. The worker logs
`unregistered task` and **drops** the message.

You have three options, by kind of task:

**a) Pin the old name on the new task.** The code changes, the queue string
doesn't:

```python
# apps/payments/tasks.py
from celery import shared_task

from apps.payments import services


@shared_task(name="apps.payments.tasks.emitir_reembolso")
def issue_refund(refund_id: int) -> None:
    """Send a refund to the aggregator.

    The task name is the pre-rename one on purpose: refunds are queued with a
    retry countdown, so messages under the old name may still be waiting.
    """
    services.issue_refund(refund_id=refund_id)
```

Use this for event-triggered tasks (a refund, an email): losing one of those
messages means losing the work.

**b) Accept the loss, for short periodic tasks.** A task Beat fires every
minute loses at most one run — the next tick sends it again under the new
name. Here it's enough to update `CELERY_BEAT_SCHEDULE` entirely, key and
path:

```python
# config/settings/base.py
CELERY_BEAT_SCHEDULE = {
    "poll-pending-payments": {
        "task": "apps.payments.tasks.poll_pending_payments",
        "schedule": 60.0,
    },
}
```

**c) For long periodic tasks (daily), think twice.** If the only message of
the day was queued at deploy time, it's lost and only runs tomorrow. Either
pin the name (option *a*) or run the task by hand after the deploy.

!!! warning "`django-celery-beat` stores the schedule in the database"
    With the `DatabaseScheduler`, the `CELERY_BEAT_SCHEDULE` entries become
    `PeriodicTask` rows. Renaming the key can leave the old row behind,
    pointing at a task that no longer exists. Check the admin after the
    deploy and delete the stale entry.

Also remember `task_routes`, `CELERY_TASK_ANNOTATIONS` and any
`send_task("...")` with the name as a string: they all cite the name, not the
function. Celery basics are in [Celery](../libs/celery.md).

### 5. Management commands

A command's name is the interface for people who don't read your code: cron,
the deploy script, the README of an old checkout, the team's muscle memory.
Keep the old name as a **compatibility command** that translates the
arguments and delegates to the new one:

```python
# apps/shop/management/commands/importar_produtos.py
"""Pre-rename name of ``import_products``, kept for a transition period.

Cron jobs and scripts on the servers still call it with the Portuguese
arguments. They are translated here and handed to ``import_products``.
Delete this file once nothing calls it.
"""

from typing import Any

from django.core.management.base import CommandParser

from apps.shop.management.commands.import_products import (
    Command as ImportProductsCommand,
)


class Command(ImportProductsCommand):
    """``manage.py importar_produtos <arquivo> [--loja SLUG]``."""

    help = "Old name of `import_products`. Use `import_products`."

    def add_arguments(self, parser: CommandParser) -> None:
        """Accept the old argument names."""
        parser.add_argument("arquivo")
        parser.add_argument("--loja", default=None)

    def handle(self, *args: Any, **options: Any) -> None:
        """Translate the old arguments and run ``import_products``."""
        self.stderr.write(
            self.style.WARNING("`importar_produtos` is going away; use `import_products`.")
        )
        options["path"] = options.pop("arquivo")
        options["store"] = options.pop("loja")
        super().handle(*args, **options)
```

The warning on `stderr` is what makes the alias die: whoever still calls the
old name sees the message in the cron log and updates it. When the log is
clean, delete the file. How to build commands in general:
[Management commands](../referencia/management-commands.md).

### 6. Authentication: sessions, links and counters

The accounts app is where most names live **outside** the code, because
everything in it outlives the deploy: the user who signed in yesterday, the
password reset link that went out by e-mail an hour ago, the attempt counter
of someone guessing a password right now. Four traps, all silent in the tests:

**a) The authentication backend's path is stored in every session.** On
`login()`, Django stores in the session the dotted path of the backend that
authenticated the user (`_auth_user_backend`). On every request, `get_user()`
accepts the session only if that path is **still** in
`AUTHENTICATION_BACKENDS`. Renamed `EmailOuTelemovelBackend` to
`EmailOrPhoneBackend`? Everyone is signed out on deploy — no error, no log. If
the name must change, keep the old one as an empty subclass and list both
until the old sessions expire (`SESSION_COOKIE_AGE`, two weeks by default):

```python
# core/auth_backends.py
from django.contrib.auth.backends import ModelBackend


class EmailOrPhoneBackend(ModelBackend):
    """Sign in by e-mail or by mobile number."""


class EmailOuTelemovelBackend(EmailOrPhoneBackend):
    """Pre-rename name, still written in open sessions as the backend path.

    Delete it, and its entry in AUTHENTICATION_BACKENDS, once SESSION_COOKIE_AGE
    has passed since the deploy.
    """
```

```python
# config/settings/base.py
AUTHENTICATION_BACKENDS = [
    "core.auth_backends.EmailOrPhoneBackend",
    # Open sessions name this path; without it they are silently signed out.
    "core.auth_backends.EmailOuTelemovelBackend",
]
```

**b) A token generator's `key_salt` is part of the token.** Password reset and
e-mail confirmation links are signed with a `key_salt`. Django's is a fixed
string, inherited by any subclass — so it survives renaming your class. But if
someone wrote `key_salt = f"{__module__}.{__qualname__}"`, renaming the class
or the module invalidates **every link already sent**. Pin the old string:

```python
# apps/accounts/tokens.py
from django.contrib.auth.tokens import PasswordResetTokenGenerator


class EmailVerificationTokenGenerator(PasswordResetTokenGenerator):
    """Token for the e-mail confirmation link; it works only once."""

    # The pre-rename value, written out: the salt signs every link already in
    # someone's inbox, so it does not follow the class name.
    key_salt = "apps.contas.tokens.GeradorTokenVerificacao"
```

**c) The path inside the link is a contract too.** The token survives, but the
link points to `/minha-conta/redefinir-senha/<uidb64>/<token>/`. If the path
changed, whoever opens the e-mail gets a 404. Keep the path, or serve both for
at least `PASSWORD_RESET_TIMEOUT` (three days by default) — the same trick as
the callback URL in the [inventory](#1-the-inventory-what-is-a-contract).

**d) Attempt counters in the cache are a safety lock.** A "5 sign-in attempts
in 15 minutes" limit usually lives in the cache, under a key such as
`contas:tentativas:entrada:<hash>`. Translating the prefix or the action name
**resets every counter on deploy**: whoever was locked out gets a fresh
window. It is not the end of the world — the worst case is one extra window —
but it is a safety lock loosened without anyone deciding so. Leave the prefix
and the action names as they are, with a comment saying why:

```python
# apps/accounts/services.py
import hashlib


def get_attempts_cache_key(action: str, target: str) -> str:
    """Return the cache key of the attempt counter.

    The prefix and the action names ("entrada", "registo") stay as they were
    before the rename: they are keys already in the cache, and renaming them
    would reset every running counter on deploy.
    """
    digest: str = hashlib.sha256(target.encode()).hexdigest()[:32]
    return f"contas:tentativas:{action}:{digest}"
```

The same reasoning applies to a session key that marks a flow in progress (for
example, "this session has just created this account"): the value is written
in open sessions. What **can** change freely in the accounts app: template,
view, form and e-mail file names — nobody outside the deploy reads them. More
on the flow in [Email and password reset](../referencia/email-senhas.md).

### 7. API paths and JSON fields

The API is the one contract where **the reader can move with you**: the
frontend is yours. So the rule is the opposite of the previous ones — don't
keep two names, change both sides **in the same PR**:

- the path (`/api/pagamentos/` → `/api/payments/`) and the serializer fields
  (`valor` → `amount_cents`);
- the OpenAPI schema and the **TypeScript client regenerated** from it
  (see [Typed TypeScript client](drf-advanced.md));
- the screens that consume the client.

If the backend PR lands alone, the deployed frontend breaks; if the client
isn't regenerated, `tsc` flags nothing and the error only shows up at
runtime. With the client generated in the same PR, the compiler points at
every screen that used the old name.

Two layers need extra care, because they have different owners:

| What | Who owns it | When it changes |
| --- | --- | --- |
| The error body **shape** (`{"code": ..., "detail": ...}`) | The shared core (`core`) | Only in the `core`'s own PR, with the frontend error handler alongside |
| The `code` **values** (`"estoque_insuficiente"` → `"insufficient_stock"`) | The app that raises the error | In that app's PR, with the frontend's `if (err.code === ...)` alongside |

If every app PR touched the error shape, during the migration you'd have apps
answering in two shapes and a frontend error handler that understands half of
them. The standard error format is in [API recipes](../receitas/api.md).

!!! tip "Outside `/api/`, URLs are public"
    Page paths (`/catalogo`, `/lojas/<slug>`) are in Google, in bookmarks and
    in emails already sent. Either they stay as they are, or they get a
    permanent 301 redirect from the old path to the new one. Interface text
    isn't an identifier either: it follows the product's language, not the
    code's.

### 8. What stays, what changes, and the checklist

Putting it all together, for a large language rename:

| Changes (with the reader in the same PR) | Stays (or gets a transition) |
| --- | --- |
| Modules, classes, functions, variables | Webhook URLs registered with the partner |
| Models and fields ([with a migration](safe-renames.md)) | Secret/HMAC derivation strings |
| JSON fields and `/api/` paths + generated client | Idempotency keys and reference prefixes already sent |
| Error codes, together with the app that raises them | Setting / environment variable names (or read both) |
| Internal route names (`name=`), views, serializers | Dotted paths in `.env` (legacy map) |
| Docstrings and comments | Names of event-queued tasks (pinned `name=`) |
| `CELERY_BEAT_SCHEDULE` key and `task` (short tasks) | Commands used by cron/scripts (alias) |
| Cache prefix of renamed objects | Session keys, cookie names |
| Templates, views and forms of the accounts app | Auth backend path (or both listed), token `key_salt` |
| Frontend types and components | `upload_to` folders already stored, group names |
| | Paths quoted in e-mails, attempt counter keys |
| | Public page paths (or a 301 redirect) |
| | Interface text (follows the product's language) |

And before merging:

- [ ] `grep -rn` every old name **outside** the Python code: `.env.example`,
      `docker-compose*.yml`, `Dockerfile`, CI workflows, Terraform/infra,
      `nginx.conf`, crontabs, `README` and the documentation itself.
- [ ] Every renamed task is in one of these: pinned `name=`, or listed as
      "accepted loss" in the deploy notes.
- [ ] Every cache prefix of a renamed object changed.
- [ ] Every renamed command has an alias with a deprecation warning.
- [ ] Settings read from `.env` keep the same name or read both.
- [ ] `AUTHENTICATION_BACKENDS` still lists the backend's old path, if it
      changed; token generators' `key_salt` did not change.
- [ ] Paths sent in e-mails (password, confirmation) and attempt counter
      keys stay the same.
- [ ] No safety check (`endswith`, `in`, `==`) compares only against the new
      name.
- [ ] API paths, serializers, generated client and screens in the same PR.
- [ ] Nothing the partner stores (URL, header, prefix, key) changed.
- [ ] The **deploy notes** list every renamed task, cache prefix, command and
      setting, and when each alias/fallback can be deleted.

!!! example "Deploy notes — a template"
    ```text
    Tasks: consultar_pendentes -> poll_pending_payments (periodic, 1 min; accepted loss)
           emitir_reembolso: pinned name=, no change in the queue
    Cache: "pagamentos:registro" -> "payments:charges:v2" (old entries are orphaned)
    Commands: importar_produtos stays as an alias; remove once cron is updated
    .env: PAYMENTS_GATEWAY accepts the old paths (LEGACY_GATEWAY_PATHS)
    Beat (DatabaseScheduler): delete the "consultar-pendentes" PeriodicTask in the admin
    ```

!!! quote "📖 In the official docs"
    - [Celery — Task names](https://docs.celeryq.dev/en/stable/userguide/tasks.html#names)
    - [Django — Cache key versioning](https://docs.djangoproject.com/en/6.0/topics/cache/#cache-versioning)
    - [Python — What can be pickled](https://docs.python.org/3/library/pickle.html#what-can-be-pickled-and-unpickled)

## Recap

- **A contract is any name read by something that doesn't ship in the same
  deploy**: queue, cache, database, `.env`, cron, partner, browser, human.
- **Webhook URLs, secret derivation strings, idempotency keys and reference
  prefixes** don't change — or get a period in which both names work.
- **Dotted paths in `.env`** go through a legacy map; **safety checks**
  compare against the new name **and** the old one, with a test tying the two
  together.
- **Pickles in the cache** store the class path: renamed the class, change
  the key prefix; for shared state, prefer JSON.
- **Celery tasks** are routed by name: pin `name=` on event-triggered tasks;
  for short periodic ones, accept the loss and update `CELERY_BEAT_SCHEDULE`.
- Renamed **commands** leave an alias that translates arguments and warns.
- **Authentication**: the backend path is in every session, the `key_salt` in
  every link sent, the path in the e-mail itself and the attempt counter in
  the cache — renaming any of them signs people out, breaks links or loosens
  a lock.
- **API**: path, fields, generated client and screens in the same PR; the
  error shape changes only in the core's PR, the codes change with the app
  that raises them.
- **Deploy notes** list every rename that touches something outside the code.

Going to rename a model, field or `choices`? Head over to
[Safe renames](safe-renames.md).
