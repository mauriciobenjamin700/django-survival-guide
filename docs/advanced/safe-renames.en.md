# Renaming without losing data

!!! quote "Think like a child 🧒"
    Changing the label on a drawer is not the same as throwing the drawer away
    and buying a new one. In the first case the socks are still inside; in the
    second you end up with a shiny new drawer that is **empty**. Renaming models
    and fields in Django works the same way: unless you say, in so many words,
    "only the name changed", Django may understand "throw it away and make a new
    one" — and the socks (the data) go with it.

You already know how to generate and apply [migrations](../tutorial/migrations.md).
This page is about one specific kind, and the trickiest one: **renaming** models,
fields and choice values in a project that is **already in production**, with
real data, permissions assigned to groups, and a frontend consuming the API.

The lessons come from a real, large migration: a Django 6 modular monolith
(~16 apps, PostgreSQL, DRF and a React client generated from the OpenAPI schema)
that had **every** identifier renamed from Portuguese to English. Not one row
was lost — but only because each trap below was caught in time.

## Use case

An online shop was born with its code in Portuguese:

```python
from django.db import models


class EstadoPedido(models.TextChoices):
    PENDENTE = "pendente", "Pendente"
    PAGO = "pago", "Pago"
    CANCELADO = "cancelado", "Cancelado"


class Loja(models.Model):
    nome = models.CharField("nome", max_length=120)


class Pedido(models.Model):
    loja = models.ForeignKey(
        Loja, on_delete=models.PROTECT, related_name="pedidos", verbose_name="loja"
    )
    estado = models.CharField(
        "estado", max_length=20, choices=EstadoPedido, default=EstadoPedido.PENDENTE
    )
    total = models.PositiveIntegerField("total (centavos)")

    class Meta:
        ordering = ("-id",)
        indexes = [models.Index(fields=["loja", "estado"])]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(total__gte=0), name="pedido_total_nao_negativo"
            ),
        ]


class TransicaoPedido(models.Model):
    pedido = models.ForeignKey(Pedido, on_delete=models.CASCADE, related_name="transicoes")
    de = models.CharField("de", max_length=20, choices=EstadoPedido)
    para = models.CharField("para", max_length=20, choices=EstadoPedido)
```

The team decided the code is now written in English: `Pedido` → `Order`,
`Loja` → `Store`, `TransicaoPedido` → `OrderTransition`, `EstadoPedido` →
`OrderStatus`, `estado` → `status`, `total` → `total_cents`, `de`/`para` →
`from_status`/`to_status`, and the stored value `"pendente"` becomes
`"pending"`. What shows up on screen (`verbose_name`, choice labels) **stays in
Portuguese** — users must not notice anything.

The naive path is: rename everything in the editor, run `makemigrations`, run
`migrate`. Let's see why that can wipe a whole table, lock groups out of the
admin and break the frontend — and how to do it right.

## Possibilities

### 1. Never trust `makemigrations` to rename

The autodetector compares the old state with the new one and **tries to guess**
whether something was renamed. When you change only a field's name and nothing
else, it asks:

```text
Was pedido.estado renamed to pedido.status (a CharField)? [y/N]
```

But change the name **and** something else in the same step (the `max_length`,
the `related_name`, the whole model) and it no longer recognises the rename and
generates:

```text
- Remove field estado from pedido
+ Add field status to pedido
- Delete model Pedido
+ Create model Order
```

And with `--noinput` (in CI, in a script) nobody answers the question: the
default answer is **no**, and you get the same `Remove` + `Add`.

`RemoveField` + `AddField` is `DROP COLUMN` + `ADD COLUMN`. `DeleteModel` +
`CreateModel` is `DROP TABLE` + `CREATE TABLE`. In dev, with an empty database,
it works. In production, it **deletes the data**.

!!! danger "Rule: rename migrations are written by hand"
    Create an empty file and write the operations yourself, in this order:

    1. `RenameModel` — the table changes name, the rows stay;
    2. `RenameField` — the column changes name, the values stay;
    3. `AlterField` — adjusts `choices`, `related_name`, `verbose_name` of the
       already renamed field;
    4. `AlterModelOptions` — `ordering` and other options that mention fields.

    Use `makemigrations` only at the end, to **confirm** nothing is left over.

```bash
uv run python manage.py makemigrations shop --empty --name english_names
# ... write the operations by hand ...
uv run python manage.py makemigrations --check --dry-run
```

`--check --dry-run` exits with a non-zero code if the models still diverge from
the migration state — and shows what it would generate. If any
`Remove`/`Delete` shows up, your migration missed something.

The skeleton of the shop's migration:

```python
# apps/shop/migrations/0005_english_names.py
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    """Rename the shop models and fields to English without touching any row.

    Constraints and indexes are added to this same migration in the next sections.
    """

    dependencies = [("shop", "0004_pedido_total")]

    operations = [
        migrations.RenameModel(old_name="Loja", new_name="Store"),
        migrations.RenameModel(old_name="Pedido", new_name="Order"),
        migrations.RenameModel(old_name="TransicaoPedido", new_name="OrderTransition"),
        migrations.RenameField(model_name="store", old_name="nome", new_name="name"),
        migrations.RenameField(model_name="order", old_name="loja", new_name="store"),
        migrations.RenameField(model_name="order", old_name="estado", new_name="status"),
        migrations.RenameField(model_name="order", old_name="total", new_name="total_cents"),
        migrations.RenameField(
            model_name="ordertransition", old_name="pedido", new_name="order"
        ),
        migrations.RenameField(
            model_name="ordertransition", old_name="de", new_name="from_status"
        ),
        migrations.RenameField(
            model_name="ordertransition", old_name="para", new_name="to_status"
        ),
        migrations.AlterField(
            model_name="order",
            name="store",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="orders",
                to="shop.store",
                verbose_name="loja",
            ),
        ),
        migrations.AlterField(
            model_name="order",
            name="status",
            field=models.CharField(
                choices=[
                    ("pending", "Pendente"),
                    ("paid", "Pago"),
                    ("canceled", "Cancelado"),
                ],
                default="pending",
                max_length=20,
                verbose_name="estado",
            ),
        ),
        # ... the same AlterField for ordertransition.order/from_status/to_status ...
        migrations.AlterModelOptions(name="order", options={"ordering": ("-id",)}),
    ]
```

!!! tip "`choices` and `related_name` do not touch the database"
    The `AlterField` above emits no SQL at all — `choices`, `related_name` and
    `verbose_name` live only in Python. It exists so the migration **state**
    matches the model; without it, the next `makemigrations` generates that
    `AlterField` on its own, in a stray file nobody asked for. Check with
    `sqlmigrate shop 0005`.

### 2. Constraints: drop first, recreate after

There is no `RenameConstraint`. The shop's `CheckConstraint` has a Portuguese
name and a condition that mentions `total`, which no longer exists. The safe
order is: **remove** the constraints under their old names at the start of the
migration, rename everything, and **recreate** them with the new names and
fields at the end.

```python
from django.db import migrations, models


class Migration(migrations.Migration):
    """Constraint steps of 0005_english_names; the other operations are omitted."""

    dependencies = [("shop", "0004_pedido_total")]

    operations = [
        migrations.RemoveConstraint(model_name="pedido", name="pedido_total_nao_negativo"),
        migrations.RenameModel(old_name="Pedido", new_name="Order"),
        migrations.RenameField(model_name="order", old_name="total", new_name="total_cents"),
        migrations.AddConstraint(
            model_name="order",
            constraint=models.CheckConstraint(
                condition=models.Q(total_cents__gte=0), name="order_total_cents_gte_0"
            ),
        ),
    ]
```

!!! warning "Recreating validates the whole table"
    On PostgreSQL, `ADD CONSTRAINT ... CHECK` reads every row to validate it.
    On a table with millions of rows, that holds a lock while it runs. For large
    tables, plan the window — or keep the constraint's old name if it bothers
    nobody.

### 3. `Meta.indexes`: rename the index, don't rebuild it

Indexes without an explicit `name` get one generated from the **table and the
columns**: `shop_pedido_loja_id_9c1e2a_idx`. After `RenameModel` and
`RenameField`, the model generates a different name
(`shop_order_store_i_5b7d03_idx`), but `RenameField` **does not rewrite** the
fields inside the index in the migration state. Result: the autodetector
proposes `RemoveIndex` + `AddIndex` — that is, dropping and **rebuilding** the
index, which on a large table costs minutes of locking.

The way out is to separate what happens in the database from what happens in
the state:

```python
from django.db import migrations, models

OLD_INDEX = "shop_pedido_loja_id_9c1e2a_idx"
NEW_INDEX = "shop_order_store_i_5b7d03_idx"


class Migration(migrations.Migration):
    """Index steps of 0005_english_names; the other operations are omitted."""

    dependencies = [("shop", "0004_pedido_total")]

    operations = [
        migrations.RenameModel(old_name="Loja", new_name="Store"),
        migrations.RenameModel(old_name="Pedido", new_name="Order"),
        migrations.RenameField(model_name="order", old_name="loja", new_name="store"),
        migrations.RenameField(model_name="order", old_name="estado", new_name="status"),
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RenameIndex(
                    model_name="order", old_name=OLD_INDEX, new_name=NEW_INDEX
                ),
            ],
            state_operations=[
                migrations.RemoveIndex(model_name="order", name=OLD_INDEX),
                migrations.AddIndex(
                    model_name="order",
                    index=models.Index(fields=["store", "status"], name=NEW_INDEX),
                ),
            ],
        ),
    ]
```

- **In the database**: `ALTER INDEX ... RENAME TO ...` — instant, nothing is
  rebuilt.
- **In the state**: Django now "knows" the index has the new fields and the new
  name.

!!! tip "Where does the new name come from?"
    Write the `RenameField`s, run `makemigrations --dry-run -v 3` and copy the
    name that appears in the proposed `AddIndex`. It is the name the model
    generates — use exactly that, or the next `makemigrations` will propose the
    rebuild again. The block goes **inside** the same rename migration, right
    after the `RenameField`s.

!!! info "What about the indexes Django creates on its own?"
    The automatic index of each `ForeignKey` and the FK constraint names also
    carry the old table name (`shop_pedido_loja_id_...`), and
    `RenameModel`/`RenameField` leave them alone. That's fine: they are not in
    the migration state, and Django finds them by introspection when it needs to
    alter them. Only the ones in `Meta.indexes` and `Meta.constraints` need the
    care above.

### 4. Permissions: `RenameModel` forgets about them

When you run `RenameModel`, Django renames the `ContentType` by itself
(`shop.pedido` → `shop.order`). But the **codenames** of the
[permissions](../referencia/permissions.md) stay as they were: `change_pedido`
is still there, now pointing at the `order` `ContentType`.

Then `post_migrate` runs, does not find `change_order` and **creates a new
one** — with no groups. The code now checks `shop.change_order`, which nobody
has. The support team silently loses access to the admin, and nobody notices
until someone complains.

The fix is a `RunPython` that renames the codenames, **with its inverse**. If
the new codename already exists (a `post_migrate` from an earlier attempt), it
merges: moves groups and users over to the new permission and deletes the old
one.

```python
from django.apps.registry import Apps
from django.db import migrations
from django.db.backends.base.schema import BaseDatabaseSchemaEditor

APP_LABEL = "shop"
ACTIONS = ("add", "change", "delete", "view")
MODEL_NAMES = {"pedido": "order", "loja": "store", "transicaopedido": "ordertransition"}


def _move_permissions(apps: Apps, renames: dict[str, str]) -> None:
    """Rename permission codenames, merging into the new one if it already exists.

    Groups and users holding the old permission keep their access either way.
    """
    Permission = apps.get_model("auth", "Permission")
    for source, target in renames.items():
        for action in ACTIONS:
            old = Permission.objects.filter(
                content_type__app_label=APP_LABEL, codename=f"{action}_{source}"
            ).first()
            if old is None:
                continue
            new = Permission.objects.filter(
                content_type__app_label=APP_LABEL, codename=f"{action}_{target}"
            ).first()
            if new is None:
                old.codename = f"{action}_{target}"
                old.save(update_fields=["codename"])
                continue
            for group in old.group_set.all():
                group.permissions.add(new)
            for user in old.user_set.all():
                user.user_permissions.add(new)
            old.delete()


def permissions_forward(apps: Apps, schema_editor: BaseDatabaseSchemaEditor) -> None:
    """Rename the Portuguese codenames to the English model names."""
    _move_permissions(apps, MODEL_NAMES)


def permissions_backward(apps: Apps, schema_editor: BaseDatabaseSchemaEditor) -> None:
    """Rename the English codenames back to the Portuguese model names."""
    _move_permissions(apps, {new: old for old, new in MODEL_NAMES.items()})


class Migration(migrations.Migration):
    """Permission steps of 0005_english_names; the other operations are omitted."""

    dependencies = [
        ("shop", "0004_pedido_total"),
        ("auth", "0012_alter_user_first_name_max_length"),
        ("contenttypes", "0002_remove_content_type_name"),
    ]

    operations = [
        migrations.RenameModel(old_name="Loja", new_name="Store"),
        migrations.RenameModel(old_name="Pedido", new_name="Order"),
        # ... RenameField, indexes, AlterField, constraints ...
        migrations.RunPython(permissions_forward, permissions_backward),
    ]
```

!!! info "The permission's `name` goes stale too"
    The `Permission.name` field ("Can change pedido") is not used by any check —
    it only shows up in the admin. Updating it is optional; what matters for
    access is the `codename`.

**Custom** permissions in `Meta.permissions` (`("approve_pedido", ...)`) do not
follow the `action_model` pattern: rename those by their exact name, in the
same `RunPython`.

### 5. Stored choice values: a reversible data migration

Renaming the enum member (`PENDENTE` → `PENDING`) is just code. Changing the
**stored value** (`"pendente"` → `"pending"`) is changing data — every existing
row has to be rewritten. Use an old → new dictionary and derive the inverse from
it:

```python
# apps/shop/migrations/0006_translate_order_status.py
from django.apps.registry import Apps
from django.db import migrations
from django.db.backends.base.schema import BaseDatabaseSchemaEditor

STATUS_VALUES = {"pendente": "pending", "pago": "paid", "cancelado": "canceled"}

# Every (model, field) that stores an OrderStatus value, copies included.
STATUS_FIELDS = (
    ("Order", "status"),
    ("OrderTransition", "from_status"),
    ("OrderTransition", "to_status"),
)


def _translate(
    apps: Apps, schema_editor: BaseDatabaseSchemaEditor, values: dict[str, str]
) -> None:
    """Rewrite stored status values, then flush deferred constraint checks."""
    for model_name, field in STATUS_FIELDS:
        manager = apps.get_model("shop", model_name).objects
        for old, new in values.items():
            manager.filter(**{field: old}).update(**{field: new})
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute("SET CONSTRAINTS ALL IMMEDIATE")


def values_forward(apps: Apps, schema_editor: BaseDatabaseSchemaEditor) -> None:
    """Translate stored statuses from Portuguese to English."""
    _translate(apps, schema_editor, STATUS_VALUES)


def values_backward(apps: Apps, schema_editor: BaseDatabaseSchemaEditor) -> None:
    """Translate stored statuses back from English to Portuguese."""
    _translate(apps, schema_editor, {new: old for old, new in STATUS_VALUES.items()})


class Migration(migrations.Migration):
    """Translate the stored order statuses, in both directions."""

    dependencies = [("shop", "0005_english_names")]

    operations = [
        migrations.RunPython(values_forward, values_backward),
    ]
```

Three rules hidden in that block:

- **Always `apps.get_model()`**, never `from apps.shop.models import Order`.
  The app's code will keep changing; the migration has to describe **that**
  point in history. Importing the current model in an old migration is a time
  bomb for whoever runs `migrate` from scratch a year from now. The same goes
  for the enum: copy the values into the migration, don't import `OrderStatus`.
- **Look for copies of the value.** The order status does not live only in
  `Order.status`: transition/audit tables keep `from_status` and `to_status`,
  event logs keep the status inside a JSON, reports keep snapshots. If you
  translate only the main column, history ends up with half its values in each
  language. `grep` for the enum name across the whole project before writing
  the dictionary.
- **The inverse is mandatory.** Without `reverse_code`, `migrate shop 0005`
  fails with `IrreversibleError` — and you find out precisely on the day you
  need to go back.

!!! danger "`SET CONSTRAINTS ALL IMMEDIATE`: why that line exists"
    On PostgreSQL, each migration runs in a transaction, and Django's foreign
    keys are created as `DEFERRABLE INITIALLY DEFERRED`. An `UPDATE` on a table
    with an FK may queue a trigger event to be checked at `COMMIT`. If, **in the
    same transaction**, an `ALTER TABLE` on that table comes later, Postgres
    refuses:

    ```text
    cannot ALTER TABLE "shop_order" because it has pending trigger events
    ```

    You might think "but I put the `RunPython` at the end". Going forward, yes.
    Going **backward** the order flips: `values_backward` runs **first** and the
    reverted `RenameField`s come after. `SET CONSTRAINTS ALL IMMEDIATE` fires
    the pending checks right away, and the migration runs in both directions.

    The alternative is to put the data migration in a **separate file** (like
    `0006` above): each migration has its own transaction, so pending events
    never meet an `ALTER TABLE`. With both (the `SET CONSTRAINTS` line **and**
    a separate file), you are covered even if someone moves the `RunPython`
    into `0005` later.

For more on `RunPython` and `RunSQL`, see
[Advanced ORM II](../referencia/advanced-db.md).

### 6. Label, stored value and enum member are three different things

A choice has three layers, and each one may change (or not) for a different
reason:

| Layer | Example | Who reads it | Moves to English? |
| --- | --- | --- | --- |
| Member | `OrderStatus.PENDING` | the code | Yes, always |
| Stored value | `"pending"` | the database, the API JSON | Yes, with a data migration |
| Label | `"Pendente"` | the user, on screen | No — it is product copy |

```python
from django.db import models


class OrderStatus(models.TextChoices):
    PENDING = "pending", "Pendente"
    PAID = "paid", "Pago"
    CANCELED = "canceled", "Cancelado"
```

Sometimes the **value** has to stay in Portuguese even with an English member:
when a screen shows the raw value, with no label, or when the value has already
left the system (a key sent to a partner, a report somebody archives). Then the
member changes and the value stays:

```python
from enum import StrEnum


class DiscrepancyType(StrEnum):
    """Discrepancy kinds; values stay in Portuguese because the screen shows them raw."""

    STATUS_MISMATCH = "estado_diferente"
    AMOUNT_MISMATCH = "valor_diferente"
    MISSING_AT_GATEWAY = "ausente_no_gateway"
```

The code reads well (`DiscrepancyType.STATUS_MISMATCH`) and nothing changes for
whoever uses the screen. Write down the **why** in the docstring — otherwise the
next person "fixes" the value to English.

!!! warning "Also leave alone"
    Not everything in Portuguese should change. Keep as is: values that have
    **left** the system (idempotency keys, references sent to payment
    gateways), raw bodies of received webhooks, `upload_to` folders with files
    already written, session keys already open in browsers, and public page
    URLs (saved links, SEO).

### 7. Prove the migration goes back

"It ran in dev" proves nothing: the dev database almost never has every choice
value or groups with permissions. Prove reversibility on a **throwaway**
database, seeded with the worst case:

1. Take the database back to the migration **before** the rename.
2. Seed it: one row with **each** choice value (transition tables included) and
   a group + a user holding the model's permissions.
3. Go forward, back and forward again, comparing values and permissions at each
   step.

```bash
uv run python manage.py migrate shop 0004_pedido_total    # before the rename
uv run python manage.py shell < scripts/seed_rename_check.py
uv run python manage.py migrate shop                      # forward
uv run python manage.py migrate shop 0004_pedido_total    # back
uv run python manage.py migrate shop                      # forward again
uv run python manage.py makemigrations --check --dry-run  # nothing pending
```

Even better: turn it into a test that runs in CI forever.

```python
import pytest
from django.apps import apps as global_apps
from django.contrib.auth.management import create_permissions
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

BEFORE = [("shop", "0004_pedido_total")]
AFTER = [("shop", "0006_translate_order_status")]
OLD_VALUES = {"pendente", "pago", "cancelado"}
NEW_VALUES = {"pending", "paid", "canceled"}


def _migrate(target: list[tuple[str, str]]) -> MigrationExecutor:
    """Move the test database to ``target`` and return a fresh executor."""
    MigrationExecutor(connection).migrate(target)
    return MigrationExecutor(connection)


@pytest.mark.django_db(transaction=True)
def test_rename_keeps_values_and_permissions_both_ways() -> None:
    """Every status and every group permission survives forward, back, forward."""
    executor = _migrate(BEFORE)
    old_apps = executor.loader.project_state(BEFORE).apps
    Loja = old_apps.get_model("shop", "Loja")
    Pedido = old_apps.get_model("shop", "Pedido")
    Group = old_apps.get_model("auth", "Group")
    Permission = old_apps.get_model("auth", "Permission")

    loja = Loja.objects.create(nome="Loja Centro")
    for estado in OLD_VALUES:
        Pedido.objects.create(loja=loja, estado=estado, total=1000)
    create_permissions(global_apps.get_app_config("shop"), verbosity=0, apps=old_apps)
    support = Group.objects.create(name="support")
    support.permissions.add(Permission.objects.get(codename="change_pedido"))

    executor = _migrate(AFTER)
    Order = executor.loader.project_state(AFTER).apps.get_model("shop", "Order")
    assert set(Order.objects.values_list("status", flat=True)) == NEW_VALUES
    assert support.permissions.filter(codename="change_order").exists()

    executor = _migrate(BEFORE)
    assert set(Pedido.objects.values_list("estado", flat=True)) == OLD_VALUES
    assert support.permissions.filter(codename="change_pedido").exists()

    _migrate(executor.loader.graph.leaf_nodes())
```

!!! warning "Migration tests are slow — and worth every second"
    `transaction=True` plus migrating back and forth puts the test in the range
    of seconds. Mark them (`@pytest.mark.migrations`) and run them in CI, not on
    every `Ctrl+S`. Always finish by migrating to the graph's leaf nodes,
    otherwise the next test finds the database in the past.

Finally, check that the **names** in the database match the model. An index
with an old name works, but the next `makemigrations` will want to recreate it:

```python
import pytest
from django.db import connection

from apps.shop.models import Order


@pytest.mark.django_db
def test_index_and_constraint_names_match_the_model() -> None:
    """The database holds exactly the names the model declares."""
    with connection.cursor() as cursor:
        in_database = connection.introspection.get_constraints(
            cursor, Order._meta.db_table
        )
    for index in Order._meta.indexes:
        assert index.name in in_database
    for constraint in Order._meta.constraints:
        assert constraint.name in in_database
```

### 8. At scale: dozens of models, many apps

Renaming one model is an afternoon. Renaming a whole project is a work
programme. What made the difference:

#### A glossary before the first line

One file (`docs/glossary.md`) with **one English word per concept, no
synonyms** — the project's
[ubiquitous language](https://martinfowler.com/bliki/UbiquitousLanguage.html).
A term that isn't there goes in within the same PR, before it is used. Without
it, one app ends up with `Order`, another with `Purchase`, and a third with
`Request`.

Alongside the words, **naming patterns** that carry meaning:

| Pattern | Example | Why |
| --- | --- | --- |
| Money ends in `_cents` | `total` → `total_cents` | The unit is visible at the call site and in the JSON |
| Date-time in `_at`, date-only in `_on` | `criado_em` → `created_at`, `vence_em` → `due_on` | You know the type without opening the model |
| Durations state the unit | `prazo` → `deadline_days` | `deadline=7` is 7 what? |
| Who did it ends in `_by` | `aprovado_por` → `approved_by` | Always an FK to the user |
| Booleans start with `is_`/`has_`/`can_` | `pago` → `is_paid` | Reads as a question |
| `estado` is always `status` | `EstadoPedido` → `OrderStatus` | One concept, one word |
| Services are `verb_noun` | `cancelar_pedido` → `cancel_order` | Explicit action |
| Selectors start with `get_` (one or `None`) or `list_` (collection) | `pedidos_da_loja` → `list_store_orders` | The return type is in the name |
| Validators that raise start with `require_` | `exigir_gerente` → `require_manager` | Warns that it may blow up |
| Names that clash with Python/Django get the domain | `Devolucao` → `ReturnRequest`, not `Return` | `return` is a reserved word |

#### One PR per app, in import-graph order

Count who imports whom (`from apps.X` outside `apps/X/`). Start with the apps
**nobody imports** — renaming them touches nothing else — and finish with the
ones **everybody imports**. The shared core (`core`) goes last.

```mermaid
flowchart LR
    A["Leaves<br/>(nobody imports)"] --> B["created_at/updated_at<br/>of the base model"]
    B --> C["Middle apps<br/>(few consumers)"]
    C --> D["Central apps<br/>(orders, catalog, stores)"]
    D --> E["core<br/>(everybody imports)"]
```

Each PR renames the app and the **call sites** in the other apps that use its
facade — but does not migrate the other apps. The
[import-linter](../tutorial/shared-code.md#step-6-lock-the-boundary-with-import-linter)
contracts change along with it when a module is renamed.

!!! tip "The base model field goes alone and early"
    `criado_em`/`atualizado_em` on an abstract `BaseModel` show up in **every**
    app: that's one `RenameField` in each. It's mechanical, but it touches
    everything. Do it in its own PR, right after the first pilot app — that way
    the following apps are born with the final names and their migrations
    mention `created_at` in `Meta.indexes`, not the old name.

#### Stacked PRs

Each app depends on the previous one being renamed. Instead of waiting for one
to merge before starting the next, **stack** them: app 3's PR branches off app
2's branch, which branches off app 1's. Reviews move in parallel; when the base
lands, the next one is rebased.

#### API and frontend in the same PR

API paths (`/api/pedidos/` → `/api/orders/`) and JSON field names change with
the app. The
[TypeScript client generated from the schema](drf-advanced.md#a-typed-typescript-client-from-the-schema)
is regenerated **in the same PR**, and the frontend `typecheck` points at every
screen still using the old name. If backend and frontend go in separate PRs,
there is a window in which `main` is broken.

!!! warning "OpenAPI component names collide"
    Two serializers called `ImportPreview` in different apps become **one**
    component in the schema, and the generated client comes out wrong. When
    renaming, put the domain in front whenever there is a risk:
    `StoreImportPreview`.

#### The per-app recipe

1. Rename in code: models, enums, services, selectors, views, serializers,
   admin, tasks, tests, commands — and the call sites in the other apps.
2. Write the migration **by hand**: constraints removed → `RenameModel` →
   `RenameField` → indexes with `SeparateDatabaseAndState` → `AlterField` →
   `AlterModelOptions` → constraints recreated → `RunPython` for values and
   permissions.
3. Never edit old migrations. Never import app code in a migration.
4. Verify: `makemigrations --check --dry-run`, `migrate` on a clean database,
   forward and back on a seeded database, the full suite, lint,
   `lint-imports`, and the frontend `typecheck` + tests with the regenerated
   client.

!!! quote "📖 In the official docs"
    - [Migration operations](https://docs.djangoproject.com/en/stable/ref/migration-operations/)
      — `RenameModel`, `RenameField`, `RenameIndex`, `SeparateDatabaseAndState`, `RunPython`
    - [Writing migrations](https://docs.djangoproject.com/en/stable/howto/writing-migrations/)
    - [Permissions and authorization](https://docs.djangoproject.com/en/stable/topics/auth/default/#permissions-and-authorization)

Renaming the database is half the job: webhook URLs, Celery tasks, cache keys and environment variables are names too, and they break in other ways. See [Names that are contracts](naming-contracts.md).

## Recap

- **`makemigrations` guesses renames** and sometimes guesses wrong: `Remove` +
  `Add` or `Delete` + `Create` delete data. Rename migrations are written by
  hand; `--check --dry-run` only confirms.
- **Constraints**: remove under the old name at the start, recreate under the
  new name at the end.
- **Indexes**: `SeparateDatabaseAndState` with `RenameIndex` in the database and
  `RemoveIndex` + `AddIndex` in the state — rename instead of rebuild.
- **Permissions**: `RenameModel` renames the `ContentType`, not the codenames.
  A reversible `RunPython` moves the codenames and keeps groups and users.
- **Choice values**: `RunPython` with a dictionary and its inverse, always
  `apps.get_model()`, including copies of the value (transitions, audit). On
  Postgres, `SET CONSTRAINTS ALL IMMEDIATE` after the `UPDATE`s.
- **Member, value and label** are independent: the member goes to English, the
  label stays in the product's language, and the value changes only when
  nobody outside depends on it.
- **Prove the way back**: forward, back and forward on a throwaway database with
  every value and every permission — ideally as a test.
- **At scale**: glossary first, one PR per app in import-graph order, the base
  model alone and early, stacked PRs, API and generated client in the same PR.
