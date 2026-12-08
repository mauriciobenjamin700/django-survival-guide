# Background and real time: Celery, Channels and Redis

The [Celery](../libs/celery.md) and [Channels](../libs/channels.md) pages teach
the basics of each library. This page is the next step: **recipes** taken from
Django systems in production, with the details that only show up after the
first incident — a task running twice, a duplicated schedule, a cache that
vanishes, a stuck worker.

!!! quote "Think like a child 🧒"
    Picture a **bakery**. The counter (the request) cannot stop to bake bread:
    it writes the order on a **slip of paper** (the queue) and goes back to
    serving. In the back, the **bakers** (workers) pick up the slips and bake.
    The **wall clock** (the beat) reminds everyone of the morning batches. And
    the **door bell** (the WebSocket) tells the customer the moment the bread
    comes out of the oven.

## Use case

The blog of the `example/` project (with `Post`, `Author`, `Tag` and
`Comment`) has grown. Now the editor wants to:

- **email the author** when a comment is approved, without slowing down the
  admin;
- **delete every night** the comments nobody approved in 30 days;
- **see the queues** and know whether a worker stopped;
- show approved comments **right away**, without the reader reloading the
  page;
- have a **cache** that behaves the same in every process.

Each item becomes a recipe below.

## Recipes

### 1. celery — move slow work out of the request

!!! quote "📖 Official documentation"
    - [Celery — Tasks](https://docs.celeryq.dev/en/stable/userguide/tasks.html)
    - [Celery — Routing](https://docs.celeryq.dev/en/stable/userguide/routing.html)

```bash
uv add celery redis
```

`config/celery.py` and `config/__init__.py` are the same as on the
[Celery](../libs/celery.md) page. What changes are the production settings:

```python
# config/settings.py
import os

from kombu import Queue

CELERY_BROKER_URL: str = os.environ.get(
    "CELERY_BROKER_URL", "redis://localhost:6379/0"
)
CELERY_TIMEZONE: str = "America/Sao_Paulo"
CELERY_TASK_IGNORE_RESULT: bool = True
CELERY_TASK_ACKS_LATE: bool = True
CELERY_TASK_REJECT_ON_WORKER_LOST: bool = True
CELERY_WORKER_PREFETCH_MULTIPLIER: int = 1
CELERY_TASK_SOFT_TIME_LIMIT: int = 240
CELERY_TASK_TIME_LIMIT: int = 300
CELERY_TASK_DEFAULT_QUEUE: str = "default"
CELERY_TASK_QUEUES: tuple[Queue, ...] = (Queue("default"), Queue("slow"))
CELERY_TASK_ROUTES: dict[str, dict[str, str]] = {
    "apps.blog.tasks.purge_stale_comments": {"queue": "slow"},
}
```

The task receives **the id**, never the object, and re-reads the database when
it runs:

```python
# apps/blog/tasks.py
import logging
import smtplib

from celery import shared_task
from django.core.cache import cache
from django.core.mail import send_mail

from apps.blog.models import Comment

logger: logging.Logger = logging.getLogger(__name__)

NOTIFIED_KEY_TTL: int = 60 * 60 * 24 * 7


@shared_task(
    autoretry_for=(smtplib.SMTPException, ConnectionError),
    retry_backoff=30,
    retry_backoff_max=60 * 30,
    retry_jitter=True,
    max_retries=5,
)
def notify_author_of_comment(comment_id: int) -> None:
    """Email the post author about a newly approved comment.

    The task is safe to run twice: the comment is re-read from the database
    (it may have been deleted or un-approved since it was enqueued), and a
    cache key marks the notification as sent so a redelivered message does not
    email the author again.

    Args:
        comment_id: Primary key of the approved comment.
    """
    comment = (
        Comment.objects.select_related("post__author__user")
        .filter(pk=comment_id, is_approved=True)
        .first()
    )
    if comment is None:
        logger.info("Comment %s is gone or not approved; skipping.", comment_id)
        return
    if not cache.add(f"comment-notified:{comment_id}", "1", NOTIFIED_KEY_TTL):
        return
    author_user = comment.post.author.user
    try:
        send_mail(
            subject=f"New comment on {comment.post.title}",
            message=comment.body,
            from_email=None,
            recipient_list=[author_user.email],
        )
    except Exception:
        cache.delete(f"comment-notified:{comment_id}")
        raise
```

And whoever enqueues it does so **after the commit**:

```python
# apps/blog/services.py
from functools import partial

from django.db import transaction

from apps.blog.models import Comment
from apps.blog.tasks import notify_author_of_comment


def approve_comment(comment: Comment) -> None:
    """Approve a comment and notify its post author once the change is saved.

    The task is enqueued with ``transaction.on_commit``: a worker that picks it
    up before the transaction commits would read the old row, or no row at all.

    Args:
        comment: The comment to approve.
    """
    with transaction.atomic():
        comment.is_approved = True
        comment.save(update_fields=["is_approved", "updated_at"])
        transaction.on_commit(partial(notify_author_of_comment.delay, comment.pk))
```

Each queue gets **its own worker**, sized for its work:

```bash
celery -A config worker -Q default -n default@%h --concurrency=4 \
  --prefetch-multiplier=1 --max-tasks-per-child=200 -E -l INFO
celery -A config worker -Q slow -n slow@%h --concurrency=2 \
  --prefetch-multiplier=1 --max-tasks-per-child=20 -E -l INFO
```

!!! danger "`.delay()` inside the transaction is a bug"
    Without `on_commit`, the worker may run **before** the commit and not find
    the comment, or find the old value. Worse: if the transaction rolls back,
    the task runs on something that never existed. In tests, use the
    `django_capture_on_commit_callbacks(execute=True)` fixture from
    `pytest-django`.

!!! warning "A `lambda` inside a loop captures the variable, not the value"
    `transaction.on_commit(lambda: task.delay(post.pk))` inside a `for`
    enqueues the **last** `post` N times. Use `partial(task.delay, post.pk)`
    (as above) or `lambda pk=post.pk: task.delay(pk)`.

!!! warning "`acks_late` requires an idempotent task"
    With `CELERY_TASK_ACKS_LATE`, the message only leaves the queue when the
    task **finishes**. If the worker dies halfway, another one picks it up
    again. That is good, but it only works if running twice gives the same
    result: re-read the database, filter by the expected state and mark what
    was already done (here, `cache.add`, which only writes when the key does
    **not** exist).

!!! tip "Retry only transient errors"
    `autoretry_for` lists what **goes away on its own** (network, SMTP down).
    A data error (`ValueError`, `DoesNotExist`) does not improve with a retry:
    let it fail and show up in the log. `retry_backoff` doubles the wait on
    each attempt and `retry_jitter` spreads the retries so they do not all hit
    at once.

!!! tip "One queue per kind of work"
    A single queue lets a 20-minute report hold back a 1-second email. Split
    by profile (`default`, `slow`, a queue with `--concurrency=1` for what
    cannot run in parallel) and use `--prefetch-multiplier=1` so a worker does
    not reserve tasks another one could take. `--max-tasks-per-child`
    recycles the process and contains memory leaks.

!!! warning "`autodiscover_tasks()` only reads `tasks.py`"
    A task in `apps/blog/jobs.py` is not registered: the worker receives the
    message and answers `Received unregistered task`. Keep tasks in
    `tasks.py` (or import the other modules from it).

!!! note "`soft_time_limit` before `time_limit`"
    The *soft* limit raises `SoftTimeLimitExceeded` inside the task: there is
    time to clean up and record the failure. The *hard* one, slightly larger,
    kills the process. Without either, a hanging HTTP call locks the worker
    forever.

Pairs with: [transactions](https://docs.djangoproject.com/en/6.0/topics/db/transactions/),
[Celery tests](../advanced/testing-advanced.md), recipe 6 (cache lock).

### 2. Broker and result backend — Redis or RabbitMQ?

!!! quote "📖 Official documentation"
    - [Celery — Backends and Brokers](https://docs.celeryq.dev/en/stable/getting-started/backends-and-brokers/index.html)

| | Redis | RabbitMQ |
| --- | --- | --- |
| Install | You already have it (cache, channels) | One more service |
| Delivery | Good; a message "comes back" after `visibility_timeout` | Real acks, durable queues |
| Priority | Emulated | Native (`x-max-priority`) |
| When | Small and medium projects | Many queues, high volume, priority |

=== "Redis"

    ```python
    # config/settings.py
    CELERY_BROKER_URL: str = "redis://localhost:6379/0"
    CELERY_BROKER_TRANSPORT_OPTIONS: dict[str, int] = {
        "visibility_timeout": 60 * 60 * 2
    }
    ```

=== "RabbitMQ"

    ```python
    # config/settings.py
    from kombu import Exchange, Queue

    CELERY_BROKER_URL: str = "amqp://blog:secret@localhost:5672/blog"
    CELERY_RESULT_BACKEND: str = "rpc://"
    CELERY_TASK_QUEUES: tuple[Queue, ...] = (
        Queue("default"),
        Queue(
            "slow",
            Exchange("slow"),
            routing_key="slow",
            queue_arguments={"x-max-priority": 5},
        ),
    )
    ```

```bash
uv add "celery[redis]"
```

With RabbitMQ, the `amqp://` transport already ships with Celery:
`uv add celery` is enough.

!!! danger "Redis + `acks_late`: a long task runs twice"
    On Redis, an unacknowledged message goes back to the queue after the
    `visibility_timeout` (default: 1 hour). A 90-minute task with `acks_late`
    is **delivered again** to another worker while the first one is still
    running. Keep `visibility_timeout` larger than your largest `time_limit`.

!!! warning "RabbitMQ has a clock too"
    RabbitMQ closes the channel of a consumer that holds a message longer than
    `consumer_timeout` (default: 30 minutes). A long task with `acks_late`
    needs a `time_limit` below that, or the timeout raised on the server.

The **result backend** is where Celery stores the tasks' return values. In
most projects, **nobody reads** them: hence `CELERY_TASK_IGNORE_RESULT = True`
in recipe 1. Turn it on only for the task that needs it
(`@shared_task(ignore_result=False)`).

!!! danger "Do not use SQLite as a result backend in production"
    `db+sqlite:///results.sqlite` looks handy, but SQLite locks the file on
    every write: with several workers you get `database is locked`. And in
    containers, each worker writes to **its own** file. Use Redis (`/3`, a
    database just for this), `rpc://` with RabbitMQ, or your PostgreSQL.

Pairs with: [Containers](../libs/containers.md) (Redis and RabbitMQ ready to
run).

### 3. Scheduling: `CELERY_BEAT_SCHEDULE` or django-celery-beat

!!! quote "📖 Official documentation"
    - [django-celery-beat](https://django-celery-beat.readthedocs.io/en/latest/)

A scheduled task is a **sweep**: it decides by itself what is already due.
Running it twice breaks nothing. It lives in the same `apps/blog/tasks.py`
(merge the imports):

```python
# apps/blog/tasks.py
from datetime import timedelta

from celery import shared_task
from django.utils import timezone

from apps.blog.models import Comment


@shared_task
def purge_stale_comments(days: int = 30) -> int:
    """Delete comments that stayed unapproved for longer than ``days``.

    The beat only sets the cadence; the cut-off is computed here from the
    current time. Running it twice in a row deletes nothing the second time.

    Args:
        days: Age, in days, after which an unapproved comment is removed.

    Returns:
        The number of comments deleted.
    """
    cutoff = timezone.now() - timedelta(days=days)
    deleted, _ = Comment.objects.filter(
        is_approved=False, created_at__lt=cutoff
    ).delete()
    return deleted
```

=== "In code (`CELERY_BEAT_SCHEDULE`)"

    ```python
    # config/settings.py
    from celery.schedules import crontab

    CELERY_BEAT_SCHEDULE: dict[str, dict[str, object]] = {
        "purge-stale-comments": {
            "task": "apps.blog.tasks.purge_stale_comments",
            "schedule": crontab(hour=3, minute=15),
        },
    }
    ```

    ```bash
    celery -A config beat -l INFO
    ```

=== "In the database (django-celery-beat)"

    ```bash
    uv add django-celery-beat
    ```

    ```python
    # config/settings.py
    INSTALLED_APPS: list[str] = [
        "django.contrib.admin",
        "django.contrib.auth",
        "django.contrib.contenttypes",
        "django.contrib.sessions",
        "django.contrib.messages",
        "django.contrib.staticfiles",
        "django_celery_beat",
        "apps.core",
        "apps.accounts",
        "apps.blog",
    ]
    ```

    ```bash
    uv run python manage.py migrate
    celery -A config beat -S django -l INFO
    ```

Which one? `CELERY_BEAT_SCHEDULE` lives in git and goes through review.
`django-celery-beat` lets someone **without a deploy** change the time or pause
a task from the admin. With the database scheduler (`-S django`), the
`CELERY_BEAT_SCHEDULE` entries are also copied into the database on startup.

!!! danger "One beat only"
    The beat is the clock: **two** beats fire everything twice. Run a
    container just for it, with a single replica, and never inside the worker
    with `-B` on more than one machine.

!!! tip "Spread the minutes"
    Everything at `00:00` becomes a spike. Use "odd" times
    (`minute="7,37"`, `hour=3, minute=15`) and put heavy tasks at
    different times.

Pairs with: recipe 1 (the `slow` queue for the sweep).

### 4. flower — see queues and workers

!!! quote "📖 Official documentation"
    - [Flower](https://flower.readthedocs.io/en/latest/)

```bash
uv add flower
celery -A config flower --address=127.0.0.1 --port=5555 \
  --basic-auth="$FLOWER_USER:$FLOWER_PASSWORD"
```

Open `http://127.0.0.1:5555`: live workers, tasks by state, run time, and
buttons to restart the pool or revoke a task.

!!! danger "An open Flower is an open control panel"
    Flower shows the tasks' **arguments** and can shut workers down. Always
    run it with `--basic-auth` (or behind a proxy with login) and never
    exposed straight to the internet.

!!! tip "`-E` on the workers"
    The workers in recipe 1 start with `-E`, which sends task events from
    boot. Without events, Flower sees the worker but not the tasks.

Pairs with: [Containers](../libs/containers.md) (a `flower` service in the
compose file).

### 5. channels + channels-redis + daphne — comments in real time

!!! quote "📖 Official documentation"
    - [Channels](https://channels.readthedocs.io/en/latest/)
    - [Channel layers](https://channels.readthedocs.io/en/latest/topics/channel_layers.html)
    - [daphne on PyPI](https://pypi.org/project/daphne/)

```bash
uv add "channels[daphne]" channels-redis
```

```python
# config/settings.py
INSTALLED_APPS: list[str] = [
    "daphne",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "apps.core",
    "apps.accounts",
    "apps.blog",
]

ASGI_APPLICATION: str = "config.asgi.application"

CHANNEL_LAYERS: dict[str, dict[str, object]] = {
    "default": {
        "BACKEND": "channels_redis.pubsub.RedisPubSubChannelLayer",
        "CONFIG": {"hosts": ["redis://localhost:6379/2"]},
    }
}
```

The consumer **authorizes in `connect`**: only those who can see the post
join the group.

```python
# apps/blog/consumers.py
from typing import Any

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer

from apps.blog.models import Post


def post_group(post_id: int) -> str:
    """Return the channel-layer group name for a post's live comments.

    Args:
        post_id: Primary key of the post.

    Returns:
        A group name made only of characters the channel layer accepts.
    """
    return f"post-comments-{post_id}"


@database_sync_to_async
def is_published(post_id: int) -> bool:
    """Return whether the post exists and is published.

    Args:
        post_id: Primary key of the post.

    Returns:
        ``True`` when readers are allowed to follow the post.
    """
    return Post.objects.published().filter(pk=post_id).exists()


class PostCommentsConsumer(AsyncJsonWebsocketConsumer):
    """Push newly approved comments of one post to connected readers."""

    async def connect(self) -> None:
        """Join the post's group, or refuse posts readers cannot see."""
        self.post_id: int = int(self.scope["url_route"]["kwargs"]["post_id"])
        if not await is_published(self.post_id):
            await self.close()
            return
        await self.channel_layer.group_add(
            post_group(self.post_id), self.channel_name
        )
        await self.accept()

    async def disconnect(self, code: int) -> None:
        """Leave the group when the socket closes.

        Args:
            code: The WebSocket close code.
        """
        await self.channel_layer.group_discard(
            post_group(self.post_id), self.channel_name
        )

    async def comment_approved(self, event: dict[str, Any]) -> None:
        """Forward a ``comment.approved`` group event to the browser.

        Args:
            event: The message sent with ``group_send``.
        """
        await self.send_json(event["comment"])
```

```python
# apps/blog/routing.py
from django.urls import path

from apps.blog.consumers import PostCommentsConsumer

websocket_urlpatterns = [
    path("ws/posts/<int:post_id>/comments/", PostCommentsConsumer.as_asgi()),
]
```

```python
# config/asgi.py
import os

from channels.auth import AuthMiddlewareStack
from channels.routing import ProtocolTypeRouter, URLRouter
from channels.security.websocket import AllowedHostsOriginValidator
from django.core.asgi import get_asgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

django_asgi_app = get_asgi_application()

from apps.blog.routing import websocket_urlpatterns  # noqa: E402

application = ProtocolTypeRouter(
    {
        "http": django_asgi_app,
        "websocket": AllowedHostsOriginValidator(
            AuthMiddlewareStack(URLRouter(websocket_urlpatterns))
        ),
    }
)
```

Whoever **publishes** to the group is a task, also in `apps/blog/tasks.py`. In
recipe 1's `approve_comment`, add a second line:
`transaction.on_commit(partial(broadcast_comment.delay, comment.pk))`.

```python
# apps/blog/tasks.py
from asgiref.sync import async_to_sync
from celery import shared_task
from channels.layers import get_channel_layer

from apps.blog.consumers import post_group
from apps.blog.models import Comment


@shared_task
def broadcast_comment(comment_id: int) -> None:
    """Send an approved comment to everyone following its post.

    Only public fields go out: the commenter's email never leaves the server.

    Args:
        comment_id: Primary key of the approved comment.
    """
    comment = Comment.objects.filter(pk=comment_id, is_approved=True).first()
    if comment is None:
        return
    layer = get_channel_layer()
    async_to_sync(layer.group_send)(
        post_group(comment.post_id),
        {
            "type": "comment.approved",
            "comment": {
                "id": comment.pk,
                "author_name": comment.author_name,
                "body": comment.body,
            },
        },
    )
```

In production, HTTP can stay on gunicorn (WSGI) and only `/ws/` goes to
daphne:

```bash
daphne -b 127.0.0.1 -p 8001 config.asgi:application
```

!!! warning "`get_asgi_application()` before importing the routing"
    The routing imports consumers, which import models. If it comes before
    `get_asgi_application()`, Django has not loaded the apps yet and you get
    `AppRegistryNotReady`. That is why the import sits in the middle of the
    file, with `# noqa: E402`.

!!! warning "A channel layer is not a queue"
    `group_send` delivers to whoever is connected **right now**. Whoever
    arrives later gets nothing. Durable data lives in the database; the
    WebSocket only **notifies**. On reconnect, the browser fetches what it
    missed through the API.

!!! tip "`RedisPubSubChannelLayer` or `RedisChannelLayer`?"
    The pub/sub one is newer and lighter, and fits the "notify groups"
    pattern. The classic `RedisChannelLayer` has per-channel `capacity` and
    `expiry`, useful when you send messages to a specific channel and need to
    cap the backlog.

!!! note "Only the server talks?"
    If the browser only **receives**, [SSE](../libs/sse.md) does the job
    without ASGI, a channel layer or a consumer.

Pairs with: [Channels](../libs/channels.md),
[sync × async](../advanced/sync-vs-async.md),
[Channels tests](../advanced/testing-advanced.md).

### 6. Cache on Redis: native or django-redis

!!! quote "📖 Official documentation"
    - [Django — cache framework](https://docs.djangoproject.com/en/6.0/topics/cache/)
    - [django-redis on PyPI](https://pypi.org/project/django-redis/)

=== "Native (Django 4.0+)"

    ```bash
    uv add redis
    ```

    ```python
    # config/settings.py
    CACHES: dict[str, dict[str, object]] = {
        "default": {
            "BACKEND": "django.core.cache.backends.redis.RedisCache",
            "LOCATION": "redis://localhost:6379/1",
            "TIMEOUT": 300,
        }
    }
    ```

=== "django-redis"

    ```bash
    uv add django-redis
    ```

    ```python
    # config/settings.py
    CACHES: dict[str, dict[str, object]] = {
        "default": {
            "BACKEND": "django_redis.cache.RedisCache",
            "LOCATION": "redis://localhost:6379/1",
            "OPTIONS": {"CLIENT_CLASS": "django_redis.client.DefaultClient"},
        }
    }
    ```

Start with the **native** one. Switch to `django-redis` when you use what only
it has: `cache.delete_pattern("post:*")`, `cache.lock(...)`, compression.

A simple lock that works with both uses `cache.add` (it only writes when the
key does not exist):

```python
# apps/blog/locks.py
from collections.abc import Iterator
from contextlib import contextmanager

from django.core.cache import cache


@contextmanager
def single_flight(key: str, timeout: int) -> Iterator[bool]:
    """Let only one worker at a time run the guarded block.

    ``cache.add`` is atomic in Redis, so exactly one caller gets ``True``.
    The timeout releases the lock even if the holder dies without cleaning up.

    Args:
        key: Lock name, e.g. ``"purge-stale-comments"``.
        timeout: Seconds after which the lock expires on its own.

    Yields:
        ``True`` when this caller holds the lock, ``False`` otherwise.
    """
    acquired = cache.add(f"lock:{key}", "1", timeout)
    try:
        yield acquired
    finally:
        if acquired:
            cache.delete(f"lock:{key}")
```

!!! danger "`LocMemCache` with several processes"
    The default cache lives **inside each process**. With 4 gunicorn workers,
    there are 4 different caches: the same request gets different answers
    depending on the process, and the lock above protects nothing. In
    production, a shared cache means Redis (or Memcached).

!!! tip "One Redis database per role"
    `/0` broker, `/1` cache, `/2` channel layer, `/3` results. That way a
    `cache.clear()` does not wipe the Celery queue.

!!! danger "Redis does not go on the internet"
    Redis without a password and with `--protected-mode no` on `0.0.0.0` is
    broken into within minutes. Keep it on the containers' internal network
    and, outside it, behind a password (`redis://:password@host:6379/1`).

Pairs with: [Cache reference](../referencia/cache.md).

### 7. `django.tasks` — Django 6.0's native queue

!!! quote "📖 Official documentation"
    - [Django — Tasks framework](https://docs.djangoproject.com/en/6.0/topics/tasks/)

Django 6.0 brought a **standard API** for tasks: the `@task` decorator and the
`.enqueue()` method. Nothing to install:

```python
# config/settings.py
TASKS: dict[str, dict[str, str]] = {
    "default": {"BACKEND": "django.tasks.backends.immediate.ImmediateBackend"}
}
```

```python
# apps/blog/native_tasks.py
from django.tasks import task

from apps.blog.models import Post


@task
def count_published_posts() -> int:
    """Count the published posts.

    Returns:
        How many posts are currently published.
    """
    return Post.objects.published().count()
```

```python
# apps/blog/report.py
from django.tasks import TaskResult

from apps.blog.native_tasks import count_published_posts


def enqueue_count() -> TaskResult:
    """Enqueue the count task on the configured backend.

    Returns:
        The task result handle; with ``ImmediateBackend`` it already holds
        the return value.
    """
    return count_published_posts.enqueue()
```

!!! warning "The built-in backends are not for production"
    `ImmediateBackend` runs the task **right away**, inside the request;
    `DummyBackend` only stores it. There is no worker, retry or schedule. To
    run tasks for real you need a third-party backend. For a serious queue
    today, use Celery. The upside of `@task` is that it is a Django API:
    switching backends later does not change the tasks' code.

## Recap

- **Celery**: pass ids, re-read the database, enqueue with `on_commit`, make
  tasks idempotent and use `acks_late` + retries only for transient errors.
- **Queues per profile** with `--prefetch-multiplier=1` and time limits.
- **Broker**: Redis to start; RabbitMQ for volume and priority. Watch
  `visibility_timeout` and `consumer_timeout`. Result backend off by default,
  and never SQLite.
- **Beat**: only one. `CELERY_BEAT_SCHEDULE` in code, `django-celery-beat` to
  change it from the admin. A scheduled task is an idempotent sweep.
- **Flower** with a password, never public.
- **Channels**: authorize in `connect`, publish via `group_send` from a task,
  and remember the channel layer stores nothing.
- **Cache**: native `RedisCache` first, one Redis database per role, never
  `LocMemCache` with several processes.
- **`django.tasks`**: a promising native API; production still needs an
  external backend.

Back to [Recipes](index.md).
