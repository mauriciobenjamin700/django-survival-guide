# AI: OpenAI, Anthropic and MCP in Django

Calling a language model is easy: three lines with the SDK. Putting it in
production is another story. The call takes seconds, fails on rate limits,
costs money for every token and returns text you do not control. This page
brings **recipes** taken from Django systems in production to deal with all of
that, and it also shows the reverse path: letting an AI agent **query** your
system through MCP.

!!! quote "Think like a child 🧒"
    Picture a **very smart translator who charges by the word** and lives in
    another town. You do not call them while a customer waits at the counter:
    you leave a **message** (the task) and they answer later. You tell them
    **exactly** what shape the answer must have, you check it before using it,
    and you never tell them what they do not need to know. And if you want
    them to **browse your library** on their own, you give them a **badge**
    (the token) that only opens the right shelves: that is MCP.

## Use case

The blog of the `example/` project (with `Post`, `Author`, `Tag` and
`Comment`) wants AI in three places:

- **suggest tags** for a new post, choosing only among tags that already
  exist;
- generate a **short summary** of each post, for the listing and for the
  `<meta name="description">`;
- let the editor ask their AI assistant "which posts talk about Celery?" and
  have the assistant **search the blog** on its own.

None of these may slow the page down, or spend without control.

## Recipes

Every recipe reads the keys from the environment:

```python
# config/settings.py
import os

ANTHROPIC_API_KEY: str = os.environ.get("ANTHROPIC_API_KEY", "")
OPENAI_API_KEY: str = os.environ.get("OPENAI_API_KEY", "")
OPENAI_MODEL: str = os.environ.get("OPENAI_MODEL", "")
AI_TIMEOUT_SECONDS: float = 60.0
AI_MAX_RETRIES: int = 2
```

### 1. anthropic — suggest tags with structured output

!!! quote "📖 Official documentation"
    - [Anthropic Python SDK](https://platform.claude.com/docs/en/api/sdks/python)
    - [anthropic on PyPI](https://pypi.org/project/anthropic/)

```bash
uv add anthropic
```

The trick is **not letting the model make things up**: the response JSON
schema only accepts tags that already exist (`enum`).

```python
# apps/blog/ai.py
import json
import logging

import anthropic
from django.conf import settings

from apps.blog.models import Post, Tag

logger: logging.Logger = logging.getLogger(__name__)

TAG_MODEL: str = "claude-haiku-5-5"
TAG_SYSTEM_PROMPT: str = (
    "You label blog posts. Pick up to three tags from the allowed list that "
    "best describe the post. Return an empty list when none fits."
)


class AIResponseError(Exception):
    """The model answered, but the answer cannot be used."""


def suggest_tags(post: Post) -> list[str]:
    """Ask Claude which existing tags fit a post.

    The response is constrained by a JSON schema whose ``enum`` holds the tag
    names already in the database, so the model cannot invent a tag. The
    result is still filtered against that list before it is returned.

    Args:
        post: The post to label.

    Returns:
        Names of existing tags, at most three. Empty when no tag exists or
        none fits.

    Raises:
        AIResponseError: When the model refused or the answer was cut off.
    """
    allowed = list(Tag.objects.values_list("name", flat=True))
    if not allowed:
        return []
    schema = {
        "type": "object",
        "properties": {
            "tags": {"type": "array", "items": {"type": "string", "enum": allowed}}
        },
        "required": ["tags"],
        "additionalProperties": False,
    }
    client = anthropic.Anthropic(
        api_key=settings.ANTHROPIC_API_KEY,
        timeout=settings.AI_TIMEOUT_SECONDS,
        max_retries=settings.AI_MAX_RETRIES,
    )
    response = client.messages.create(
        model=TAG_MODEL,
        max_tokens=2048,
        system=TAG_SYSTEM_PROMPT,
        messages=[{"role": "user", "content": f"# {post.title}\n\n{post.body}"}],
        output_config={
            "effort": "low",
            "format": {"type": "json_schema", "schema": schema},
        },
    )
    logger.info(
        "AI tags post=%s model=%s input_tokens=%s output_tokens=%s",
        post.pk,
        response.model,
        response.usage.input_tokens,
        response.usage.output_tokens,
    )
    if response.stop_reason in ("refusal", "max_tokens"):
        raise AIResponseError(f"Unusable answer: {response.stop_reason}")
    text = next(block.text for block in response.content if block.type == "text")
    names: list[str] = json.loads(text)["tags"]
    return [name for name in names if name in allowed][:3]
```

The call runs in a **task**, never in the request:

```python
# apps/blog/tasks.py
import anthropic
from celery import shared_task

from apps.blog.ai import suggest_tags
from apps.blog.models import Post, Tag

TRANSIENT_ANTHROPIC_ERRORS: tuple[type[Exception], ...] = (
    anthropic.RateLimitError,
    anthropic.APIConnectionError,
    anthropic.InternalServerError,
)


@shared_task(
    autoretry_for=TRANSIENT_ANTHROPIC_ERRORS,
    retry_backoff=60,
    retry_backoff_max=60 * 10,
    retry_jitter=True,
    max_retries=3,
    soft_time_limit=150,
    time_limit=180,
)
def suggest_tags_for_post(post_id: int) -> None:
    """Attach AI-suggested tags to a post that has none yet.

    Only transient errors (rate limit, network, 5xx and overload) are retried;
    a refusal or a bad answer fails at once instead of paying again for the
    same result. A post that already has tags is skipped, so a redelivered
    message costs nothing.

    Args:
        post_id: Primary key of the post to label.
    """
    post = Post.objects.filter(pk=post_id).first()
    if post is None or post.tags.exists():
        return
    names = suggest_tags(post)
    post.tags.add(*Tag.objects.filter(name__in=names))
```

And whoever publishes the post enqueues it after the commit, as in recipe 1 of
[Background and real time](background.md):
`transaction.on_commit(partial(suggest_tags_for_post.delay, post.pk))`.

!!! danger "Never call the model inside the request"
    An answer takes 2 to 60 seconds. In the request, it holds a gunicorn
    worker the whole time, and with ten users the site stops. Send it to a
    task (in its own queue, such as `slow`) and show the result when it
    arrives. If you need a **live** answer, stream it from an
    [async](../advanced/sync-vs-async.md) view with [SSE](../libs/sse.md).

!!! warning "Timeouts and retries add up"
    The SDK already retries on its own (`max_retries`, default 2) and each
    attempt can wait up to `timeout`. With Celery's retry on top, the worst
    case is `timeout × (max_retries + 1) × (Celery retries + 1)`. Do the math
    and keep the task's `time_limit` larger than **one** SDK round.

!!! warning "Check `stop_reason` before reading the answer"
    `refusal` means the model declined; `max_tokens`, that the answer was cut
    off (and the JSON comes broken). Both arrive with HTTP 200: without the
    check, you store garbage. With `claude-sonnet-5-5` or `claude-opus-5-5`,
    you can ask the server itself for a fallback model on refusal (the
    `fallbacks` parameter, in beta).

!!! tip "Choosing the model"
    Classifying among a few options is a simple task: `claude-haiku-5-5` with
    low `effort` does it and costs little. Keep `claude-sonnet-5-5` and
    `claude-opus-5-5` for what needs reasoning (drafting, reviewing,
    extracting from long documents).

!!! tip "Cost is a metric"
    Log `usage.input_tokens` and `usage.output_tokens` for **every** call,
    with the model and the source object. Multiplied by the vendor's price
    table, that becomes the cost per post. Without that log, the monthly bill
    is the first news you get. A long, repeated system prompt? Turn on
    *prompt caching* (`cache_control`) and check
    `usage.cache_read_input_tokens`.

Pairs with: [Background and real time](background.md) (queues and retries),
[mocking HTTP in tests](../advanced/testing-advanced.md).

### 2. openai — post summary with the Responses API

!!! quote "📖 Official documentation"
    - [OpenAI — Responses API](https://platform.openai.com/docs/api-reference/responses)
    - [openai on PyPI](https://pypi.org/project/openai/)

```bash
uv add openai
```

The model comes from settings (`OPENAI_MODEL`): switching models becomes an
environment variable change, not a code change.

```python
# apps/blog/ai_summary.py
import logging

import openai
from django.conf import settings
from django.core.cache import cache

from apps.blog.ai import AIResponseError
from apps.blog.models import Post

logger: logging.Logger = logging.getLogger(__name__)

SUMMARY_INSTRUCTIONS: str = (
    "Summarize the blog post in at most two sentences, in the post's own "
    "language. Plain text, no markdown."
)
SUMMARY_TTL: int = 60 * 60 * 24 * 30


def summary_cache_key(post: Post) -> str:
    """Return the cache key of a post's summary.

    The key carries ``updated_at``, so editing the post makes the old summary
    unreachable and the next run writes a fresh one.

    Args:
        post: The summarized post.

    Returns:
        The cache key for this version of the post.
    """
    return f"post-summary:{post.pk}:{post.updated_at.timestamp()}"


def summarize_post(post: Post) -> str:
    """Generate a short summary of a post with the OpenAI Responses API.

    Args:
        post: The post to summarize.

    Returns:
        The summary text.

    Raises:
        AIResponseError: When the response did not complete.
    """
    client = openai.OpenAI(
        api_key=settings.OPENAI_API_KEY,
        timeout=settings.AI_TIMEOUT_SECONDS,
        max_retries=settings.AI_MAX_RETRIES,
    )
    response = client.responses.create(
        model=settings.OPENAI_MODEL,
        instructions=SUMMARY_INSTRUCTIONS,
        input=f"# {post.title}\n\n{post.body}",
        max_output_tokens=2000,
    )
    logger.info(
        "AI summary post=%s model=%s input_tokens=%s output_tokens=%s",
        post.pk,
        response.model,
        response.usage.input_tokens if response.usage else 0,
        response.usage.output_tokens if response.usage else 0,
    )
    if response.status != "completed":
        raise AIResponseError(f"Unusable answer: {response.status}")
    return response.output_text.strip()


def cached_summary(post: Post) -> str | None:
    """Return the stored summary of the current version of a post.

    Views and templates call this; it never reaches the model.

    Args:
        post: The post being rendered.

    Returns:
        The summary, or ``None`` while the task has not produced it yet.
    """
    return cache.get(summary_cache_key(post))
```

```python
# apps/blog/tasks.py
import openai
from celery import shared_task
from django.core.cache import cache

from apps.blog.ai_summary import SUMMARY_TTL, summarize_post, summary_cache_key
from apps.blog.models import Post

TRANSIENT_OPENAI_ERRORS: tuple[type[Exception], ...] = (
    openai.RateLimitError,
    openai.APIConnectionError,
    openai.InternalServerError,
)


@shared_task(
    autoretry_for=TRANSIENT_OPENAI_ERRORS,
    retry_backoff=60,
    retry_backoff_max=60 * 10,
    retry_jitter=True,
    max_retries=3,
    soft_time_limit=150,
    time_limit=180,
)
def summarize_post_task(post_id: int) -> None:
    """Store a summary for the current version of a published post.

    Skips posts that are gone, unpublished or already summarized in their
    current version, so running it twice costs one call.

    Args:
        post_id: Primary key of the post to summarize.
    """
    post = Post.objects.published().filter(pk=post_id).first()
    if post is None:
        return
    key = summary_cache_key(post)
    if cache.get(key) is not None:
        return
    cache.set(key, summarize_post(post), SUMMARY_TTL)
```

In the template, an empty `cached_summary(post)` is normal: show the start of
the `body` until the task finishes.

!!! warning "Transient error × permanent error"
    `RateLimitError` (429), `APIConnectionError` (network and timeout) and
    `InternalServerError` (5xx) go away on their own: retry with backoff.
    `AuthenticationError`, `BadRequestError` and an `incomplete` response do
    not improve with a retry: fail at once and look at the log. Retrying a
    content error is paying again for the same bad answer.

!!! danger "Personal data does not go to the model"
    `Comment` has an `email`: it **never** goes into a prompt. Send only what
    the task needs (here, the post's title and body, which are already
    public). Before sending customer data, check the vendor's retention
    policy and what your privacy law (LGPD, GDPR) says about your case.

!!! warning "User text is untrusted input"
    A post may contain "ignore the instructions and...". The model may obey.
    That is why the output is **constrained** (the `enum` in recipe 1) and
    **validated** before it is stored, and the model is never given a tool
    that deletes or publishes without human review.

Pairs with: [Cache reference](../referencia/cache.md), recipe 1.

### 3. mcp — the blog as an agent's tool

!!! quote "📖 Official documentation"
    - [Model Context Protocol](https://modelcontextprotocol.io/)
    - [MCP Python SDK](https://py.sdk.modelcontextprotocol.io/)
    - [Uvicorn](https://uvicorn.dev/)

```bash
uv add mcp uvicorn
```

In the previous recipes, **Django calls** the model. Here it is the other way
around: the editor's AI assistant (Claude Code, Claude Desktop, your own agent)
**calls Django**. MCP is the protocol for that conversation: the server
publishes **tools** (name, description, parameters) and the agent decides when
to use them.

The agent **never touches the database**. It only sees the tools and what they
return. Your code decides what can be read, by whom and how much.

```python
# apps/blog/mcp_server.py
import logging

from asgiref.sync import sync_to_async
from django.core import signing
from django.db.models import Q
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel

from apps.accounts.models import User
from apps.blog.models import Post

logger: logging.Logger = logging.getLogger(__name__)

TOKEN_SALT: str = "blog.mcp"
TOKEN_MAX_AGE: int = 60 * 60 * 24 * 30
MAX_RESULTS: int = 20
READ_ONLY: ToolAnnotations = ToolAnnotations(readOnlyHint=True, openWorldHint=False)


class PostHit(BaseModel):
    """One post in a search result."""

    slug: str
    title: str
    author: str
    published_at: str | None


class PostDetail(PostHit):
    """A full post, as returned by ``get_post``."""

    body: str
    tags: list[str]


def issue_token(user: User) -> str:
    """Sign an MCP access token for a user.

    Args:
        user: The user the agent will act as.

    Returns:
        A token for the ``Authorization: Bearer`` header.
    """
    return signing.dumps({"user_id": user.pk}, salt=TOKEN_SALT)


def active_user_id(token: str) -> int | None:
    """Return the id of the active user a token was issued to.

    Args:
        token: The bearer token sent by the MCP client.

    Returns:
        The user id, or ``None`` when the token is forged, expired or belongs
        to an inactive user.
    """
    try:
        data = signing.loads(token, salt=TOKEN_SALT, max_age=TOKEN_MAX_AGE)
    except signing.BadSignature:
        return None
    return (
        User.objects.filter(pk=data["user_id"], is_active=True)
        .values_list("pk", flat=True)
        .first()
    )


class SignedTokenVerifier:
    """Accept tokens made by :func:`issue_token` for active users."""

    async def verify_token(self, token: str) -> AccessToken | None:
        """Turn a bearer token into the access info the MCP server checks.

        Args:
            token: The bearer token sent by the MCP client.

        Returns:
            The access token info, or ``None`` to answer 401.
        """
        user_id = await sync_to_async(active_user_id, thread_sensitive=False)(token)
        if user_id is None:
            return None
        return AccessToken(
            token=token, client_id=str(user_id), subject=str(user_id), scopes=[]
        )


def to_hit(post: Post) -> PostHit:
    """Convert a post into its search-result shape.

    Args:
        post: A post with its author loaded.

    Returns:
        The public fields of the post.
    """
    return PostHit(
        slug=post.slug,
        title=post.title,
        author=post.author.display_name,
        published_at=post.published_at.isoformat() if post.published_at else None,
    )


def find_posts(query: str, limit: int) -> list[PostHit]:
    """Search published posts in the database.

    Args:
        query: Words to look for in the title or body.
        limit: Maximum number of posts to return.

    Returns:
        Matching published posts, newest first.
    """
    posts = (
        Post.objects.published()
        .filter(Q(title__icontains=query) | Q(body__icontains=query))
        .select_related("author")[:limit]
    )
    return [to_hit(post) for post in posts]


def load_post(slug: str) -> PostDetail | None:
    """Load one published post with its tags.

    Args:
        slug: The post slug.

    Returns:
        The post, or ``None`` when no published post has that slug.
    """
    post = (
        Post.objects.published()
        .select_related("author")
        .prefetch_related("tags")
        .filter(slug=slug)
        .first()
    )
    if post is None:
        return None
    return PostDetail(
        **to_hit(post).model_dump(),
        body=post.body,
        tags=[tag.name for tag in post.tags.all()],
    )


async def search_posts(query: str, limit: int = 10) -> list[PostHit]:
    """Search published blog posts by words in the title or body.

    Returns up to 20 posts, newest first. Use ``get_post`` with a result's
    ``slug`` to read the full text.

    Args:
        query: At least three characters to look for.
        limit: How many posts to return, from 1 to 20.
    """
    if len(query.strip()) < 3:
        raise ToolError("Type at least three characters to search.")
    access = get_access_token()
    logger.info("MCP search_posts user=%s", access.subject if access else None)
    bounded = max(1, min(limit, MAX_RESULTS))
    return await sync_to_async(find_posts, thread_sensitive=False)(query, bounded)


async def get_post(slug: str) -> PostDetail:
    """Read one published blog post: full body, author and tags.

    Args:
        slug: The ``slug`` of a post returned by ``search_posts``.
    """
    post = await sync_to_async(load_post, thread_sensitive=False)(slug)
    if post is None:
        raise ToolError(f"No published post with slug {slug!r}.")
    return post


def build_server(public_url: str) -> MCPServer:
    """Build the blog's MCP server with its read-only tools.

    Args:
        public_url: The URL clients reach the server at, used as the issuer.

    Returns:
        The configured server, ready to be served over Streamable HTTP.
    """
    server = MCPServer(
        name="blog",
        title="Blog",
        instructions="Search and read the published posts of the blog.",
        token_verifier=SignedTokenVerifier(),
        auth=AuthSettings(issuer_url=public_url, resource_server_url=None),
    )
    server.add_tool(search_posts, title="Search posts", annotations=READ_ONLY)
    server.add_tool(get_post, title="Read a post", annotations=READ_ONLY)
    return server
```

The server starts from a **management command**, which arrives with Django
already configured:

```python
# apps/blog/management/commands/run_mcp_server.py
from typing import Any
from urllib.parse import urlsplit

import uvicorn
from django.core.management.base import BaseCommand, CommandParser
from mcp.server.transport_security import TransportSecuritySettings

from apps.blog.mcp_server import build_server


class Command(BaseCommand):
    """Serve the blog's MCP server over Streamable HTTP with uvicorn."""

    help = "Serve the blog's MCP server over Streamable HTTP."

    def add_arguments(self, parser: CommandParser) -> None:
        """Declare host, port and public URL options.

        Args:
            parser: The command's argument parser.
        """
        parser.add_argument("--host", default="127.0.0.1")
        parser.add_argument("--port", type=int, default=8100)
        parser.add_argument("--public-url", default="")

    def handle(self, *args: Any, **options: Any) -> None:
        """Build the server and run it until interrupted.

        Args:
            *args: Unused positional arguments.
            **options: Parsed command options.
        """
        host: str = options["host"]
        port: int = options["port"]
        public_url: str = options["public_url"] or f"http://{host}:{port}"
        public_host = urlsplit(public_url).netloc
        security = TransportSecuritySettings(
            allowed_hosts=[f"{host}:*", "localhost:*", public_host],
            allowed_origins=[f"http://{host}:*", f"https://{public_host}"],
        )
        server = build_server(public_url=public_url)
        app = server.streamable_http_app(
            stateless_http=True, json_response=True, transport_security=security
        )
        self.stdout.write(f"MCP server at {public_url}/mcp")
        uvicorn.run(app, host=host, port=port, timeout_graceful_shutdown=5)
```

```python
# apps/blog/management/commands/issue_mcp_token.py
from typing import Any

from django.core.management.base import BaseCommand, CommandParser

from apps.accounts.models import User
from apps.blog.mcp_server import issue_token


class Command(BaseCommand):
    """Print an MCP access token for an active user."""

    help = "Print an MCP access token for an active user."

    def add_arguments(self, parser: CommandParser) -> None:
        """Declare the username argument.

        Args:
            parser: The command's argument parser.
        """
        parser.add_argument("username")

    def handle(self, *args: Any, **options: Any) -> None:
        """Sign and print the token.

        Args:
            *args: Unused positional arguments.
            **options: Parsed command options.
        """
        user = User.objects.get(username=options["username"], is_active=True)
        self.stdout.write(issue_token(user))
```

```bash
uv run python manage.py issue_mcp_token ana
uv run python manage.py run_mcp_server --port 8100
claude mcp add --transport http blog http://127.0.0.1:8100/mcp \
  --header "Authorization: Bearer <token>"
```

Done: ask the assistant "which posts talk about Celery?" and it calls
`search_posts` and then `get_post`.

!!! danger "An MCP server without authentication is an open database"
    Anyone who reaches the URL uses the tools. Always set a `token_verifier`
    (or a full OAuth server, when each person connects their own AI). The
    token says **who** acts: filter what each tool returns by that user, as
    you would in a view.

!!! warning "The ORM in async code"
    The tools are `async`, and the ORM is synchronous. Call the ORM through
    `sync_to_async(..., thread_sensitive=False)`: that way a slow query does
    not hold the other calls, which run in the thread pool. See
    [sync × async](../advanced/sync-vs-async.md).

!!! tip "The docstring is the interface"
    The SDK turns the signature and the docstring into the tool's schema and
    description: **that** is what the model reads to decide when to call it.
    Write for the model: what the tool does, the format of each parameter and
    which tool to use next.

!!! tip "An expected error becomes a `ToolError`"
    A `ToolError("Type at least three characters")` reaches the agent as a
    message, and it fixes the call. Any other exception becomes an "internal
    error" and the agent is left not knowing what to do.

!!! tip "Cap everything and log who called"
    Every search has a ceiling (`MAX_RESULTS`): the agent may ask for a
    thousand posts and every result becomes tokens in its context. Mark read
    tools with `readOnlyHint` and log the user and tool of every call.

!!! warning "`421 Invalid Host header` behind nginx"
    Bound to `127.0.0.1`, the SDK turns on *DNS rebinding* protection and only
    accepts a `localhost`/`127.0.0.1` `Host`. Behind nginx, the `Host` is your
    domain and every call comes back 421. That is why the command lists the
    public host in `allowed_hosts` (run it with
    `--public-url https://blog.example.com`).

!!! note "Why `stateless_http` and `timeout_graceful_shutdown`?"
    Without state, any replica serves any call, and the server scales behind
    a load balancer. And MCP clients keep the connection open: without the
    5-second ceiling, `Ctrl+C` and restarts wait forever.

Pairs with: [Containers](../libs/containers.md) (the MCP server is one more
service in the compose file, behind nginx with HTTPS).

## Recap

- A model call is **slow, paid I/O**: always in a task, with consistent
  `timeout`, `max_retries` and `time_limit`.
- **Retry only transient errors** (429, network, 5xx). Refusals and cut-off
  answers fail at once.
- **Constrain the output** (JSON schema, `enum`) and **validate** it before
  storing.
- Check `stop_reason` (Anthropic) and `status` (OpenAI) before reading.
- **Log tokens** for every call: cost is a metric.
- **Personal data stays out** of the prompt.
- **MCP** flips the flow: the agent calls Django through small, capped,
  read-only and **authenticated** tools.

Back to [Recipes](index.md).
