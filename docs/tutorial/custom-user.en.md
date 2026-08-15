# Custom user model

!!! info "Starting point"
    This page picks up where **[Setting up the project](project-setup.md)**
    stopped: you already have `config/`, `apps/blog/` and a passing
    `manage.py check`. And you have **not** run `migrate` on this project yet.

Before modelling any table, one decision is still missing — and it has an expiry
date. It's the decision about **who the user of your project is**.

!!! quote "Think like a child 🧒"
    Every school hands out a standard badge: name and photo. **Your** school
    also wants the class and the birthday on it. You don't throw the template
    away — you take the standard badge and **add** what's missing.

    The catch: the badge gets laminated on day one. After that, adding a field
    means reprinting everybody's badge.

## Why now, and not later

Django ships a ready-made user model (`django.contrib.auth.User`): `username`,
`email`, `password`, permissions, groups. It works. The problem isn't the model
— it's what happens on the **first migration**.

When you run `migrate` for the first time, Django creates the tables and writes
the **foreign keys** pointing at whichever user model was in effect at that
moment. `admin`, `auth`, and any table of yours that relates to a user get tied
to it.

!!! danger "Set `AUTH_USER_MODEL` BEFORE the first `migrate`"
    This is Django's gotcha nº 1. Swapping the user model once the database
    exists means rebuilding tables by hand, writing a data migration and, in
    practice, **wiping your development database**. In production, with real
    people's data inside, it's a risky operation with a maintenance window.

    Rule of thumb: in **every** new project, create an `accounts` app with a
    custom `User` — even an empty one — **before** the first migration. "I'll
    customize it later" is a trap.

And the key part: doing it now **costs nothing**. Three files and one settings
line today, versus surgery later.

```mermaid
flowchart LR
    A["New project"] --> B["Create accounts.User"]
    B --> C["AUTH_USER_MODEL"]
    C --> D["first migrate"]
    D --> E["Adding a field later<br/>= ordinary migration ✅"]
    A --> F["migrate straight away"]
    F --> G["Swapping the user later<br/>= rebuild the tables ❌"]
```

## Step 1 — the `accounts` app

Same procedure as the `blog`, at your project root:

```bash
mkdir -p apps/accounts
uv run python manage.py startapp accounts apps/accounts
```

!!! warning "Windows"
    ```powershell
    mkdir apps\accounts
    uv run python manage.py startapp accounts apps\accounts
    ```

Since the app doesn't live at the root, the generated `apps.py` has the wrong
`name` — the same fix you applied to the blog. Edit `apps/accounts/apps.py`:

```python
# apps/accounts/apps.py
from django.apps import AppConfig


class AccountsConfig(AppConfig):
    default_auto_field: str = "django.db.models.BigAutoField"
    name: str = "apps.accounts"  # (1)!
    label: str = "accounts"      # (2)!
```

1. The app's real import path.
2. The short alias. **This** is the name you write in
   `AUTH_USER_MODEL = "accounts.User"` — not the `name`.

## Step 2 — the `User` model

Write the whole `apps/accounts/models.py`:

```python
# apps/accounts/models.py
from django.contrib.auth.models import AbstractUser


class User(AbstractUser):
    """The application user, pointed at by ``settings.AUTH_USER_MODEL``."""

    class Meta:
        db_table = "users"
        ordering = ["username"]
        verbose_name = "User"
        verbose_name_plural = "Users"

    def __str__(self) -> str:
        """Return the username for admin and shell display."""
        return self.username
```

Two things to notice.

**No new field.** Yes, on purpose. `AbstractUser` already brings everything the
default user has (`username`, `email`, `password`, `is_staff`, `is_active`,
groups, permissions) — this class exists only so the project **owns** it. The
day you need a field, it's an ordinary migration.

**The `Meta` names the table.** Same rule as every model in this guide: without
`db_table`, the name comes out as `<label>_<model>` — `accounts_user` here, a
side effect of what the app is called. Declaring `users` picks the name that
makes sense in the database, and it survives renaming the app later.

??? info "`AbstractUser` vs `AbstractBaseUser`"
    `AbstractUser` is the complete user, open for you to **add fields** — what
    90% of projects need, and what we use here.

    `AbstractBaseUser` is the skeleton: password and "last login" only. You build
    the rest, including your own `Manager`. It's the path to **logging in by
    email with no `username`**, covered in the reference:
    **[Custom user model](../referencia/custom-user.md#approach-2-abstractbaseuser-baseusermanager-full-control)**.

    The good news: picking `AbstractUser` now doesn't lock you in. What's
    expensive is having no `AUTH_USER_MODEL` at all.

## Step 3 — wiring it in `settings.py`

Two edits in `config/settings.py`. First the app goes into `INSTALLED_APPS`:

```python
INSTALLED_APPS: list[str] = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "apps.accounts",  # (1)!
    "apps.blog",
]

AUTH_USER_MODEL: str = "accounts.User"  # (2)!
```

1. The import path, like every app.
2. The app's `label` plus the class name. Note it is **not**
   `apps.accounts.User` nor `apps.accounts.models.User` — it's
   `"<label>.<Model>"`.

!!! tip "Why a string and not the class?"
    `settings.py` is read **before** the apps load. Importing the model there
    would be a circular import. That's why Django takes a string and resolves it
    later — the same reason `ForeignKey("blog.Tag")` accepts a string.

## Step 4 — the admin

The user shows up in `/admin/`, but registering it with a plain `ModelAdmin`
would render the password field as text and save the password **unhashed**.
Django ships a dedicated admin for users — reuse it:

```python
# apps/accounts/admin.py
from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from apps.accounts.models import User


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    """Admin configuration for the project's user model."""

    list_display = ["username", "email", "first_name", "last_name", "is_staff"]
    search_fields = ["username", "email", "first_name", "last_name"]
```

`BaseUserAdmin` is what brings the correct password form (with the separate
"change password" flow) and the grouped permissions section. By inheriting from
it you only tweak what you want to change.

!!! danger "Never register the user with a plain `admin.ModelAdmin`"
    With `ModelAdmin`, the `password` field becomes a text input: whatever you
    type is stored **literally** in the column. Login stops working (Django
    compares hashes) and the password sits in plain text in the database.

## Referencing the user in the rest of the code

From here on there's a rule that holds for the whole project: **never import
`django.contrib.auth.models.User`**. Two forms replace that import:

| Where | What to use | Why |
| --- | --- | --- |
| `models.py` (FK, O2O, M2M) | `settings.AUTH_USER_MODEL` | Runs at module import, when the model may not be loaded yet; the string avoids a circular import |
| Views, forms, tests, services | `get_user_model()` | Resolves at runtime and returns the real class |

In models:

```python
# apps/blog/models.py
from django.conf import settings
from django.db import models


class Author(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="author_profile",
    )
```

Everywhere else:

```python
from django.contrib.auth import get_user_model

User = get_user_model()
user = User.objects.create_user("ana", password="secret123")
```

!!! quote "Think like a child 🧒"
    It's the difference between saying *"the class teacher"* and *"Mrs Martins"*.
    If Mrs Martins leaves, the first sentence is still true. `AUTH_USER_MODEL`
    is the role; the class is the person.

## Checking it

```bash
uv run python manage.py check
```

It should answer `System check identified no issues (0 silenced).`

!!! failure "`AUTH_USER_MODEL refers to model 'accounts.User' that has not been installed`"
    The model exists but the app isn't in `INSTALLED_APPS`, or the `label`
    doesn't match the string. Check that `AccountsConfig.label` is `accounts` and
    that `"apps.accounts"` is in the list.

!!! failure "`Migration admin.0001_initial is applied before its dependency accounts.0001_initial`"
    You had already run `migrate` before creating the user — exactly the problem
    this page prevents. In development the way out is to drop the database and
    start over (next section).

## I already ran `migrate`. Now what?

It depends on where the database is.

=== "Development (SQLite, throwaway data)"

    Drop the database and **your** apps' migrations, then start over:

    ```bash
    rm db.sqlite3
    rm apps/*/migrations/0*.py
    uv run python manage.py makemigrations
    uv run python manage.py migrate
    ```

    Thirty seconds. Which is exactly why now is the time to do this.

=== "Production (real data)"

    There's no safe shortcut. Two ways out, both laborious:

    1. **Manual migration**: create the new table, copy the rows from
       `auth_user`, repoint every FK, fix up `django_content_type` and
       `django_admin_log` — with a maintenance window and a tested rollback.
    2. **Accept the built-in user** and put the extra fields in a profile
       `OneToOneField` (exactly what the blog's `Author` does).

    Option 2 is the honest way out when it's already too late. Details in
    **[Custom user model](../referencia/custom-user.md)**.

!!! quote "📖 In the official documentation"
    - [Customizing authentication](https://docs.djangoproject.com/en/stable/topics/auth/customizing/)
    - [Substituting a custom User model](https://docs.djangoproject.com/en/stable/topics/auth/customizing/#substituting-a-custom-user-model)

## Recap

- The project's user is decided **before the first `migrate`** — after that the
  foreign keys are already written pointing at it.
- An `accounts` app with an **empty** `class User(AbstractUser)` is enough: it
  costs nothing now and a great deal later.
- `AUTH_USER_MODEL = "accounts.User"` uses the **app's `label` plus the class**,
  as a string, because `settings.py` loads before the models.
- Declare `db_table` here too — the table name is your decision, not a side
  effect.
- In the admin, inherit from `UserAdmin`, never from a plain `ModelAdmin`:
  that's what keeps the password hashed.
- Reference the user through `settings.AUTH_USER_MODEL` (in models) and
  `get_user_model()` (everywhere else). Never import the built-in `User`.

With the project's owner defined, we can model the blog tables in
**[Models and the ORM](models.md)**.
