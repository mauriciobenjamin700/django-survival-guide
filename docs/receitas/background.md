# Background e tempo real: Celery, Channels e Redis

As páginas de [Celery](../libs/celery.md) e [Channels](../libs/channels.md)
ensinam o básico de cada lib. Esta página é o passo seguinte: **receitas** que
saíram de sistemas Django em produção, com os detalhes que só aparecem depois
do primeiro incidente — tarefa rodando duas vezes, agenda duplicada, cache que
some, worker travado.

!!! quote "Pensa como criança 🧒"
    Imagina uma **padaria**. O balcão (o request) não pode parar para assar
    pão: ele anota o pedido num **papelzinho** (a fila) e volta a atender.
    Lá atrás, os **padeiros** (workers) pegam os papéis e assam. O **relógio da
    parede** (o beat) lembra das fornadas de toda manhã. E o **sininho** da
    porta (o WebSocket) avisa o cliente na hora que o pão sai do forno.

## Caso de uso

O blog do projeto `example/` (com `Post`, `Author`, `Tag` e `Comment`) cresceu.
Agora o editor quer:

- **avisar o autor por e-mail** quando um comentário for aprovado, sem deixar o
  admin lento;
- **apagar toda madrugada** os comentários que ninguém aprovou em 30 dias;
- **ver as filas** e saber se algum worker parou;
- mostrar os comentários aprovados **na hora**, sem o leitor recarregar a
  página;
- um **cache** que funcione igual em todos os processos.

Cada item vira uma receita abaixo.

## Receitas

### 1. celery — tirar trabalho lento do request

!!! quote "📖 Documentação oficial"
    - [Celery — Tasks](https://docs.celeryq.dev/en/stable/userguide/tasks.html)
    - [Celery — Routing](https://docs.celeryq.dev/en/stable/userguide/routing.html)

```bash
uv add celery redis
```

O `config/celery.py` e o `config/__init__.py` são os mesmos da página de
[Celery](../libs/celery.md). O que muda são os settings de produção:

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

A tarefa recebe **o id**, nunca o objeto, e relê o banco quando roda:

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

E quem enfileira faz isso **depois do commit**:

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

Cada fila ganha o **próprio worker**, com o tamanho certo:

```bash
celery -A config worker -Q default -n default@%h --concurrency=4 \
  --prefetch-multiplier=1 --max-tasks-per-child=200 -E -l INFO
celery -A config worker -Q slow -n slow@%h --concurrency=2 \
  --prefetch-multiplier=1 --max-tasks-per-child=20 -E -l INFO
```

!!! danger "`.delay()` dentro da transação é bug"
    Sem `on_commit`, o worker pode rodar **antes** do commit e não achar o
    comentário, ou achar o valor antigo. Pior: se a transação der rollback, a
    tarefa roda sobre algo que nunca existiu. Em teste, use a fixture
    `django_capture_on_commit_callbacks(execute=True)` do `pytest-django`.

!!! warning "`lambda` dentro de laço captura a variável, não o valor"
    `transaction.on_commit(lambda: task.delay(post.pk))` num `for` enfileira o
    **último** `post` N vezes. Use `partial(task.delay, post.pk)` (como acima)
    ou `lambda pk=post.pk: task.delay(pk)`.

!!! warning "`acks_late` pede tarefa idempotente"
    Com `CELERY_TASK_ACKS_LATE`, a mensagem só sai da fila quando a tarefa
    **termina**. Se o worker morrer no meio, outra pega de novo. Isso é bom,
    mas só funciona se rodar duas vezes der o mesmo resultado: releia o banco,
    filtre pelo estado esperado e marque o que já foi feito (aqui, o
    `cache.add`, que só grava se a chave **não** existe).

!!! tip "Retry só para erro passageiro"
    `autoretry_for` lista o que **passa sozinho** (rede, SMTP fora do ar). Erro
    de dado (`ValueError`, `DoesNotExist`) não melhora com retry: deixe falhar
    e aparecer no log. `retry_backoff` dobra a espera a cada tentativa e
    `retry_jitter` espalha os retries para não baterem todos juntos.

!!! tip "Fila por tipo de trabalho"
    Uma fila só deixa um relatório de 20 minutos segurar o e-mail de 1
    segundo. Separe por perfil (`default`, `slow`, uma fila com
    `--concurrency=1` para o que não pode rodar em paralelo) e use
    `--prefetch-multiplier=1` para o worker não reservar tarefas que outro
    poderia pegar. `--max-tasks-per-child` recicla o processo e segura
    vazamento de memória.

!!! warning "O `autodiscover_tasks()` só lê `tasks.py`"
    Uma tarefa em `apps/blog/jobs.py` não é registrada: o worker recebe a
    mensagem e responde `Received unregistered task`. Deixe as tarefas em
    `tasks.py` (ou importe os outros módulos dentro dele).

!!! note "`soft_time_limit` antes de `time_limit`"
    O limite *soft* levanta `SoftTimeLimitExceeded` dentro da tarefa: dá tempo
    de limpar e registrar a falha. O *hard*, um pouco maior, mata o processo.
    Sem nenhum dos dois, uma chamada HTTP pendurada trava o worker para sempre.

Combina com: [transações](https://docs.djangoproject.com/en/6.0/topics/db/transactions/),
[testes de Celery](../advanced/testing-advanced.md), receita 6 (lock no cache).

### 2. Broker e result backend — Redis ou RabbitMQ?

!!! quote "📖 Documentação oficial"
    - [Celery — Backends and Brokers](https://docs.celeryq.dev/en/stable/getting-started/backends-and-brokers/index.html)

| | Redis | RabbitMQ |
| --- | --- | --- |
| Instalar | Você já tem (cache, channels) | Mais um serviço |
| Entrega | Boa; mensagem "volta" após o `visibility_timeout` | Ack de verdade, filas duráveis |
| Prioridade | Emulada | Nativa (`x-max-priority`) |
| Quando | Projeto pequeno e médio | Muitas filas, muito volume, prioridade |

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

Com RabbitMQ, o transporte `amqp://` já vem no Celery: `uv add celery` basta.

!!! danger "Redis + `acks_late`: tarefa longa roda duas vezes"
    No Redis, uma mensagem não confirmada volta para a fila depois do
    `visibility_timeout` (padrão: 1 hora). Uma tarefa de 90 minutos com
    `acks_late` é **entregue de novo** a outro worker enquanto a primeira
    ainda roda. Deixe o `visibility_timeout` maior que o seu maior
    `time_limit`.

!!! warning "RabbitMQ também tem relógio"
    O RabbitMQ fecha o canal de um consumidor que segura uma mensagem por mais
    que o `consumer_timeout` (padrão: 30 minutos). Tarefa longa com
    `acks_late` precisa de `time_limit` menor que isso, ou do timeout ajustado
    no servidor.

**Result backend** é onde o Celery guarda o retorno das tarefas. Na maioria
dos projetos, **ninguém lê** esse retorno: por isso `CELERY_TASK_IGNORE_RESULT
= True` na receita 1. Ligue só para a tarefa que precisa
(`@shared_task(ignore_result=False)`).

!!! danger "Não use SQLite como result backend em produção"
    `db+sqlite:///results.sqlite` parece prático, mas o SQLite trava o arquivo
    a cada escrita: com vários workers, aparece `database is locked`. E em
    contêiner, cada worker grava no **próprio** arquivo. Use Redis (`/3`, um
    banco só para isso), `rpc://` com RabbitMQ ou o seu PostgreSQL.

Combina com: [Contêineres](../libs/containers.md) (Redis e RabbitMQ prontos).

### 3. Agenda: `CELERY_BEAT_SCHEDULE` ou django-celery-beat

!!! quote "📖 Documentação oficial"
    - [django-celery-beat](https://django-celery-beat.readthedocs.io/en/latest/)

A tarefa agendada é uma **varredura**: ela mesma decide o que já venceu. Rodar
duas vezes não estraga nada. Ela mora no mesmo `apps/blog/tasks.py` (junte os
imports):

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

=== "No código (`CELERY_BEAT_SCHEDULE`)"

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

=== "No banco (django-celery-beat)"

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

Qual escolher? `CELERY_BEAT_SCHEDULE` fica no git e passa por revisão. O
`django-celery-beat` deixa alguém **sem deploy** mudar o horário ou pausar uma
tarefa pelo admin. Com o scheduler do banco (`-S django`), as entradas do
`CELERY_BEAT_SCHEDULE` também são copiadas para o banco na subida.

!!! danger "Um beat só"
    O beat é o relógio: **dois** beats disparam tudo em dobro. Rode um
    contêiner só para ele, com uma réplica, e nunca junto do worker com `-B`
    em mais de uma máquina.

!!! tip "Espalhe os minutos"
    Tudo às `00:00` vira um pico. Use horários "quebrados"
    (`minute="7,37"`, `hour=3, minute=15`) e deixe as tarefas pesadas
    em horários diferentes.

Combina com: receita 1 (fila `slow` para a varredura).

### 4. flower — enxergar filas e workers

!!! quote "📖 Documentação oficial"
    - [Flower](https://flower.readthedocs.io/en/latest/)

```bash
uv add flower
celery -A config flower --address=127.0.0.1 --port=5555 \
  --basic-auth="$FLOWER_USER:$FLOWER_PASSWORD"
```

Abra `http://127.0.0.1:5555`: workers vivos, tarefas por estado, tempo de
execução, e botões para reiniciar o pool ou revogar uma tarefa.

!!! danger "Flower aberto é painel de controle aberto"
    O Flower mostra os **argumentos** das tarefas e deixa desligar worker.
    Sempre com `--basic-auth` (ou atrás de um proxy com login) e nunca exposto
    direto na internet.

!!! tip "`-E` nos workers"
    Os workers da receita 1 sobem com `-E`, que manda eventos de tarefa desde
    o boot. Sem eventos, o Flower vê o worker, mas não as tarefas.

Combina com: [Contêineres](../libs/containers.md) (serviço `flower` no
compose).

### 5. channels + channels-redis + daphne — comentário em tempo real

!!! quote "📖 Documentação oficial"
    - [Channels](https://channels.readthedocs.io/en/latest/)
    - [Channel layers](https://channels.readthedocs.io/en/latest/topics/channel_layers.html)
    - [daphne no PyPI](https://pypi.org/project/daphne/)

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

O consumer **autoriza no `connect`**: só entra no grupo quem pode ver o post.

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

Quem **publica** no grupo é uma tarefa, também no `apps/blog/tasks.py`. No
`approve_comment` da receita 1, acrescente uma segunda linha:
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

Em produção, o HTTP pode continuar no gunicorn (WSGI) e só o `/ws/` vai para o
daphne:

```bash
daphne -b 127.0.0.1 -p 8001 config.asgi:application
```

!!! warning "`get_asgi_application()` antes de importar o routing"
    O routing importa consumers, que importam models. Se ele vier antes de
    `get_asgi_application()`, o Django ainda não carregou os apps e você leva
    `AppRegistryNotReady`. Por isso o import fica no meio do arquivo, com
    `# noqa: E402`.

!!! warning "Channel layer não é fila"
    O `group_send` entrega para quem está conectado **agora**. Quem chegar
    depois não recebe nada. O dado durável fica no banco; o WebSocket só
    **avisa**. Na reconexão, o navegador busca o que perdeu pela API.

!!! tip "`RedisPubSubChannelLayer` ou `RedisChannelLayer`?"
    O de pub/sub é o mais novo e mais leve, e serve para o padrão "avisar
    grupos". O `RedisChannelLayer` clássico tem `capacity` e `expiry` por
    canal, útil quando você manda mensagens a um canal específico e precisa
    limitar o acúmulo.

!!! note "Só o servidor fala?"
    Se o navegador só **recebe**, [SSE](../libs/sse.md) resolve sem ASGI, sem
    channel layer e sem consumer.

Combina com: [Channels](../libs/channels.md),
[sync × async](../advanced/sync-vs-async.md),
[testes de Channels](../advanced/testing-advanced.md).

### 6. Cache no Redis: nativo ou django-redis

!!! quote "📖 Documentação oficial"
    - [Django — cache framework](https://docs.djangoproject.com/en/6.0/topics/cache/)
    - [django-redis no PyPI](https://pypi.org/project/django-redis/)

=== "Nativo (Django 4.0+)"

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

Comece pelo **nativo**. Troque para o `django-redis` quando usar o que só ele
tem: `cache.delete_pattern("post:*")`, `cache.lock(...)`, compressão.

Um lock simples, que funciona nos dois, usa `cache.add` (grava só se a chave
não existe):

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

!!! danger "`LocMemCache` com vários processos"
    O cache padrão vive **dentro de cada processo**. Com 4 workers do gunicorn,
    são 4 caches diferentes: o mesmo pedido recebe respostas diferentes
    conforme o processo, e o lock acima não protege nada. Em produção, cache
    compartilhado é Redis (ou Memcached).

!!! tip "Um banco Redis por função"
    `/0` broker, `/1` cache, `/2` channel layer, `/3` resultados. Assim um
    `cache.clear()` não apaga a fila do Celery.

!!! danger "Redis não vai para a internet"
    Redis sem senha e com `--protected-mode no` em `0.0.0.0` é invasão em
    minutos. Deixe-o só na rede interna dos contêineres e, fora dela, com
    senha (`redis://:senha@host:6379/1`).

Combina com: [Referência de cache](../referencia/cache.md).

### 7. `django.tasks` — a fila nativa do Django 6.0

!!! quote "📖 Documentação oficial"
    - [Django — Tasks framework](https://docs.djangoproject.com/en/6.0/topics/tasks/)

O Django 6.0 trouxe uma **API padrão** para tarefas: o decorator `@task` e o
método `.enqueue()`. Sem instalar nada:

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

!!! warning "Os backends embutidos não são de produção"
    O `ImmediateBackend` roda a tarefa **na hora**, dentro do request; o
    `DummyBackend` só guarda. Não há worker, retry nem agenda. Para rodar de
    verdade, é preciso um backend de terceiros. Para fila séria hoje, use o
    Celery. A vantagem do `@task` é ser uma API do Django: trocar de backend
    depois não muda o código das tarefas.

## Recap

- **Celery**: passe ids, releia o banco, enfileire com `on_commit`, faça
  tarefas idempotentes e use `acks_late` + retry só para erro passageiro.
- **Filas por perfil** com `--prefetch-multiplier=1` e limites de tempo.
- **Broker**: Redis para começar; RabbitMQ para volume e prioridade. Cuidado
  com `visibility_timeout` e `consumer_timeout`. Result backend desligado por
  padrão, e nunca SQLite.
- **Beat**: um só. `CELERY_BEAT_SCHEDULE` no código, `django-celery-beat` para
  mudar pelo admin. Tarefa agendada é varredura idempotente.
- **Flower** com senha, nunca público.
- **Channels**: autorize no `connect`, publique via `group_send` numa tarefa, e
  lembre que o channel layer não guarda nada.
- **Cache**: `RedisCache` nativo primeiro, um banco Redis por função, nunca
  `LocMemCache` com vários processos.
- **`django.tasks`**: API nativa promissora; em produção ainda precisa de
  backend externo.

Voltar para [Receitas](index.md).
