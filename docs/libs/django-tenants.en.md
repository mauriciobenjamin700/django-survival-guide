# Multi-tenancy with django-tenants

In [Real-world patterns](../referencia/real-world-patterns.md) you saw the two
families of multi-tenancy and the code for the simpler one: a shared database
with a tenant FK on every row. This page implements the other one, **one
PostgreSQL schema per customer**, with the reference library: **django-tenants**.

!!! quote "Think like a child 🧒"
    A shared database is **one big cabinet** with labels: each drawer has its
    owner's name, and you trust nobody opens the wrong drawer. Schema per tenant
    gives each customer **their own cabinet**, with the same drawers inside. The
    doorman (the middleware) checks the badge at the door and walks you to the
    right cabinet. Opening someone else's drawer stops being a possible slip.

## Use case

You sell a system as a service to companies. Each company reaches it through its
own subdomain (`acme.yoursystem.com`, `globex.yoursystem.com`) and:

- one company's data must **never** show up for another, not even through a bug;
- a company asks for a **backup or restore of only its own data**;
- some tables are **global** (plans, reference tables, the customer list itself)
  and others belong to **each customer** (projects, reports).

A shared database solves the first point **only if the code never makes a
mistake**. Schema per tenant makes the database guarantee the isolation.

## Possibilities

### How it works inside

In PostgreSQL, a **schema** is a namespace of tables inside the same database.
django-tenants creates one schema per customer and, on each request, switches
the connection's `search_path` to the right schema. Your code still writes
`Project.objects.all()`, with no tenant filter.

```mermaid
flowchart LR
    R["Request<br/>acme.localhost"] --> M["TenantMainMiddleware<br/>finds the Domain"]
    M --> S["SET search_path = acme, public"]
    S --> V["View<br/>Project.objects.all()"]
    V --> T[("schema acme<br/>project table")]
    P[("schema public<br/>customers, domains, plans")]
```

The `public` schema holds what is shared: the customer table, the domain table
and the apps listed in `SHARED_APPS`.

### 1. Install and configure

```bash
uv add django-tenants "psycopg[binary]"
```

!!! warning "PostgreSQL only, and check the Django version"
    Schemas are a PostgreSQL feature: django-tenants does not work with SQLite
    or MySQL, tests included. Before installing, check django-tenants'
    changelog to see whether it supports your Django version.

The settings split the apps into two groups and swap the database backend:

```python
# config/settings.py
SHARED_APPS = [
    "django_tenants",
    "apps.customers",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
]

TENANT_APPS = [
    "apps.projects",
]

INSTALLED_APPS = SHARED_APPS + [app for app in TENANT_APPS if app not in SHARED_APPS]

TENANT_MODEL = "customers.Customer"
TENANT_DOMAIN_MODEL = "customers.Domain"

DATABASES = {
    "default": {
        "ENGINE": "django_tenants.postgresql_backend",
        "NAME": "saas",
        "USER": "postgres",
        "PASSWORD": "postgres",
        "HOST": "localhost",
        "PORT": "5432",
    }
}

DATABASE_ROUTERS = ["django_tenants.routers.TenantSyncRouter"]

MIDDLEWARE = [
    "django_tenants.middleware.main.TenantMainMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ALLOWED_HOSTS = [".localhost"]
```

Piece by piece:

- **`SHARED_APPS`** have their tables only in the `public` schema.
  `django_tenants` comes first, and the customers app lives here.
- **`TENANT_APPS`** get a copy of their tables in **every** customer schema.
- **`ENGINE`** switches to django-tenants' backend, which knows how to change
  the `search_path`.
- **`TenantSyncRouter`** decides which schemas each app migrates into.
- **`TenantMainMiddleware`** comes **first**: everything that runs after it
  already sees the customer's schema.

!!! tip "Where does login live?"
    With `django.contrib.auth` in `SHARED_APPS`, a user is global and can sign
    in to several customers. If each customer has its own users, `auth` moves to
    `TENANT_APPS` too. It is a product decision; make it before the first
    migration, because changing it later means moving data between schemas.

### 2. The customer and domain models

```python
# apps/customers/models.py
from django.db import models
from django_tenants.models import DomainMixin, TenantMixin


class Customer(TenantMixin):
    """A paying company; each one owns a PostgreSQL schema."""

    name = models.CharField(max_length=200)
    created_at = models.DateTimeField(auto_now_add=True)

    auto_create_schema = True


class Domain(DomainMixin):
    """A host name that routes requests to one customer."""
```

`TenantMixin` adds the `schema_name` field. With `auto_create_schema = True`,
saving a `Customer` creates the schema and runs the `TENANT_APPS` migrations in
it. `DomainMixin` adds `domain`, `tenant` and `is_primary`.

Models in `TENANT_APPS` are plain models, **with no tenant FK**:

```python
# apps/projects/models.py
from django.db import models


class Project(models.Model):
    """A project that lives inside one customer's schema."""

    name = models.CharField(max_length=200)
    created_at = models.DateTimeField(auto_now_add=True)
```

### 3. Migrate and create the first customers

The usual `migrate` gives way to `migrate_schemas`:

```bash
uv run python manage.py makemigrations customers projects
uv run python manage.py migrate_schemas --shared
```

`--shared` migrates only the `public` schema. Now create the public tenant (owner
of the root domain) and one customer:

```python
# apps/customers/management/commands/bootstrap_tenants.py
from django.core.management.base import BaseCommand

from apps.customers.models import Customer, Domain


class Command(BaseCommand):
    """Create the public tenant and one demo customer."""

    help = "Create the public tenant and the 'acme' demo customer."

    def handle(self, *args: object, **options: object) -> None:
        """Create both tenants and their domains if they do not exist yet.

        Args:
            *args: Unused positional arguments.
            **options: Unused command options.
        """
        public, _ = Customer.objects.get_or_create(
            schema_name="public", defaults={"name": "Public"}
        )
        Domain.objects.get_or_create(
            domain="localhost", defaults={"tenant": public, "is_primary": True}
        )
        acme, _ = Customer.objects.get_or_create(
            schema_name="acme", defaults={"name": "Acme Inc."}
        )
        Domain.objects.get_or_create(
            domain="acme.localhost", defaults={"tenant": acme, "is_primary": True}
        )
        self.stdout.write(self.style.SUCCESS("Tenants ready."))
```

```bash
uv run python manage.py bootstrap_tenants
uv run python manage.py runserver
```

Open <http://acme.localhost:8000/admin/>: current browsers resolve any
`*.localhost` to `127.0.0.1`, with no `/etc/hosts` edits. A `Project` created
there exists only in the `acme` schema.

From now on, a new migration runs in **every** schema:

```bash
uv run python manage.py migrate_schemas
```

!!! warning "A migration costs N times"
    With 500 customers, a migration runs 500 times. A slow migration (an index
    on a big table, a heavy `RunPython`) multiplies deploy time. Time it against
    a copy of the production database before shipping.

### 4. Code outside the request: `schema_context`

Outside a request (management command, shell, script) there is no middleware to
pick the schema. You pick it with a context manager:

```python
# apps/projects/management/commands/count_projects.py
from django.core.management.base import BaseCommand
from django_tenants.utils import get_tenant_model, schema_context

from apps.projects.models import Project


class Command(BaseCommand):
    """Print how many projects each customer has."""

    help = "Count projects in every customer schema."

    def handle(self, *args: object, **options: object) -> None:
        """Visit every non-public schema and count its projects.

        Args:
            *args: Unused positional arguments.
            **options: Unused command options.
        """
        for customer in get_tenant_model().objects.exclude(schema_name="public"):
            with schema_context(customer.schema_name):
                total = Project.objects.count()
            self.stdout.write(f"{customer.name}: {total} project(s)")
```

django-tenants also ships `tenant_command`, which runs any command inside a
schema: `manage.py tenant_command shell --schema=acme`.

### 5. Celery per tenant: `tenant-schemas-celery`

A task fired from a request of the `acme` customer runs in a worker that knows
**nothing** about that request. Without help it runs in the `public` schema and
cannot find the data. `tenant-schemas-celery` writes the schema into the message
and restores it in the worker:

```bash
uv add celery tenant-schemas-celery
```

```python
# config/celery.py
import os

from tenant_schemas_celery.app import CeleryApp

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

app = CeleryApp("config")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()
```

```python
# apps/projects/tasks.py
from datetime import timedelta

from django.utils import timezone

from apps.projects.models import Project
from config.celery import app


@app.task
def archive_old_projects() -> int:
    """Delete this customer's projects older than one year.

    Returns:
        How many projects were removed from the current schema.
    """
    cutoff = timezone.now() - timedelta(days=365)
    removed, _ = Project.objects.filter(created_at__lt=cutoff).delete()
    return removed
```

Called from inside an `acme` request, `archive_old_projects.delay()` runs in the
`acme` schema. The only change was `Celery(...)` to `CeleryApp(...)`; the rest is
the usual [Celery](celery.md).

### 6. Cache without mixing customers

The cache knows nothing about schemas: `acme`'s `"dashboard"` key and
`globex`'s would be the same. django-tenants ships a function that prefixes the
key with the schema:

```python
# config/settings.py
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": "redis://localhost:6379/1",
        "KEY_FUNCTION": "django_tenants.cache.make_key",
    }
}
```

!!! danger "Everything that is not the database needs the same care"
    Schema isolation covers **only the database**. Cache, uploaded files, queue
    names and logs stay shared. Prefix each one with the `schema_name`, or one
    customer reads another's file even with the database isolated.

### 7. Tests

Since the feature belongs to PostgreSQL, tests need PostgreSQL too.
django-tenants ships a `TestCase` that creates a test tenant, and a client that
already sends its host:

```python
# apps/projects/tests/test_isolation.py
from django_tenants.test.cases import TenantTestCase
from django_tenants.test.client import TenantClient
from django_tenants.utils import schema_context

from apps.customers.models import Customer, Domain
from apps.projects.models import Project


class ProjectIsolationTests(TenantTestCase):
    """Prove that one customer never sees another customer's projects."""

    def setUp(self) -> None:
        """Create a client bound to the test tenant's domain."""
        super().setUp()
        self.client = TenantClient(self.tenant)

    def test_other_schema_does_not_see_project(self) -> None:
        """A project created in the test tenant is invisible in another one."""
        Project.objects.create(name="Secret")
        other = Customer.objects.create(schema_name="other", name="Other")
        Domain.objects.create(domain="other.test.com", tenant=other)

        with schema_context("other"):
            self.assertEqual(Project.objects.count(), 0)
        self.assertEqual(Project.objects.count(), 1)
```

!!! tip "Test the isolation, not just the feature"
    The most valuable test in a multi-tenant system is the one proving the data
    does **not** show up for another customer. Write one for every sensitive
    model.

## When **not** to use it

| Signal | Better option |
| --- | --- |
| Thousands of small customers | Shared database + FK ([patterns](../referencia/real-world-patterns.md)) |
| Reports across all customers | Shared database (querying N schemas is slow) |
| The database is not PostgreSQL | Shared database |
| Few large customers, contract requires isolation or per-customer restore | **django-tenants** |

## Recap

- **Schema per tenant**: each customer gets a PostgreSQL schema; the middleware
  switches the `search_path` on every request and the code does not filter by
  tenant.
- **`SHARED_APPS`** live in `public`; **`TENANT_APPS`** are copied into every
  schema. Decide where `auth` lives before the first migration.
- **`migrate_schemas`** replaces `migrate`, and its cost grows with the number
  of customers.
- Outside the request, use **`schema_context`**; in Celery, `CeleryApp` from
  **`tenant-schemas-celery`**.
- The database is isolated, the rest is not: prefix **cache**, files and queues
  with the schema.
- Test the **isolation**, on PostgreSQL.

Back to the [ecosystem map](index.md).
