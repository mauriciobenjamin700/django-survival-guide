# Multi-tenancy com django-tenants

Em [Padrões do mundo real](../referencia/real-world-patterns.md) você viu as duas
famílias de multi-tenancy e o código da mais simples: banco compartilhado com uma
FK de tenant em cada linha. Esta página implementa a outra, **um schema
PostgreSQL por cliente**, com a biblioteca de referência: o **django-tenants**.

!!! quote "Pensa como criança 🧒"
    Banco compartilhado é um **armário único** com etiquetas: cada gaveta tem o
    nome do dono, e você confia que ninguém abre a gaveta errada. Schema por
    tenant é dar a cada cliente **o próprio armário**, com as mesmas gavetas
    dentro. O porteiro (o middleware) olha o crachá na entrada e te leva ao
    armário certo. Abrir a gaveta do outro deixa de ser um descuido possível.

## Caso de uso

Você vende um sistema como serviço para empresas. Cada empresa acessa pelo
próprio subdomínio (`acme.seusistema.com`, `globex.seusistema.com`) e:

- os dados de uma **nunca** podem aparecer para outra, nem por bug;
- uma empresa pede **backup ou restauração só dos dados dela**;
- algumas tabelas são **globais** (planos, tabelas de referência, a própria lista
  de clientes) e outras são **de cada cliente** (projetos, relatórios).

O banco compartilhado resolve o primeiro ponto **só se o código nunca errar**.
O schema por tenant faz o banco garantir o isolamento.

## Possibilidades

### Como funciona por dentro

No PostgreSQL, um **schema** é um namespace de tabelas dentro do mesmo banco. O
django-tenants cria um schema por cliente e, a cada request, troca o
`search_path` da conexão para o schema certo. O seu código continua escrevendo
`Project.objects.all()`, sem filtro de tenant.

```mermaid
flowchart LR
    R["Request<br/>acme.localhost"] --> M["TenantMainMiddleware<br/>acha o Domain"]
    M --> S["SET search_path = acme, public"]
    S --> V["View<br/>Project.objects.all()"]
    V --> T[("schema acme<br/>tabela project")]
    P[("schema public<br/>customers, domains, planos")]
```

O schema `public` guarda o que é compartilhado: a tabela de clientes, a de
domínios e os apps marcados como `SHARED_APPS`.

### 1. Instalar e configurar

```bash
uv add django-tenants "psycopg[binary]"
```

!!! warning "Só PostgreSQL, e confira a versão do Django"
    Schemas são um recurso do PostgreSQL: o django-tenants não funciona com
    SQLite nem MySQL, inclusive nos testes. Antes de instalar, confira no
    changelog do django-tenants se a versão suporta a sua versão do Django.

O settings separa os apps em dois grupos e troca o backend do banco:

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

Peça por peça:

- **`SHARED_APPS`** têm as tabelas só no schema `public`. O `django_tenants`
  vem primeiro, e o app dos clientes fica aqui.
- **`TENANT_APPS`** ganham uma cópia das tabelas em **cada** schema de cliente.
- **`ENGINE`** troca para o backend do django-tenants, que sabe mudar o
  `search_path`.
- **`TenantSyncRouter`** decide em quais schemas cada app migra.
- **`TenantMainMiddleware`** vem **em primeiro**: tudo que roda depois dele já
  enxerga o schema do cliente.

!!! tip "Onde fica o login?"
    Com `django.contrib.auth` em `SHARED_APPS`, um usuário é global e pode
    entrar em vários clientes. Se cada cliente tiver os próprios usuários,
    `auth` também vai para `TENANT_APPS`. É uma decisão de produto, tome antes
    da primeira migração: trocar depois exige mover dados entre schemas.

### 2. Os models de cliente e domínio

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

O `TenantMixin` adiciona o campo `schema_name`. Com `auto_create_schema = True`,
salvar um `Customer` cria o schema e roda as migrações dos `TENANT_APPS` nele. O
`DomainMixin` adiciona `domain`, `tenant` e `is_primary`.

Os models dos `TENANT_APPS` são models comuns, **sem FK de tenant**:

```python
# apps/projects/models.py
from django.db import models


class Project(models.Model):
    """A project that lives inside one customer's schema."""

    name = models.CharField(max_length=200)
    created_at = models.DateTimeField(auto_now_add=True)
```

### 3. Migrar e criar os primeiros clientes

O `migrate` comum dá lugar ao `migrate_schemas`:

```bash
uv run python manage.py makemigrations customers projects
uv run python manage.py migrate_schemas --shared
```

O `--shared` migra só o schema `public`. Agora crie o tenant público (dono do
domínio raiz) e um cliente:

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
        self.stdout.write(self.style.SUCCESS("Tenants prontos."))
```

```bash
uv run python manage.py bootstrap_tenants
uv run python manage.py runserver
```

Abra <http://acme.localhost:8000/admin/>: os navegadores atuais resolvem
qualquer `*.localhost` para `127.0.0.1`, sem mexer no `/etc/hosts`. Um
`Project` criado ali existe só no schema `acme`.

Daqui em diante, migração nova roda em **todos** os schemas:

```bash
uv run python manage.py migrate_schemas
```

!!! warning "Migração custa N vezes"
    Com 500 clientes, uma migração roda 500 vezes. Migração lenta (índice em
    tabela grande, `RunPython` pesado) multiplica o tempo de deploy. Teste o
    tempo com uma cópia do banco de produção antes de subir.

### 4. Código fora do request: `schema_context`

Fora de um request (management command, shell, script) não existe middleware
para escolher o schema. Você escolhe com um gerenciador de contexto:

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
            self.stdout.write(f"{customer.name}: {total} projeto(s)")
```

O django-tenants também traz `tenant_command`, que roda qualquer comando dentro
de um schema: `manage.py tenant_command shell --schema=acme`.

### 5. Celery por tenant: `tenant-schemas-celery`

Uma task disparada de um request do cliente `acme` roda num worker que **não**
sabe nada do request. Sem ajuda, ela roda no schema `public` e não acha os
dados. O `tenant-schemas-celery` grava o schema na mensagem e o restaura no
worker:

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

Chamada de dentro de um request do `acme`, `archive_old_projects.delay()` roda
no schema `acme`. A única troca foi `Celery(...)` por `CeleryApp(...)`; o resto é
o [Celery](celery.md) de sempre.

### 6. Cache sem misturar clientes

O cache não conhece schemas: a chave `"dashboard"` do `acme` e a do `globex`
seriam a mesma. O django-tenants traz uma função que prefixa a chave com o
schema:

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

!!! danger "Tudo que não é o banco precisa do mesmo cuidado"
    O isolamento do schema vale **só para o banco**. Cache, arquivos de upload,
    nomes de fila e logs continuam compartilhados. Prefixe cada um com o
    `schema_name`, ou um cliente lê o arquivo do outro mesmo com o banco
    isolado.

### 7. Testes

Como o recurso é do PostgreSQL, os testes também precisam de PostgreSQL. O
django-tenants traz um `TestCase` que cria um tenant de teste e um client que
já manda o host dele:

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
        Project.objects.create(name="Secreto")
        other = Customer.objects.create(schema_name="other", name="Other")
        Domain.objects.create(domain="other.test.com", tenant=other)

        with schema_context("other"):
            self.assertEqual(Project.objects.count(), 0)
        self.assertEqual(Project.objects.count(), 1)
```

!!! tip "Teste o isolamento, não só a feature"
    O teste mais valioso de um sistema multi-tenant é o que prova que o dado
    **não** aparece no outro cliente. Escreva um assim para cada model sensível.

## Quando **não** usar

| Sinal | Melhor opção |
| --- | --- |
| Milhares de clientes pequenos | Banco compartilhado + FK ([padrões](../referencia/real-world-patterns.md)) |
| Relatórios que cruzam todos os clientes | Banco compartilhado (consultar N schemas é lento) |
| Banco não é PostgreSQL | Banco compartilhado |
| Poucos clientes grandes, contrato exige isolamento ou restore por cliente | **django-tenants** |

## Recap

- **Schema por tenant**: cada cliente ganha um schema PostgreSQL; o middleware
  troca o `search_path` a cada request e o código não filtra por tenant.
- **`SHARED_APPS`** ficam no `public`; **`TENANT_APPS`** são copiados em cada
  schema. Decida onde fica o `auth` antes da primeira migração.
- **`migrate_schemas`** substitui o `migrate`, e o custo cresce com o número de
  clientes.
- Fora do request, use **`schema_context`**; no Celery, **`CeleryApp`** do
  `tenant-schemas-celery`.
- O banco fica isolado, o resto não: prefixe **cache**, arquivos e filas com o
  schema.
- Teste o **isolamento**, em PostgreSQL.

Voltar ao [mapa do ecossistema](index.md).
