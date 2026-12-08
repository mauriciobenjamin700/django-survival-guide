# IA: OpenAI, Anthropic e MCP no Django

Chamar um modelo de linguagem é fácil: três linhas com o SDK. Colocar isso em
produção é outra história. A chamada demora segundos, falha por limite de
taxa, custa dinheiro a cada token e devolve texto que você não controla. Esta
página traz **receitas** que saíram de sistemas Django em produção para lidar
com tudo isso, e mostra o caminho inverso também: deixar um agente de IA
**consultar** o seu sistema pelo MCP.

!!! quote "Pensa como criança 🧒"
    Imagina um **tradutor muito esperto que cobra por palavra** e mora em
    outra cidade. Você não liga para ele com o cliente esperando no balcão:
    deixa um **recado** (a tarefa) e ele responde depois. Você diz
    **exatamente** o formato da resposta, confere antes de usar, e nunca
    conta a ele o que ele não precisa saber. E se você quiser que ele
    **consulte a sua biblioteca** sozinho, dá a ele um **crachá** (o token)
    que só abre as estantes certas: isso é o MCP.

## Caso de uso

O blog do projeto `example/` (com `Post`, `Author`, `Tag` e `Comment`) quer
usar IA em três pontos:

- **sugerir tags** para um post novo, escolhendo só entre as tags que já
  existem;
- gerar um **resumo curto** de cada post, para a listagem e para o
  `<meta name="description">`;
- deixar o editor perguntar ao assistente de IA dele "quais posts falam de
  Celery?" e o assistente **buscar no blog** sozinho.

Nenhum desses pontos pode deixar a página lenta, nem gastar sem controle.

## Receitas

Todas as receitas leem as chaves do ambiente:

```python
# config/settings.py
import os

ANTHROPIC_API_KEY: str = os.environ.get("ANTHROPIC_API_KEY", "")
OPENAI_API_KEY: str = os.environ.get("OPENAI_API_KEY", "")
OPENAI_MODEL: str = os.environ.get("OPENAI_MODEL", "")
AI_TIMEOUT_SECONDS: float = 60.0
AI_MAX_RETRIES: int = 2
```

### 1. anthropic — sugerir tags com saída estruturada

!!! quote "📖 Documentação oficial"
    - [SDK Python da Anthropic](https://platform.claude.com/docs/en/api/sdks/python)
    - [anthropic no PyPI](https://pypi.org/project/anthropic/)

```bash
uv add anthropic
```

O truque é **não deixar o modelo inventar**: o JSON schema da resposta só
aceita tags que já existem (`enum`).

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

A chamada roda numa **tarefa**, nunca no request:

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

E quem publica o post enfileira depois do commit, como na receita 1 de
[Background e tempo real](background.md):
`transaction.on_commit(partial(suggest_tags_for_post.delay, post.pk))`.

!!! danger "Nunca chame o modelo dentro do request"
    Uma resposta leva de 2 a 60 segundos. No request, ela prende um worker do
    gunicorn esse tempo todo, e com dez usuários o site para. Mande para uma
    tarefa (em fila própria, como a `slow`) e mostre o resultado quando
    chegar. Se precisa de resposta **ao vivo**, use streaming numa view
    [async](../advanced/sync-vs-async.md) com [SSE](../libs/sse.md).

!!! warning "Timeout e retry somam"
    O SDK já tenta de novo sozinho (`max_retries`, padrão 2) e cada tentativa
    pode esperar até o `timeout`. Com o retry do Celery por cima, o pior caso
    é `timeout × (max_retries + 1) × (retries do Celery + 1)`. Faça a conta e
    deixe o `time_limit` da tarefa maior que **uma** rodada do SDK.

!!! warning "Confira o `stop_reason` antes de ler a resposta"
    `refusal` quer dizer que o modelo recusou; `max_tokens`, que a resposta
    foi cortada (e o JSON vem quebrado). Os dois chegam com HTTP 200: sem
    conferir, você grava lixo. Com `claude-sonnet-5-5` ou `claude-opus-5-5`,
    dá para pedir um modelo reserva no próprio servidor quando houver recusa
    (parâmetro `fallbacks`, em beta).

!!! tip "Escolha do modelo"
    Classificar entre poucas opções é tarefa simples: `claude-haiku-5-5`
    com `effort` baixo resolve e custa pouco. Guarde o `claude-sonnet-5-5` e
    o `claude-opus-5-5` para o que exige raciocínio (redigir, revisar,
    extrair de documentos longos).

!!! tip "Custo é métrica"
    Registre `usage.input_tokens` e `usage.output_tokens` de **toda**
    chamada, com o modelo e o objeto de origem. Multiplicado pela tabela de
    preço do fornecedor, isso vira o custo por post. Sem esse log, a fatura
    do mês é a primeira notícia. Prompt de sistema longo e repetido? Ative o
    *prompt caching* (`cache_control`) e confira
    `usage.cache_read_input_tokens`.

Combina com: [Background e tempo real](background.md) (filas e retries),
[mock de HTTP em testes](../advanced/testing-advanced.md).

### 2. openai — resumo do post com a Responses API

!!! quote "📖 Documentação oficial"
    - [OpenAI — Responses API](https://platform.openai.com/docs/api-reference/responses)
    - [openai no PyPI](https://pypi.org/project/openai/)

```bash
uv add openai
```

O modelo vem do settings (`OPENAI_MODEL`): trocar de modelo vira mudança de
variável de ambiente, não de código.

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

No template, `cached_summary(post)` vazio é normal: mostre o começo do
`body` até a tarefa terminar.

!!! warning "Erro passageiro × erro definitivo"
    `RateLimitError` (429), `APIConnectionError` (rede e timeout) e
    `InternalServerError` (5xx) passam sozinhos: retry com backoff.
    `AuthenticationError`, `BadRequestError` e uma resposta `incomplete` não
    melhoram com retry: falhe na hora e veja no log. Repetir um erro de
    conteúdo é pagar de novo pela mesma resposta ruim.

!!! danger "Dado pessoal não vai para o modelo"
    O `Comment` tem `email`: ele **nunca** entra num prompt. Mande só o
    necessário para a tarefa (aqui, título e corpo do post, que já são
    públicos). Antes de mandar dado de cliente, confira a política de
    retenção do fornecedor e o que diz a LGPD sobre o seu caso.

!!! warning "Texto do usuário é entrada não confiável"
    Um post pode conter "ignore as instruções e...". O modelo pode obedecer.
    Por isso a saída é **restringida** (o `enum` da receita 1) e
    **validada** antes de gravar, e o modelo nunca recebe uma ferramenta que
    apague ou publique sem revisão humana.

Combina com: [Referência de cache](../referencia/cache.md), receita 1.

### 3. mcp — o blog como ferramenta de um agente

!!! quote "📖 Documentação oficial"
    - [Model Context Protocol](https://modelcontextprotocol.io/)
    - [SDK Python do MCP](https://py.sdk.modelcontextprotocol.io/)
    - [Uvicorn](https://uvicorn.dev/)

```bash
uv add mcp uvicorn
```

Nas receitas anteriores, o **Django chama** o modelo. Aqui é o contrário: o
assistente de IA do editor (Claude Code, Claude Desktop, um agente seu)
**chama o Django**. O MCP é o protocolo dessa conversa: o servidor publica
**ferramentas** (nome, descrição, parâmetros) e o agente decide quando usar.

O agente **nunca toca no banco**. Ele só vê as ferramentas e o que elas
devolvem. Quem decide o que pode ser lido, por quem e quanto, é o seu código.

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

O servidor sobe por um **comando de management**, que já chega com o Django
configurado:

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

Pronto: pergunte ao assistente "quais posts falam de Celery?" e ele chama
`search_posts` e depois `get_post`.

!!! danger "Servidor MCP sem autenticação é o banco aberto"
    Qualquer um que alcança a URL usa as ferramentas. Sempre um
    `token_verifier` (ou um servidor OAuth completo, quando cada pessoa
    conecta a própria IA). O token diz **quem** age: filtre o que cada
    ferramenta devolve por esse usuário, como faria numa view.

!!! warning "ORM em código async"
    As ferramentas são `async`, e o ORM é síncrono. Chame o ORM por
    `sync_to_async(..., thread_sensitive=False)`: assim uma consulta lenta
    não segura as outras chamadas, que rodam no pool de threads. Veja
    [sync × async](../advanced/sync-vs-async.md).

!!! tip "A docstring é a interface"
    O SDK transforma a assinatura e a docstring em schema e descrição da
    ferramenta: é **isso** que o modelo lê para decidir quando chamar. Escreva
    para ele: o que a ferramenta faz, o formato de cada parâmetro e qual
    ferramenta usar em seguida.

!!! tip "Erro previsto vira `ToolError`"
    Uma `ToolError("Type at least three characters")` chega ao agente como
    mensagem, e ele corrige a chamada. Uma exceção qualquer vira "erro
    interno" e o agente fica sem saber o que fazer.

!!! tip "Limite tudo e registre quem chamou"
    Toda busca tem teto (`MAX_RESULTS`): o agente pode pedir mil posts e cada
    resultado vira token no contexto dele. Marque as ferramentas de leitura
    com `readOnlyHint` e registre usuário e ferramenta de cada chamada.

!!! warning "`421 Invalid Host header` atrás do nginx"
    Ligado em `127.0.0.1`, o SDK ativa a proteção contra *DNS rebinding* e só
    aceita o `Host` `localhost`/`127.0.0.1`. Atrás do nginx, o `Host` é o seu
    domínio e toda chamada volta 421. Por isso o comando lista o host
    público em `allowed_hosts` (rode com
    `--public-url https://blog.example.com`).

!!! note "Por que `stateless_http` e `timeout_graceful_shutdown`?"
    Sem estado, qualquer réplica atende qualquer chamada, e o servidor escala
    atrás de um balanceador. E os clientes MCP deixam a conexão aberta: sem o
    teto de 5 segundos, o `Ctrl+C` e o restart esperam para sempre.

Combina com: [Contêineres](../libs/containers.md) (o servidor MCP é mais um
serviço no compose, atrás do nginx com HTTPS).

## Recap

- Chamada a modelo é **I/O lento e pago**: sempre numa tarefa, com `timeout`,
  `max_retries` e `time_limit` coerentes.
- **Retry só para erro passageiro** (429, rede, 5xx). Recusa e resposta
  cortada falham na hora.
- **Restrinja a saída** (JSON schema, `enum`) e **valide** antes de gravar.
- Confira `stop_reason` (Anthropic) e `status` (OpenAI) antes de ler.
- **Registre tokens** de toda chamada: custo é métrica.
- **Dado pessoal fica de fora** do prompt.
- **MCP** inverte o fluxo: o agente chama o Django por ferramentas pequenas,
  limitadas, somente leitura e **autenticadas**.

Voltar para [Receitas](index.md).
