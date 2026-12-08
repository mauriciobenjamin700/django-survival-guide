# Testing and development tools

This page collects the recipes that make the suite **fast, deterministic and
honest**, and the tools you switch on day to day to find out why a page is slow
or where a dependency came from.

The basics are already in the guide: [Testing](../advanced/testing.md) installs
pytest-django and tests a model, a view and an API;
[Testing in depth](../advanced/testing-advanced.md) introduces `model_bakery`,
`factory_boy`, `time-machine`, `responses`/`respx` and coverage. Here we pick up
where those pages stop: test settings, parallelism, recipes, traits, fixtures
that survive transactional tests, and debug toggles that never leak into
production. 🧪

!!! quote "Think like a child 🧒"
    Picture a **restaurant kitchen**. Before opening, the chef sets up a **test
    counter** (test settings): a pretend stove, pretend customers, nothing that
    charges real money. There are ready-made **moulds** (factories) to bake the
    same cake every time, a **toy clock** (time-machine) to pretend it is already
    tomorrow, and a **toy phone** (responses) that answers without calling
    anyone. In the real kitchen, the chef uses the **thermometer** (debug toolbar,
    silk, pyinstrument) to find out which pan is taking too long. And the **door
    checklist** (pre-commit, ruff, import-linter) stops anyone leaving with a
    dirty apron.

## Use case

The blog's suite (`example/apps/blog/tests/`) started small. Over time:

- A test began **sending a real request** because someone had the webhook URL in
  their `.env`.
- The suite takes **minutes**, and runs serially on a 16-core machine.
- Every test builds `Author`, `User` and `Post` by hand, with different data.
- The "comment editable for 15 minutes" test **fails sometimes**.
- After a `transaction=True` test, the following tests **lose data**.
- The post list is slow, and nobody knows whether it is SQL or Python.
- Nobody remembers **why** a library is installed.
- Code review keeps pointing out the same things: `null=True` on a `CharField`,
  `fields = "__all__"`, a model importing a heavy library.

Each item has a recipe below.

## Recipes

### 1. pytest-django — test settings that do not depend on your `.env`

!!! quote "📖 Official documentation"
    [pytest-django.readthedocs.io](https://pytest-django.readthedocs.io/en/latest/)

```bash
uv add --group dev pytest pytest-django
```

The first step towards a reliable suite is a **test-only settings module** that
**pins** everything each person's environment could change:

```python
# config/settings_test.py
from config.settings import *  # noqa: F403
from config.settings import INSTALLED_APPS, MIDDLEWARE

DEBUG: bool = False
PASSWORD_HASHERS: list[str] = ["django.contrib.auth.hashers.MD5PasswordHasher"]
STORAGES: dict[str, dict[str, str]] = {
    "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}
CACHES: dict[str, dict[str, str]] = {
    "default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}
}
TASKS: dict[str, dict[str, str]] = {
    "default": {"BACKEND": "django.tasks.backends.immediate.ImmediateBackend"}
}
BLOG_WEBHOOK_URL: str = "https://hooks.invalid/blog"
DEV_ONLY_APPS: set[str] = {"debug_toolbar", "silk"}
INSTALLED_APPS = [app for app in INSTALLED_APPS if app not in DEV_ONLY_APPS]
MIDDLEWARE = [
    middleware
    for middleware in MIDDLEWARE
    if "whitenoise" not in middleware and middleware.split(".")[0] not in DEV_ONLY_APPS
]
```

```toml
# pyproject.toml
[tool.pytest.ini_options]
DJANGO_SETTINGS_MODULE = "config.settings_test"
pythonpath = ["example"]
testpaths = ["example"]
python_files = ["test_*.py"]
addopts = "-q --strict-markers"
```

What each line buys you:

| Setting | Why |
| --- | --- |
| `MD5PasswordHasher` | The default hasher is slow on purpose; in tests, every `create_user` pays for it for nothing |
| `InMemoryStorage` | Uploads and exports neither dirty the disk nor collide in parallel |
| `LocMemCache` | One test's cache does not change the next test's result through Redis |
| `ImmediateBackend` | The task runs right away, without a worker or broker |
| `BLOG_WEBHOOK_URL` on `.invalid` | If a test forgets the mock, it fails instead of calling the partner |
| `DEV_ONLY_APPS` | Debug toolbar and silk stay out even with the flag on in `.env` |

!!! danger "Pin the integrations, do not trust `.env`"
    If an external service URL comes from the environment, the machine of whoever
    has the full `.env` runs the suite **against the real service**. The test
    passes for the wrong reason, or charges real money on a payment gateway.
    Override it in the test settings with an address that does not resolve
    (`.invalid` is reserved for that) or swap the client class for a fake.

#### Data a transactional test wipes

A test with `@pytest.mark.django_db(transaction=True)` empties **every** table
when it ends, including those a data migration filled. The next test finds the
table empty, and the error shows up somewhere with no defect at all. The cure is
to re-seed before every test that uses the database. Add it to the blog's
`conftest.py`, next to the fixtures already there:

```python
# apps/blog/tests/conftest.py
import pytest

from apps.blog.models import Tag

DEFAULT_TAGS: tuple[str, ...] = ("general", "announcements")


@pytest.fixture(autouse=True)
def _default_tags(request: pytest.FixtureRequest) -> None:
    """Re-create the default tags before every test that touches the database.

    A ``transaction=True`` test truncates every table when it ends, including
    rows a data migration created once. Re-seeding with ``get_or_create`` is
    idempotent, so it costs one query per tag when the rows already exist.

    Args:
        request: The pytest request, used to see whether the test uses the DB.
    """
    names = set(request.fixturenames)
    if request.node.get_closest_marker("django_db") is None:
        if not {"db", "transactional_db"} & names:
            return
        request.getfixturevalue(
            "transactional_db" if "transactional_db" in names else "db"
        )
    for name in DEFAULT_TAGS:
        Tag.objects.get_or_create(name=name)
```

!!! warning "`--reuse-db`: fast, until it is not"
    `pytest --reuse-db` keeps the test database between runs and skips creating
    it. Great in a tight loop, but the reused database **does not roll back** if
    you switched branches, edited an already applied migration or changed data
    seeded with `get_or_create` (the row already exists, so it is not updated).
    The symptom is phantom failures that disappear with `--create-db`. In a
    project whose schema changes with every delivery, keep `--reuse-db` **out**
    of `addopts` and use it only on demand, knowing `--create-db` is the reset
    button.

!!! tip "One `conftest.py` per app, not a giant one"
    Global fixtures (user, authenticated client) go in the root `conftest.py`;
    blog fixtures go in `apps/blog/tests/conftest.py`. A single file with
    thousands of lines becomes the place where nobody finds anything and
    everybody copies.

**Pairs well with:** pytest-xdist, [Testing](../advanced/testing.md),
[Per-environment configuration](../referencia/config-ambientes.md).

### 2. pytest-xdist — the suite on every core

!!! quote "📖 Official documentation"
    [pytest-xdist.readthedocs.io](https://pytest-xdist.readthedocs.io/en/stable/)

```bash
uv add --group dev pytest-xdist
uv run pytest -n auto
```

`-n auto` starts one process per core. pytest-django handles the database on its
own: each process gets its own test database, with a suffix (`test_blog_gw0`,
`test_blog_gw1`...).

| Command | When |
| --- | --- |
| `pytest -n auto` | Day to day and CI |
| `pytest -n auto --dist loadfile` | Tests from the same file in the same process (expensive module fixtures) |
| `pytest -n 0` | Turns parallelism off to use `breakpoint()` |
| `pytest -n auto --maxprocesses 4` | Caps the processes when the database or the machine cannot keep up |

What breaks in parallel is everything **shared outside the database**: a file
written to a fixed path, a Redis key, a fixed port. The test settings from
recipe 1 already handle storage and cache. For temporary files, use the
`tmp_path` fixture, which is unique per test.

!!! warning "Two suites, one Postgres"
    The `_gw0` suffix separates the processes of **one** run. Two CI jobs, or two
    people, pointing at the **same** Postgres server create `test_blog_gw0` at
    the same time and knock each other's database over. Give each run a suffix:

    ```python
    # config/settings_test.py
    import os

    from config.settings import DATABASES

    if DATABASES["default"]["ENGINE"].endswith("postgresql"):
        suffix = os.environ.get("TEST_DB_SUFFIX", "")
        DATABASES["default"]["TEST"] = {"NAME": f"test_blog{suffix}"}
    ```

    In CI: `TEST_DB_SUFFIX=_$CI_JOB_ID uv run pytest -n auto`.

**Pairs well with:** pytest-django (test settings), pre-commit (run it on
`pre-push`).

### 3. pytest-mock — swap one part without taking the machine apart

!!! quote "📖 Official documentation"
    [pytest-mock.readthedocs.io](https://pytest-mock.readthedocs.io/en/latest/)

```bash
uv add --group dev pytest-mock
```

The `mocker` fixture is `unittest.mock` with automatic cleanup at the end of the
test. The code under test publishes a post and enqueues the export from the
[xlsxwriter recipe](documents.md#3-xlsxwriter-large-formatted-exports):

```python
# apps/blog/services.py
from apps.blog.models import Post
from apps.blog.tasks import export_published_posts


def publish(post: Post) -> Post:
    """Publish a post and refresh the published-posts spreadsheet.

    Args:
        post: The draft to publish.

    Returns:
        The same post, now published and saved.
    """
    post.status = Post.Status.PUBLISHED
    post.save()
    export_published_posts.enqueue()
    return post
```

```python
# apps/blog/tests/test_services.py
from pytest_mock import MockerFixture

from apps.blog.models import Author, Post
from apps.blog.services import publish


def test_publish_enqueues_the_export(mocker: MockerFixture, author: Author) -> None:
    """Publishing stamps the date and enqueues exactly one export."""
    task = mocker.patch("apps.blog.services.export_published_posts")
    post = Post.objects.create(title="Draft", body="Text", author=author)

    publish(post)

    task.enqueue.assert_called_once_with()
    assert post.published_at is not None


def test_publish_saves_once(mocker: MockerFixture, author: Author) -> None:
    """``spy`` runs the real ``save`` and still counts the calls."""
    mocker.patch("apps.blog.services.export_published_posts")
    post = Post.objects.create(title="Draft", body="Text", author=author)
    save = mocker.spy(Post, "save")

    publish(post)

    assert save.call_count == 1
```

!!! warning "Patch where the name is **used**"
    `services.py` did `from apps.blog.tasks import export_published_posts`, so the
    name the code calls lives in `apps.blog.services`. A patch on
    `apps.blog.tasks.export_published_posts` catches nothing: `services` already
    holds the old reference.

!!! warning "A Django task is immutable"
    `mocker.patch.object(export_published_posts, "enqueue")` fails with
    `TypeError`: Django's `Task` is a frozen dataclass. Replace the whole task
    through the module path, as above.

!!! tip "Do not mock what Django already fakes"
    Email sent in tests already lands in `django.core.mail.outbox` (the test
    environment swaps the backend on its own), files have `InMemoryStorage`,
    cache has `LocMemCache`. They test more than a mock does and break less when
    the code changes.

**Pairs well with:** responses/respx (HTTP), time-machine (clock).

### 4. model_bakery — recipes and custom fields

!!! quote "📖 Official documentation"
    [model-bakery.readthedocs.io](https://model-bakery.readthedocs.io/en/latest/)

```bash
uv add --group dev model-bakery
```

`baker.make(Post)` is covered in [Testing in depth](../advanced/testing-advanced.md).
The next step is **recipes**: "published post" and "post with two approved
comments" become named pieces.

```python
# apps/blog/baker_recipes.py
from django.utils import timezone
from model_bakery.recipe import Recipe, foreign_key, related, seq

from apps.blog.models import Author, Comment, Post

author = Recipe(Author, display_name=seq("Author "))

published_post = Recipe(
    Post,
    title=seq("Published post "),
    author=foreign_key(author),
    status=Post.Status.PUBLISHED,
    published_at=timezone.now,
)

approved_comment = Recipe(Comment, is_approved=True, author_name="Reader")

discussed_post = published_post.extend(
    comments=related(approved_comment, approved_comment),
)
```

```python
# apps/blog/tests/test_recipes.py
import pytest
from model_bakery import baker

from apps.blog.models import Post


@pytest.mark.django_db
def test_discussed_post_has_two_approved_comments() -> None:
    """The recipe builds the post, its author and both comments."""
    post: Post = baker.make_recipe("blog.discussed_post")

    assert post.is_published
    assert post.comments.filter(is_approved=True).count() == 2


@pytest.mark.django_db
def test_sequence_gives_unique_titles() -> None:
    """``seq`` appends a counter, so batches never collide on unique fields."""
    posts: list[Post] = baker.make_recipe("blog.published_post", _quantity=3)

    assert len({post.title for post in posts}) == 3
```

The file must be called `baker_recipes.py` and sit at the app's root: that is
where `make_recipe("blog.<name>")` looks.

!!! warning "A custom field needs a generator"
    bakery picks the value by the field's **exact type**. A custom field (a
    `CPFField` inheriting from `CharField`, a `MoneyField`) is not recognised and
    `make` fails. Register a generator in the test settings:

    ```python
    # config/settings_test.py
    BAKER_CUSTOM_FIELDS_GEN: dict[str, str] = {
        "apps.core.fields.CPFField": "apps.core.testing.fake_cpf",
    }
    ```

    The value is the path to an argument-less function that returns a **valid**
    value (a tax ID with the right check digit, not 11 random digits).

!!! tip "`prepare` when you do not need the database"
    `baker.prepare_recipe(...)` builds the object without saving it. A pure
    method test (`__str__`, a property) runs faster and does not even need
    `django_db`.

**Pairs well with:** factory_boy (for the central models), pytest-django.

### 5. factory_boy + Faker — traits and many-to-many relations

!!! quote "📖 Official documentation"
    [factoryboy.readthedocs.io](https://factoryboy.readthedocs.io/en/stable/) ·
    [faker.readthedocs.io](https://faker.readthedocs.io/en/master/)

```bash
uv add --group dev factory-boy
```

Faker comes along as a dependency. Besides `SubFactory`, factory_boy has two
pieces bakery lacks: **traits** (a "mode" that switches several fields at once)
and **post_generation** (touching M2M after saving).

```python
# apps/blog/tests/factories.py
from typing import Any

import factory
from django.contrib.auth import get_user_model
from django.utils import timezone

from apps.blog.models import Author, Post, Tag


class UserFactory(factory.django.DjangoModelFactory):
    """Build a user whose username can never collide."""

    class Meta:
        model = get_user_model()
        skip_postgeneration_save = True

    username = factory.Sequence(lambda n: f"user{n:04d}")
    email = factory.LazyAttribute(lambda user: f"{user.username}@example.com")


class AuthorFactory(factory.django.DjangoModelFactory):
    """Build an author with a realistic Brazilian name."""

    class Meta:
        model = Author

    user = factory.SubFactory(UserFactory)
    display_name = factory.Faker("name", locale="pt_BR")


class TagFactory(factory.django.DjangoModelFactory):
    """Build a tag, reusing the row when the name already exists."""

    class Meta:
        model = Tag
        django_get_or_create = ("name",)

    name = factory.Sequence(lambda n: f"tag-{n}")


class PostFactory(factory.django.DjangoModelFactory):
    """Build a draft post; ``published=True`` switches on the publish trait."""

    class Meta:
        model = Post
        skip_postgeneration_save = True

    title = factory.Faker("sentence", nb_words=5, locale="pt_BR")
    body = factory.Faker("paragraph", locale="pt_BR")
    author = factory.SubFactory(AuthorFactory)

    class Params:
        published = factory.Trait(
            status=Post.Status.PUBLISHED,
            published_at=factory.LazyFunction(timezone.now),
        )

    @factory.post_generation
    def tags(self, create: bool, extracted: list[str] | None, **kwargs: Any) -> None:
        """Attach tags by name: ``PostFactory(tags=["django", "orm"])``.

        Args:
            create: ``False`` for ``build()``, which cannot touch an M2M.
            extracted: The tag names passed to the factory, if any.
            **kwargs: Unused ``tags__*`` overrides, required by factory_boy.
        """
        if create and extracted:
            self.tags.set([TagFactory(name=name) for name in extracted])
```

```python
# apps/blog/tests/test_factories.py
import pytest

from apps.blog.models import Tag
from apps.blog.tests.factories import PostFactory


@pytest.mark.django_db
def test_trait_and_tags() -> None:
    """One keyword publishes the post; tags are shared by name."""
    live = PostFactory(published=True, tags=["django", "orm"])
    draft = PostFactory(tags=["django"])

    assert live.is_published
    assert not draft.is_published
    assert set(live.tags.values_list("name", flat=True)) == {"django", "orm"}
    assert Tag.objects.filter(name="django").count() == 1


def test_build_does_not_touch_the_database() -> None:
    """``build`` returns an unsaved instance, no ``django_db`` needed."""
    assert PostFactory.build().pk is None
```

!!! warning "Faker on a unique field: use `Sequence`"
    `factory.Faker("user_name")` on a `unique=True` field works until the day
    Faker draws the same name twice and the suite fails with `IntegrityError`
    **every now and then**. A unique field uses `Sequence`; Faker is for what may
    repeat (display name, text).

!!! tip "bakery **and** factory_boy in the same project?"
    It happens, and it works, as long as each model has **one** owner. Rule of
    thumb: factory_boy for the central entities that have "modes" (published
    post, draft, with tags); bakery for the rest, where any valid value will do.
    Two factories for the same model drift apart within weeks.

!!! note "`skip_postgeneration_save`"
    Without it, factory_boy saves the object again after `post_generation` and
    warns that this behaviour will change. Since `tags.set()` already writes the
    relation, the second `save()` is wasted.

**Pairs well with:** model_bakery, pytest-django.

### 6. time-machine — the toy clock

!!! quote "📖 Official documentation"
    [time-machine.readthedocs.io](https://time-machine.readthedocs.io/en/latest/)

```bash
uv add --group dev time-machine
```

The rule: a reader may edit their comment for 15 minutes.

```python
# apps/blog/moderation.py
from datetime import timedelta

from django.utils import timezone

from apps.blog.models import Comment

EDIT_WINDOW: timedelta = timedelta(minutes=15)


def can_edit(comment: Comment) -> bool:
    """Tell whether a reader may still edit their comment.

    Args:
        comment: The comment being edited.

    Returns:
        ``True`` during the first 15 minutes after the comment was created.
    """
    return timezone.now() - comment.created_at <= EDIT_WINDOW
```

The test travels **from now**, to both sides of the boundary:

```python
# apps/blog/tests/test_moderation.py
from datetime import timedelta

import time_machine
from django.utils import timezone

from apps.blog.models import Comment, Post
from apps.blog.moderation import can_edit


def test_edit_window_closes_after_fifteen_minutes(published_post: Post) -> None:
    """Editable at minute 14, locked at minute 16."""
    comment = Comment.objects.create(
        post=published_post, author_name="Bia", email="bia@example.com", body="Hi"
    )
    with time_machine.travel(timezone.now() + timedelta(minutes=14), tick=False):
        assert can_edit(comment)
    with time_machine.travel(timezone.now() + timedelta(minutes=16), tick=False):
        assert not can_edit(comment)
```

!!! danger "The database clock does not travel"
    time-machine swaps **Python's** clock. Everything the **database** computes
    stays on real time: the `Now()` function, `db_default=Now()`,
    `CURRENT_TIMESTAMP` in raw SQL. A filter `created_at__gte=Now() - EDIT_WINDOW`
    does not see the trip. If the rule must be tested with frozen time, compute
    the instant in Python (`timezone.now() - EDIT_WINDOW`) and pass it to the
    query.

!!! tip "Migrating from freezegun"
    | freezegun | time-machine |
    | --- | --- |
    | `@freeze_time("2026-01-01")` | `@time_machine.travel(dt.datetime(2026, 1, 1, tzinfo=dt.UTC), tick=False)` |
    | `frozen.tick(delta)` | `traveller.shift(delta)` |
    | `freeze_time(..., tick=True)` | `time_machine.travel(...)` (it ticks by default) |

    Details and the `time_machine` fixture in
    [Testing in depth](../advanced/testing-advanced.md#alternative-time-machine).

**Pairs well with:** pytest-mock, factory_boy (`LazyFunction(timezone.now)`
honours the trip).

### 7. responses / respx — HTTP without a network

!!! quote "📖 Official documentation"
    [responses (PyPI)](https://pypi.org/project/responses/) ·
    [lundberg.github.io/respx](https://lundberg.github.io/respx/)

```bash
uv add --group dev responses respx
```

`responses` intercepts `requests`; `respx`, `httpx`. The code tells a partner
site when a post goes live:

```python
# apps/blog/webhooks.py
import requests
from django.conf import settings

from apps.blog.models import Post

TIMEOUT_SECONDS: float = 5.0


def announce(post: Post) -> bool:
    """Tell the partner site that a post went live.

    Args:
        post: The post just published.

    Returns:
        ``True`` when the partner accepted the announcement.
    """
    response = requests.post(
        settings.BLOG_WEBHOOK_URL,
        json={"slug": post.slug, "title": post.title},
        timeout=TIMEOUT_SECONDS,
    )
    return response.status_code == 202
```

A strict fixture and a **matcher** that checks the body sent, not only the URL:

```python
# apps/blog/tests/test_webhooks.py
from collections.abc import Iterator

import httpx
import pytest
import responses
import respx
from django.conf import settings
from responses import matchers

from apps.blog.models import Post
from apps.blog.webhooks import announce


@pytest.fixture
def mocked_http() -> Iterator[responses.RequestsMock]:
    """Fail the test if a mocked URL is never called, or an unknown one is.

    Yields:
        The active ``RequestsMock`` registry.
    """
    with responses.RequestsMock(assert_all_requests_are_fired=True) as mock:
        yield mock


def test_announce_sends_slug_and_title(
    mocked_http: responses.RequestsMock, published_post: Post
) -> None:
    """The partner receives exactly the slug and the title."""
    mocked_http.post(
        settings.BLOG_WEBHOOK_URL,
        status=202,
        match=[
            matchers.json_params_matcher(
                {"slug": published_post.slug, "title": published_post.title}
            )
        ],
    )

    assert announce(published_post)


def test_httpx_with_respx(respx_mock: respx.MockRouter) -> None:
    """``respx_mock`` is the pytest fixture respx installs for ``httpx``."""
    respx_mock.get("https://api.invalid/ping").respond(200, json={"ok": True})

    assert httpx.get("https://api.invalid/ping").json() == {"ok": True}
```

!!! tip "A matcher catches the bug the URL does not"
    A mock that only checks the URL passes even if the code sends the wrong JSON.
    `json_params_matcher` (or `matchers.query_param_matcher` for GET) makes the
    test fail when the **content** changes.

!!! warning "The safety net is the settings"
    The mock protects the test that remembered to mock. The `.invalid`
    `BLOG_WEBHOOK_URL` from recipe 1 protects **all the others**: a forgotten
    call fails with a DNS error instead of reaching the partner.

**Pairs well with:** pytest-django (test settings),
[External APIs](../referencia/external-apis.md).

### 8. django-debug-toolbar — only when you ask for it

!!! quote "📖 Official documentation"
    [django-debug-toolbar.readthedocs.io](https://django-debug-toolbar.readthedocs.io/en/latest/)

```bash
uv add --group dev django-debug-toolbar
```

The toolbar shows each page's queries, timing and templates
([Related libs](../libs/afins.md) introduces it). The care is in **how you turn
it on**: with `DEBUG` **and** an explicit flag, so it does not weigh on every
request of every developer nor, by accident, reach production. At the end of
`config/settings.py`:

```python
# config/settings.py
def _flag(name: str) -> bool:
    """Read an on/off environment variable that only works with DEBUG on.

    Args:
        name: The environment variable name.

    Returns:
        ``True`` only when the variable is ``"true"`` and ``DEBUG`` is on.
    """
    return DEBUG and os.environ.get(name, "false").lower() == "true"


if _flag("DJANGO_DEBUG_TOOLBAR"):
    INSTALLED_APPS += ["debug_toolbar"]
    MIDDLEWARE.insert(0, "debug_toolbar.middleware.DebugToolbarMiddleware")
    INTERNAL_IPS: list[str] = ["127.0.0.1"]
```

And the URLs come in only when the app is installed:

```python
# config/urls.py
from django.conf import settings
from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import URLPattern, URLResolver, include, path

urlpatterns: list[URLPattern | URLResolver] = [
    path("admin/", admin.site.urls),
    path("login/", auth_views.LoginView.as_view(), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("api/", include("apps.blog.api.urls", namespace="blog-api")),
    path("", include("apps.blog.urls", namespace="blog")),
]

if "debug_toolbar" in settings.INSTALLED_APPS:
    from debug_toolbar.toolbar import debug_toolbar_urls

    urlpatterns += debug_toolbar_urls()
```

Turn it on with `DJANGO_DEBUG_TOOLBAR=true make run`.

!!! danger "Never in production"
    The toolbar shows SQL, settings and headers to anyone matching
    `INTERNAL_IPS`. The double gate (`DEBUG` **and** flag) and the package in the
    `dev` group (which the production image does not install) guarantee it does
    not exist there.

!!! warning "Not showing up in Docker?"
    Inside the container, the request arrives from the Docker network gateway's
    IP, not from `127.0.0.1`, and the toolbar hides. The toolbar ships a
    Docker-aware check; turn it on inside the same `if`:
    `DEBUG_TOOLBAR_CONFIG = {"SHOW_TOOLBAR_CALLBACK":
    "debug_toolbar.middleware.show_toolbar_with_docker"}`.

!!! note "What about tests?"
    The toolbar detects it is running under pytest and stays off. Even so, the
    test settings from recipe 1 remove it from `INSTALLED_APPS`: the suite should
    not depend on which flag is in the `.env` of whoever runs it.

**Pairs well with:** django-silk, [Performance](../referencia/performance.md).

### 9. django-silk — the request history

!!! quote "📖 Official documentation"
    [github.com/jazzband/django-silk](https://github.com/jazzband/django-silk)

```bash
uv add --group dev django-silk
```

The toolbar shows **the page you are looking at**. silk **records** every
request (including API ones, which have no HTML for the toolbar) and lets you
compare later at `/silk/`. Same flag pattern, right below the toolbar:

```python
# config/settings.py
if _flag("DJANGO_SILK"):
    INSTALLED_APPS += ["silk"]
    MIDDLEWARE.append("silk.middleware.SilkyMiddleware")
    SILKY_PYTHON_PROFILER: bool = False
    SILKY_MAX_RECORDED_REQUESTS: int = 2_000
    SILKY_MAX_RECORDED_REQUESTS_CHECK_PERCENT: int = 10
    SILKY_AUTHENTICATION: bool = True
    SILKY_AUTHORISATION: bool = True
```

```python
# config/urls.py
if "silk" in settings.INSTALLED_APPS:
    urlpatterns += [path("silk/", include("silk.urls", namespace="silk"))]
```

```bash
DJANGO_SILK=true uv run python example/manage.py migrate
DJANGO_SILK=true make run
```

!!! warning "Careful with `@silk_profile` in app code"
    silk offers a decorator, `@silk_profile(name=...)`, to measure a function
    inside the request. But the `import silk` in `exports.py` turns silk into a
    **production** dependency: an image that does not install the `dev` group
    breaks on import. To measure a function, use pyinstrument (recipe 10), which
    runs from outside the code.

!!! warning "silk has a cost, and it grows"
    Each request becomes rows in the database (SQL, headers, body). Hence:
    `SILKY_MAX_RECORDED_REQUESTS` caps the history (cleanup runs on 10% of
    requests, via `..._CHECK_PERCENT`) and `SILKY_PYTHON_PROFILER` stays **off**
    by default: when on, it profiles every request and makes everything visibly
    slower. Turn it on only while investigating.
    `python manage.py silk_clear_request_log` wipes the history.

!!! danger "silk records request bodies"
    A login form password, a token in a header: it all goes into silk's table.
    One more reason for it to exist only in dev, with
    `SILKY_AUTHENTICATION`/`SILKY_AUTHORISATION` on.

**Pairs well with:** django-debug-toolbar, pyinstrument,
[Observability](../referencia/observability.md).

### 10. pyinstrument — where Python spends its time

!!! quote "📖 Official documentation"
    [pyinstrument.readthedocs.io](https://pyinstrument.readthedocs.io/en/latest/)

```bash
uv add --group dev pyinstrument
```

The toolbar and silk answer "how many queries". When the problem is **Python**
(building a spreadsheet, rendering a PDF, serializing), pyinstrument shows the
call tree without the noise of a traditional profiler. A command that profiles
the export from the [xlsxwriter recipe](documents.md#3-xlsxwriter-large-formatted-exports):

```python
# apps/blog/management/commands/profile_export.py
from typing import Any

from django.core.management.base import BaseCommand
from pyinstrument import Profiler

from apps.blog.exports import export_posts_xlsx
from apps.blog.models import Post


class Command(BaseCommand):
    """Profile the published-posts export and print where the time goes."""

    help = "Profile the xlsx export of published posts."

    def handle(self, *args: Any, **options: Any) -> None:
        """Run the export under pyinstrument and print the call tree.

        Args:
            *args: Unused positional arguments.
            **options: Unused command options.
        """
        with Profiler(interval=0.001) as profiler:
            export_posts_xlsx(Post.objects.published())
        self.stdout.write(profiler.output_text(unicode=True, color=False))
```

```text
0.008 Command.handle  apps/blog/management/commands/profile_export.py:16
└─ 0.008 export_posts_xlsx  apps/blog/exports.py:38
   ├─ 0.004 Workbook.close  xlsxwriter/workbook.py:516
   │     [17 frames hidden]  xlsxwriter, <built-in>, zipfile
   ├─ 0.002 PostQuerySet._iterator  django/db/models/query.py:58
```

To profile a request, pyinstrument's middleware answers with an HTML report
when the URL has `?profile`:

```python
# config/settings.py
if _flag("DJANGO_PYINSTRUMENT"):
    MIDDLEWARE.append("pyinstrument.middleware.ProfilerMiddleware")
```

!!! tip "Profile with real data"
    With 3 posts, everything is fast. Run `make seed` (or a script with
    `baker.make(..., _quantity=50_000)`) first: the bottleneck only shows up at
    volume.

**Pairs well with:** django-silk, [Performance](../referencia/performance.md).

### 11. django-extensions — the command pocketknife

!!! quote "📖 Official documentation"
    [django-extensions.readthedocs.io](https://django-extensions.readthedocs.io/en/latest/)

```bash
uv add --group dev django-extensions
```

Same pattern: `if _flag("DJANGO_EXTENSIONS"): INSTALLED_APPS += ["django_extensions"]`.
The commands that pay the rent:

| Command | What it does |
| --- | --- |
| `manage.py shell_plus` | A shell with every model already imported |
| `manage.py shell_plus --print-sql` | Shows the SQL of each queryset evaluated in the shell |
| `manage.py show_urls --format aligned` | Lists every URL, view and name, aligned |
| `manage.py graph_models blog -o blog.png` | Model diagram (needs `pydot`) |
| `manage.py runserver_plus` | Runserver with an in-browser debugger (needs `Werkzeug`) |

!!! warning "Use the commands, not the fields"
    django-extensions also ships fields and models (`AutoSlugField`,
    `TimeStampedModel`). Use one of them and **every migration** starts importing
    `django_extensions`: the library becomes a production dependency forever,
    even if all you wanted was `shell_plus`. For timestamps and slugs, an
    abstract base of your own does the job (see [Shared
    code](../tutorial/shared-code.md)).

**Pairs well with:** pyinstrument, [Management commands](../referencia/management-commands.md).

### 12. pipdeptree — who pulled in this dependency?

!!! quote "📖 Official documentation"
    [pipdeptree (PyPI)](https://pypi.org/project/pipdeptree/)

```bash
uv add --group dev pipdeptree
uv run pipdeptree --reverse --packages pillow
```

```text
pillow==13.0.0
├── reportlab==5.1.3 [requires: pillow>=13.0.0]
└── weasyprint==70.0 [requires: pillow>=9.1.0]
```

`--reverse` flips the tree: instead of "what WeasyPrint uses", it shows "who
depends on Pillow". It is the right question before removing or upgrading
something.

| Command | When |
| --- | --- |
| `pipdeptree --reverse --packages X` | "Can I remove X?" |
| `pipdeptree --warn fail` | In CI: fails on conflicting dependencies |
| `pipdeptree --depth 1` | Only each package's direct dependencies |

!!! tip "With uv, it is built in"
    `uv tree --invert --package pillow` answers the same question without
    installing anything. pipdeptree is still useful in environments that do not
    use uv (an old image, plain `pip`).

**Pairs well with:** [Lint and good practices](../sobre/lint.md).

### 13. ruff — Django's `DJ` rules

!!! quote "📖 Official documentation"
    [docs.astral.sh/ruff — flake8-django (DJ)](https://docs.astral.sh/ruff/rules/#flake8-django-dj)

ruff's configuration is in [Lint and good practices](../sobre/lint.md). What is
missing is turning on the group that knows Django:

```toml
# pyproject.toml
[tool.ruff.lint]
select = ["E", "W", "F", "I", "B", "C4", "UP", "N", "SIM", "RUF", "ANN", "DJ"]
```

On a file with the classic code review mistakes:

```python
# apps/blog/newsletter.py
from django import forms
from django.db import models


class Newsletter(models.Model):
    """A newsletter issue sent to the blog subscribers."""

    subject = models.CharField(max_length=200, null=True)

    def send(self) -> None:
        """Send the issue."""

    class Meta:
        ordering = ["-id"]


class NewsletterForm(forms.ModelForm):
    """Form for a newsletter issue."""

    class Meta:
        model = Newsletter
        fields = "__all__"
```

```text
apps/blog/newsletter.py:5:7: DJ008 Model does not define `__str__` method
apps/blog/newsletter.py:8:15: DJ001 Avoid using `null=True` on string-based fields such as `CharField`
apps/blog/newsletter.py:13:5: DJ012 Order of model's inner classes, methods, and fields does not follow the Django Style Guide: `Meta` class should come before custom method
apps/blog/newsletter.py:22:9: DJ007 Do not use `__all__` with `ModelForm`, use `fields` instead
```

| Rule | Why |
| --- | --- |
| `DJ001` | A `CharField` with `null=True` has **two** "empties" (`None` and `""`) |
| `DJ007` | `fields = "__all__"` exposes in the form any new field someone adds |
| `DJ008` | Without `__str__`, the admin and logs show `Newsletter object (1)` |
| `DJ012` | Standard model order: fields, `Meta`, `__str__`, methods |

!!! tip "One ruff instead of three"
    Older projects run isort + black + flake8, each with its own version and
    config. ruff does all three (`I`, `ruff format`, `E`/`F`/`W`) much faster, in
    a single `pyproject.toml` block.

**Pairs well with:** pre-commit, import-linter.

### 14. import-linter — boundaries ruff cannot see

!!! quote "📖 Official documentation"
    [import-linter.readthedocs.io](https://import-linter.readthedocs.io/en/stable/)

The tutorial already locks the boundaries between apps in
[Shared code, step 6](../tutorial/shared-code.md#step-6-lock-the-boundary-with-import-linter).
One more recipe, tying this page to the [Documents](documents.md) one: **models
and forms do not import heavy libraries**. Building spreadsheets and PDFs is the
job of dedicated modules (`exports.py`, `pdf.py`); if a `models.py` imports
pandas, every process that loads the models pays for the import.

```toml
# pyproject.toml
[tool.importlinter]
root_packages = ["apps"]
include_external_packages = true

[[tool.importlinter.contracts]]
name = "models and forms stay light"
type = "forbidden"
source_modules = ["apps.blog.models", "apps.blog.forms"]
forbidden_modules = ["pandas", "openpyxl", "xlsxwriter", "weasyprint", "reportlab", "pyhanko"]
```

```bash
make imports
```

```text
models and forms stay light
---------------------------

apps.blog.forms is not allowed to import pandas:

-   apps.blog.forms -> pandas (l.37)
```

!!! warning "Forbidding an outside package needs `include_external_packages`"
    Without `include_external_packages = true`, import-linter only sees the
    packages in `root_packages` and rejects the contract with a configuration
    error. And only the **root package** counts (`pandas`, not `pandas.io`).

**Pairs well with:** pre-commit, [Shared code](../tutorial/shared-code.md).

### 15. pre-commit — the door checklist

!!! quote "📖 Official documentation"
    [pre-commit.com](https://pre-commit.com/)

The basics (installing, pinned `rev:`, `--no-verify`) are in
[CI/CD](../sobre/ci-cd.md). The recipe here brings together everything on this
page: ruff on every commit, import-linter on every commit, and the parallel suite
only on **push**, which happens less often.

```bash
uv add --group dev pre-commit
uv run pre-commit install
```

```yaml
# .pre-commit-config.yaml
default_install_hook_types: [pre-commit, pre-push]
repos:
  - repo: https://github.com/astral-sh/ruff-pre-commit
    rev: v0.15.0
    hooks:
      - id: ruff-check
        args: [--fix]
      - id: ruff-format

  - repo: local
    hooks:
      - id: import-linter
        name: import-linter
        entry: uv run lint-imports
        language: system
        pass_filenames: false
        types: [python]
      - id: pytest
        name: pytest (fast)
        entry: uv run pytest -q -x -n auto
        language: system
        pass_filenames: false
        stages: [pre-push]
```

!!! tip "`repo: local` uses your environment"
    `language: system` hooks run with what `uv` already installed, at the same
    version CI uses. `pass_filenames: false` because import-linter and pytest look
    at the whole project, not at the committed files.

!!! warning "`default_install_hook_types`"
    Without that line, `pre-commit install` only installs the `pre-commit` hook,
    and the `pre-push` stage never runs. With it, one `install` covers both.

**Pairs well with:** ruff, import-linter, pytest-xdist, [CI/CD](../sobre/ci-cd.md).

## Recap

- **Test settings** pin everything `.env` could change: fast hasher, in-memory
  storage and cache, immediate tasks, integrations pointing at `.invalid`, debug
  tools out.
- A `transaction=True` test wipes seeded data: re-seed in an `autouse` fixture.
  `--reuse-db` is opt-in, with `--create-db` as the reset button.
- **xdist** separates databases per process; what breaks is whatever is shared
  outside it.
- **pytest-mock**: patch where the name is used; Django's `Task` is immutable.
- **bakery** with recipes and a generator for custom fields; **factory_boy** with
  traits, `post_generation` and `Sequence` on unique fields.
- **time-machine** does not touch the database clock.
- **responses/respx** in strict mode with a content matcher.
- **toolbar, silk, pyinstrument, extensions**: only with `DEBUG` **and** a flag,
  in the `dev` group. silk has a cost; extensions only for its commands.
- **pipdeptree --reverse** (or `uv tree --invert`), **ruff `DJ`**,
  **import-linter** with external packages and **pre-commit** with a push hook.

Back to [Recipes](index.md).
