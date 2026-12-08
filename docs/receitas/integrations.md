# Receitas de integrações externas: HTTP, SOAP, arquivos e tipos

Todo sistema Django de produção conversa com alguém de fora: uma API de
moderação, um provedor de newsletter, um serviço SOAP antigo, um bucket S3. A
[referência de APIs externas](../referencia/external-apis.md) ensina o básico de
`requests` e `httpx`. Esta página junta as receitas que sobreviveram ao mundo
real e as armadilhas que só aparecem quando o **outro lado** falha às três da
manhã. 🌙

!!! quote "Pensa como criança 🧒"
    Pedir pizza por telefone parece simples. Mas às vezes ninguém atende, às
    vezes a linha cai no meio do pedido, às vezes chegam **duas pizzas** porque
    você ligou de novo. Quem já pediu muita pizza aprendeu: espera um tempo
    máximo, liga de novo só se o pedido não foi anotado, anota o número do pedido
    e confere se o que chegou é mesmo pizza. Esta página é esse caderninho.

## Caso de uso

O blog do projeto `example/` (`Post`, `Author`, `Tag`, `Comment`) vai depender de
serviços de fora:

- cada **comentário** passa por uma API paga de detecção de spam;
- quando um post é **publicado**, um provedor de newsletter avisa os assinantes;
- o card do autor mostra o **título do site** dele, buscado com repetição
  controlada;
- um portal parceiro antigo recebe os posts por **SOAP**;
- os **anexos** dos posts vão para o S3, uns públicos e outros privados;
- o upload de anexo precisa conferir o **tipo real** do arquivo.

Cada item vira uma receita abaixo. Os clientes moram em `apps/blog/integrations/`,
um módulo por serviço externo.

## Receitas

### 1. requests — sessão com timeout e retry de verdade

!!! quote "📖 Documentação oficial"
    - [Requests](https://requests.readthedocs.io/en/latest/)
    - [Advanced usage: Transport adapters](https://requests.readthedocs.io/en/latest/user/advanced/#transport-adapters)
    - [urllib3 `Retry`](https://urllib3.readthedocs.io/en/stable/reference/urllib3.util.html#urllib3.util.Retry)

O `requests` não tem timeout padrão: sem `timeout=`, uma chamada pode esperar
**para sempre**. A receita é uma fábrica de sessão que já sai com timeout e retry
configurados, para ninguém esquecer.

```bash
uv add requests
```

```python
# apps/blog/integrations/http.py
from typing import Any

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

DEFAULT_TIMEOUT: tuple[float, float] = (3.05, 10.0)
RETRYABLE_STATUSES: frozenset[int] = frozenset({429, 502, 503, 504})
IDEMPOTENT_METHODS: frozenset[str] = frozenset({"GET", "HEAD", "OPTIONS"})


class TimeoutHTTPAdapter(HTTPAdapter):
    """HTTP adapter that applies a default timeout to every request."""

    def __init__(
        self,
        *args: Any,
        timeout: tuple[float, float] = DEFAULT_TIMEOUT,
        **kwargs: Any,
    ) -> None:
        """Store the default ``(connect, read)`` timeout.

        Args:
            *args: Positional arguments forwarded to ``HTTPAdapter``.
            timeout: Seconds to wait to connect and to wait for each read.
            **kwargs: Keyword arguments forwarded to ``HTTPAdapter``.
        """
        super().__init__(*args, **kwargs)
        self.timeout = timeout

    def send(
        self,
        request: requests.PreparedRequest,
        **kwargs: Any,
    ) -> requests.Response:
        """Send the request, filling in the timeout when the caller gave none.

        Args:
            request: The prepared request.
            **kwargs: Transport options forwarded to ``HTTPAdapter.send``.

        Returns:
            The response.
        """
        if kwargs.get("timeout") is None:
            kwargs["timeout"] = self.timeout
        return super().send(request, **kwargs)


def build_session(
    *,
    retries: int = 3,
    backoff_factor: float = 0.5,
) -> requests.Session:
    """Build a session with a default timeout and retries for safe methods.

    Only idempotent methods are retried: repeating a ``POST`` that reached the
    server may create the same thing twice.

    Args:
        retries: Maximum retries per request.
        backoff_factor: Base of the exponential wait between retries.

    Returns:
        A ready-to-use session. Reuse it: it keeps connections open.
    """
    retry = Retry(
        total=retries,
        backoff_factor=backoff_factor,
        status_forcelist=RETRYABLE_STATUSES,
        allowed_methods=IDEMPOTENT_METHODS,
        respect_retry_after_header=True,
        raise_on_status=False,
    )
    adapter = TimeoutHTTPAdapter(max_retries=retry)
    session = requests.Session()
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session
```

Agora o cliente da API de spam. Cada consulta é **paga**, então o resultado vai
para o cache e o mesmo texto não é cobrado duas vezes:

```python
# apps/blog/integrations/spam.py
import hashlib
from dataclasses import asdict, dataclass

import requests
from django.conf import settings
from django.core.cache import cache

from apps.blog.integrations.http import build_session
from apps.blog.models import Comment

VERDICT_TTL_SECONDS: int = 60 * 60 * 24 * 7


class SpamCheckError(Exception):
    """The spam service could not give an answer."""


@dataclass(frozen=True)
class SpamVerdict:
    """What the spam service said about a comment.

    Attributes:
        is_spam: Whether the service classified the text as spam.
        score: The service's confidence, from 0 to 1.
    """

    is_spam: bool
    score: float


class SpamChecker:
    """Client for the paid spam-detection API."""

    def __init__(
        self,
        *,
        base_url: str = "",
        token: str = "",
        session: requests.Session | None = None,
    ) -> None:
        """Configure the client, falling back to the project settings.

        Args:
            base_url: API root, without a trailing slash.
            token: Bearer token for the API.
            session: Session to reuse; a fresh one is built when omitted.
        """
        self.base_url = (base_url or settings.SPAM_CHECK_URL).rstrip("/")
        self.token = token or settings.SPAM_CHECK_TOKEN
        self.session = session or build_session()

    def check(self, comment: Comment) -> SpamVerdict:
        """Classify a comment, answering from the cache when possible.

        Args:
            comment: The comment to classify.

        Returns:
            The verdict for the comment's text and email.

        Raises:
            SpamCheckError: If the service is unconfigured, unreachable or
                answers something unreadable.
        """
        if not self.base_url:
            raise SpamCheckError("Spam check is not configured.")
        digest = hashlib.sha256(f"{comment.email}\n{comment.body}".encode()).hexdigest()
        key = f"spam-verdict:{digest}"
        cached = cache.get(key)
        if cached is not None:
            return SpamVerdict(**cached)
        try:
            response = self.session.post(
                f"{self.base_url}/v1/check",
                json={"text": comment.body, "email": comment.email},
                headers={"Authorization": f"Bearer {self.token}"},
            )
            response.raise_for_status()
            payload = response.json()
            verdict = SpamVerdict(
                is_spam=bool(payload["spam"]),
                score=float(payload["score"]),
            )
        except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
            raise SpamCheckError("Spam check failed.") from exc
        cache.set(key, asdict(verdict), VERDICT_TTL_SECONDS)
        return verdict


def moderate(comment: Comment, checker: SpamChecker) -> bool:
    """Approve a comment the spam service considers clean.

    When the service is down the comment simply stays pending, for a human
    to review: an outage must not publish spam nor lose the comment.

    Args:
        comment: The pending comment.
        checker: The spam client.

    Returns:
        Whether the comment was approved.
    """
    try:
        verdict = checker.check(comment)
    except SpamCheckError:
        return False
    if verdict.is_spam:
        return False
    comment.is_approved = True
    comment.save(update_fields=["is_approved", "updated_at"])
    return True
```

```python
# config/settings.py
import os

SPAM_CHECK_URL: str = os.environ.get("SPAM_CHECK_URL", "")
SPAM_CHECK_TOKEN: str = os.environ.get("SPAM_CHECK_TOKEN", "")
```

!!! danger "`verify=False` não é correção de erro de certificado"
    Em produção é comum achar `urllib3.disable_warnings()` no topo de um módulo e
    `verify=False` em todas as chamadas, porque um dia o certificado do parceiro
    deu erro. Isso desliga a verificação de **quem** está do outro lado: um
    ataque de intermediário lê o token e altera a resposta, e o aviso que
    denunciaria isso foi silenciado. Se o parceiro usa uma CA própria, aponte
    para ela: `session.verify = "/caminho/ca-do-parceiro.pem"`.

!!! warning "Retry em `POST` duplica coisa"
    O `Retry` do urllib3 só repete `GET`, `HEAD`, `PUT`, `DELETE`, `OPTIONS` e
    `TRACE` por padrão, e isso é de propósito. Projetos sobrescrevem
    `allowed_methods=["POST"]` para "dar mais robustez" a uma autenticação ou a um
    pagamento. Se o servidor recebeu o `POST` e a resposta se perdeu, o retry
    **cria de novo**. Repita `POST` só quando a API aceita chave de idempotência.

!!! warning "`401` não se resolve tentando de novo"
    Ver `401` no `status_forcelist` é sinal de token expirado tratado com força
    bruta. Retry serve para falha **transitória** (`429`, `502`, `503`, `504`).
    Token expirado se resolve renovando o token e repetindo **uma** vez.

!!! tip "Tupla `(connect, read)`"
    O primeiro número limita o tempo para **abrir** a conexão, e deve ser curto
    (se o host não atende em 3 s, não vai atender). O segundo limita cada
    **leitura**. Um OCR ou relatório que demora pode precisar de `(10, 600)`, mas
    isso tem que ser explícito naquela chamada, nunca o padrão do projeto.

!!! tip "API paga? Guarde a resposta"
    O padrão que aparece em produção para consulta paga (dados cadastrais,
    crédito, spam) é guardar o resultado com uma **idade máxima**: cache para
    respostas curtas, uma tabela com `updated_at` para as que valem semanas. Os
    clientes desse tipo de API costumam limitar consultas por segundo, e o cache
    também protege esse limite.

!!! note "Proxy SOCKS"
    Parceiro que libera acesso só a um IP fixo é comum. O extra
    `requests[socks]` aceita `session.proxies = {"https": "socks5h://host:porta"}`.
    O `h` no fim faz o DNS ser resolvido do lado do proxy.

Combina com: [tenacity](#3-tenacity-repetir-com-limite-e-com-criterio) quando a
repetição depende de algo além do status HTTP, e com a
[referência de APIs externas](../referencia/external-apis.md) para mocks nos
testes.

### 2. httpx — adaptador com erro de domínio

!!! quote "📖 Documentação oficial"
    - [HTTPX](https://www.python-httpx.org/)
    - [Timeouts](https://www.python-httpx.org/advanced/timeouts/)
    - [Transports (MockTransport)](https://www.python-httpx.org/advanced/transports/)

O `httpx` tem timeout padrão (5 s) e a mesma API em sync e async. A receita de
produção é o **adaptador**: uma classe por serviço externo que fala HTTP por
dentro e entrega para o resto do projeto só **exceções de domínio**. Quem chama
não importa `httpx`, e o provedor fora do ar nunca vira `500`.

```bash
uv add httpx
```

```python
# apps/blog/integrations/newsletter.py
import httpx
from django.conf import settings

from apps.blog.models import Post


class NewsletterError(Exception):
    """Base class for newsletter failures."""


class NewsletterUnavailableError(NewsletterError):
    """The provider could not be reached or failed on its side; try later."""


class NewsletterRejectedError(NewsletterError):
    """The provider understood the request and refused it; do not retry."""


class NewsletterClient:
    """Adapter for the newsletter provider's HTTP API."""

    def __init__(
        self,
        *,
        base_url: str = "",
        token: str = "",
        timeout: float = 10.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        """Configure the adapter, falling back to the project settings.

        Args:
            base_url: API root, without a trailing slash.
            token: Bearer token for the API.
            timeout: Seconds for reads and writes; connecting gets 3 s.
            transport: Optional transport, used by tests to fake the provider.
        """
        self.base_url = (base_url or settings.NEWSLETTER_URL).rstrip("/")
        self.token = token or settings.NEWSLETTER_TOKEN
        self.timeout = httpx.Timeout(timeout, connect=3.0)
        self.transport = transport

    def announce(self, post: Post) -> str:
        """Ask the provider to email subscribers about a published post.

        Args:
            post: The post that was just published.

        Returns:
            The provider's campaign id.

        Raises:
            NewsletterUnavailableError: If the provider is unconfigured, unreachable,
                or answers with a server error or unreadable body.
            NewsletterRejectedError: If the provider answers with a client error.
        """
        if not self.base_url or not self.token:
            raise NewsletterUnavailableError("Newsletter is not configured.")
        with httpx.Client(
            base_url=self.base_url,
            headers={"Authorization": f"Bearer {self.token}"},
            timeout=self.timeout,
            transport=self.transport,
        ) as client:
            try:
                response = client.post(
                    "/v1/campaigns",
                    json={"title": post.title, "path": post.get_absolute_url()},
                )
            except httpx.TransportError as exc:
                raise NewsletterUnavailableError("Provider unreachable.") from exc
        if response.status_code >= 500:
            raise NewsletterUnavailableError(
                f"Provider answered {response.status_code}."
            )
        if response.status_code >= 400:
            raise NewsletterRejectedError(f"Provider answered {response.status_code}.")
        try:
            payload = response.json()
        except ValueError as exc:
            raise NewsletterUnavailableError("Provider answered non-JSON.") from exc
        if not isinstance(payload, dict) or "id" not in payload:
            raise NewsletterUnavailableError("Provider answered an unexpected body.")
        return str(payload["id"])
```

```python
# config/settings.py
import os

NEWSLETTER_URL: str = os.environ.get("NEWSLETTER_URL", "")
NEWSLETTER_TOKEN: str = os.environ.get("NEWSLETTER_TOKEN", "")
```

O teste não toca na rede: o `MockTransport` do próprio `httpx` faz o papel do
provedor.

```python
# apps/blog/tests/test_newsletter.py
import httpx
import pytest

from apps.blog.integrations.newsletter import (
    NewsletterClient,
    NewsletterRejectedError,
    NewsletterUnavailableError,
)
from apps.blog.models import Post


def make_client(transport: httpx.MockTransport) -> NewsletterClient:
    """Build a client wired to a fake provider."""
    return NewsletterClient(
        base_url="https://newsletter.test",
        token="test-token",
        transport=transport,
    )


def test_announce_returns_the_campaign_id(published_post: Post) -> None:
    """A 201 with an id is a scheduled campaign."""

    def provider(request: httpx.Request) -> httpx.Response:
        """Answer like the real provider does."""
        assert request.headers["Authorization"] == "Bearer test-token"
        return httpx.Response(201, json={"id": "cmp_42"})

    client = make_client(httpx.MockTransport(provider))

    assert client.announce(published_post) == "cmp_42"


def test_provider_down_is_unavailable(published_post: Post) -> None:
    """A refused connection is 'try later', never a failed publication."""

    def provider(request: httpx.Request) -> httpx.Response:
        """Simulate the provider being offline."""
        raise httpx.ConnectError("refused", request=request)

    client = make_client(httpx.MockTransport(provider))

    with pytest.raises(NewsletterUnavailableError):
        client.announce(published_post)


def test_bad_request_is_rejected(published_post: Post) -> None:
    """A 4xx means our request is wrong; retrying will not help."""
    client = make_client(httpx.MockTransport(lambda request: httpx.Response(422)))

    with pytest.raises(NewsletterRejectedError):
        client.announce(published_post)
```

!!! danger "Provedor fora do ar não é operação que falhou"
    Separe **"não consegui falar"** (`NewsletterUnavailableError`) de **"falei e ele
    recusou"** (`NewsletterRejectedError`). Num gateway de pagamento, tratar um
    timeout como "pagamento recusado" cancela um pedido que pode estar **pago**
    do outro lado. A falha de rede deixa o estado como está e agenda uma nova
    tentativa; só a recusa explícita muda o estado.

!!! warning "Esvazie as URLs no settings de teste"
    Um `.env` de desenvolvimento com `NEWSLETTER_URL` preenchido faz um teste que
    esqueceu o mock chamar o serviço **de verdade**. Se o serviço é pago, você
    paga pelo teste. No settings de teste, zere as URLs e tokens de toda
    integração (`NEWSLETTER_URL = ""`). Teste sem mock passa a falhar com
    `NewsletterUnavailableError`, que é o que você quer ver.

!!! tip "Dinheiro em JSON: `parse_float=Decimal`"
    Um provedor que responde `19.99` manda um `float`. Converter com
    `Decimal(19.99)` herda o erro de ponto flutuante (`19.989999...`). Leia
    o corpo já como `Decimal`: `response.json(parse_float=Decimal)`. O `httpx`
    repassa os argumentos para o `json.loads`.

!!! tip "Quando ir para `httpx.AsyncClient`"
    Em view síncrona e em task do Celery, o cliente síncrono basta. O
    `AsyncClient` vale a pena quando você precisa de **várias** chamadas em
    paralelo dentro de uma view async. Veja
    [Assíncrono com httpx](../referencia/external-apis.md#assincrono-com-httpxasyncclient).

Combina com: [tenacity](#3-tenacity-repetir-com-limite-e-com-criterio) para
repetir só o `NewsletterUnavailableError`, e com o
[Celery](../libs/celery.md) para tirar a chamada da requisição.

### 3. tenacity — repetir com limite e com critério

!!! quote "📖 Documentação oficial"
    - [Tenacity](https://tenacity.readthedocs.io/en/latest/)
    - [Repositório](https://github.com/jd/tenacity)

O `Retry` do urllib3 decide pelo **status HTTP**. Quando o critério é outro (uma
exceção sua, um corpo que diz "tente de novo", um SDK que não é HTTP), use o
`tenacity`. A receita busca o título do site do autor para o card do byline.

```bash
uv add tenacity httpx
```

```python
# apps/blog/integrations/link_preview.py
import logging
import re

import httpx
from tenacity import (
    before_sleep_log,
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    stop_after_delay,
    wait_exponential_jitter,
)

logger = logging.getLogger(__name__)

TITLE_RE: re.Pattern[str] = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
RETRYABLE_STATUSES: frozenset[int] = frozenset({429, 502, 503, 504})


class TransientHTTPError(Exception):
    """The remote site answered with a status worth retrying."""


@retry(
    retry=retry_if_exception_type((httpx.TransportError, TransientHTTPError)),
    stop=stop_after_attempt(4) | stop_after_delay(30),
    wait=wait_exponential_jitter(initial=1, max=10),
    before_sleep=before_sleep_log(logger, logging.WARNING),
    reraise=True,
)
def fetch_site_title(url: str) -> str:
    """Return the ``<title>`` of an author's website.

    Network errors and overload statuses are retried up to four times with
    jittered exponential backoff; anything else fails on the first try.

    Args:
        url: The author's website URL.

    Returns:
        The page title, stripped, or an empty string when there is none.

    Raises:
        httpx.TransportError: If the site stays unreachable after the retries.
        TransientHTTPError: If the site stays overloaded after the retries.
        httpx.HTTPStatusError: If the site answers any other error status.
    """
    response = httpx.get(url, timeout=5.0, follow_redirects=True)
    if response.status_code in RETRYABLE_STATUSES:
        raise TransientHTTPError(f"{url} answered {response.status_code}")
    response.raise_for_status()
    match = TITLE_RE.search(response.text)
    return match.group(1).strip() if match else ""
```

Nos testes, ninguém quer esperar o backoff. O `retry_with` cria uma cópia da
função com outra política:

```python
# apps/blog/tests/test_link_preview.py
from typing import Any

import httpx
import pytest
from tenacity import stop_after_attempt, wait_none

from apps.blog.integrations import link_preview


def test_overloaded_site_is_retried_then_reraised(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Three 503s in a row: three attempts, then the original error."""
    calls: list[str] = []

    def overloaded(url: str, **kwargs: Any) -> httpx.Response:
        """Record the call and answer like an overloaded server."""
        calls.append(url)
        return httpx.Response(503, request=httpx.Request("GET", url))

    monkeypatch.setattr(link_preview.httpx, "get", overloaded)
    fast = link_preview.fetch_site_title.retry_with(
        wait=wait_none(),
        stop=stop_after_attempt(3),
    )

    with pytest.raises(link_preview.TransientHTTPError):
        fast("https://a.test")

    assert len(calls) == 3
```

!!! danger "`@retry` sem argumentos repete para sempre"
    O `@retry` puro do tenacity **não tem `stop`**: tenta de novo sem limite e,
    sem `wait`, sem pausa. Em produção ele aparece em comando de crawler e em
    task, e o processo fica preso num loop silencioso batendo no mesmo servidor.
    Sempre declare `stop=` e `wait=`.

!!! warning "Escolha o que repetir"
    Sem `retry=`, o tenacity repete **qualquer** exceção, inclusive `KeyError` e
    `TypeError`, que são bugs seus e vão falhar igual nas quatro tentativas. Use
    `retry_if_exception_type` com as falhas transitórias, como no exemplo.

!!! warning "Retry dentro de retry multiplica"
    Uma função com `@retry(stop=stop_after_attempt(4))` que usa uma sessão com
    `Retry(total=3)` do urllib3 pode fazer **16** requisições (4 × 4) e somar os
    dois backoffs. Escolha **uma** camada para repetir: o adapter para status
    HTTP, o tenacity para o resto.

!!! warning "`reraise=True`, ou o erro original some"
    Sem `reraise=True`, ao esgotar as tentativas o tenacity levanta
    `RetryError`, e o `except httpx.TransportError` de quem chama não pega mais
    nada. Decorator caseiro de retry que, ao esgotar, **loga e devolve `None`**
    é pior: a falha vira um valor vazio que segue pelo sistema.

!!! tip "Dentro do Celery, prefira o retry da task"
    Numa task do Celery, um `sleep` do tenacity prende o worker durante o
    backoff. O `autoretry_for` com `retry_backoff=True` (ou `self.retry`)
    devolve a task para a fila e libera o worker. Veja [Celery](../libs/celery.md).

!!! danger "URL vinda do usuário é SSRF"
    `fetch_site_title` busca uma URL que o autor digitou. Se qualquer leitor
    pudesse informar a URL, ele faria o **seu servidor** acessar
    `http://169.254.169.254/` (metadados da nuvem) ou serviços internos. Só
    busque URL de quem você confia, ou valide o host resolvido contra IPs
    privados antes de buscar.

Combina com: [httpx](#2-httpx-adaptador-com-erro-de-dominio) (repita só
`NewsletterUnavailableError`, nunca `NewsletterRejectedError`) e
[requests](#1-requests-sessao-com-timeout-e-retry-de-verdade).

### 4. zeep — cliente SOAP sem baixar o WSDL a cada chamada

!!! quote "📖 Documentação oficial"
    - [Zeep](https://docs.python-zeep.org/en/master/)
    - [Transports e cache](https://docs.python-zeep.org/en/master/transport.html)

Muito órgão público, banco e sistema legado ainda expõe só **SOAP** com um WSDL.
O `zeep` lê o WSDL e gera os métodos: `client.service.PublishArticle(...)`. A
receita resolve o erro mais caro: criar o `Client` a cada chamada.

```bash
uv add zeep
```

Para descobrir as operações e os tipos que o WSDL declara:

```bash
uv run python -m zeep https://parceiro.example/syndication?wsdl
```

```python
# config/settings.py
import os

SYNDICATION_WSDL: str = os.environ.get(
    "SYNDICATION_WSDL",
    "https://parceiro.example/syndication?wsdl",
)
```

```python
# apps/blog/integrations/syndication.py
from functools import cache
from typing import Any

import requests
from django.conf import settings
from zeep import Client, Settings
from zeep.cache import SqliteCache
from zeep.exceptions import Fault, TransportError
from zeep.helpers import serialize_object
from zeep.transports import Transport

from apps.blog.models import Post

WSDL_CACHE_SECONDS: int = 60 * 60 * 24


class SyndicationError(Exception):
    """The partner portal refused or could not receive the post."""


@cache
def get_client() -> Client:
    """Build the SOAP client once per process.

    Building a ``Client`` downloads and parses the WSDL and every XSD it
    imports. The SQLite cache keeps those documents across restarts, and
    ``functools.cache`` keeps the parsed client for the life of the process.

    Returns:
        The ready SOAP client.
    """
    transport = Transport(
        cache=SqliteCache(
            path=str(settings.BASE_DIR / "zeep-cache.sqlite3"),
            timeout=WSDL_CACHE_SECONDS,
        ),
        timeout=10,
        operation_timeout=30,
    )
    return Client(
        settings.SYNDICATION_WSDL,
        transport=transport,
        settings=Settings(strict=True, xml_huge_tree=False),
    )


def syndicate(post: Post) -> dict[str, Any]:
    """Send a published post to the partner portal.

    Args:
        post: The published post.

    Returns:
        The portal's answer as plain dicts and lists, safe to store in a
        ``JSONField`` or to log.

    Raises:
        SyndicationError: If the portal answers a SOAP fault, an HTTP error,
            or cannot be reached.
    """
    try:
        result = get_client().service.PublishArticle(
            title=post.title,
            body=post.body,
            path=post.get_absolute_url(),
        )
    except Fault as exc:
        raise SyndicationError(f"Portal refused the post: {exc.message}") from exc
    except (TransportError, requests.RequestException) as exc:
        raise SyndicationError("Portal unreachable.") from exc
    return serialize_object(result, dict)
```

!!! danger "`operation_timeout` é `None` por padrão"
    No `Transport` do zeep, `timeout` vale só para **baixar o WSDL e os XSD** (e o
    padrão é 300 s). O tempo das **chamadas** é o `operation_timeout`, e o padrão
    é **sem limite**. Um servidor SOAP lento prende o worker para sempre. Declare
    os dois, sempre.

!!! warning "Um `Client` por chamada baixa o WSDL toda vez"
    O padrão ingênuo é uma função `soap_client()` que devolve `Client(wsdl)` e é
    chamada em cada consulta. Cada chamada baixa e analisa o WSDL inteiro, e os
    XSD que ele importa: segundos de latência e uma dependência do servidor do
    parceiro para **começar**. Crie uma vez (`functools.cache`) e ligue o cache de
    disco.

!!! warning "Versão antiga de zeep é dívida"
    Projetos antigos carregam `zeep==3.x` (de 2019) porque "funciona". A série
    4.x roda nos Pythons atuais e traz os padrões seguros de XML
    (`forbid_entities=True`). Se o upgrade quebra, quase sempre é um WSDL fora do
    padrão: `Settings(strict=False)` resolve, mas só **naquele** cliente.

!!! tip "Resposta é objeto do zeep, não dict"
    O retorno é um objeto gerado a partir do XSD. Para salvar em `JSONField`,
    logar ou comparar em teste, use `serialize_object(result, dict)`. Quando o
    serviço devolve **XML dentro de um campo string** (acontece), analise esse
    XML com `defusedxml`, nunca com o `xml.etree` da stdlib.

!!! tip "WSDL versionado no repositório"
    Se o servidor do parceiro cai, o `Client` nem é criado. Guarde uma cópia do
    WSDL (e dos XSD) no repositório e aponte `SYNDICATION_WSDL` para o caminho
    local. O endereço do serviço vem de dentro do WSDL, então as chamadas vão
    para o servidor certo. Para depurar o XML trocado, use o `HistoryPlugin`.

!!! note "Certificado de cliente"
    Serviço de banco costuma exigir TLS mútuo. Monte uma `requests.Session` com
    `session.cert = ("cliente.crt", "cliente.key")` e passe para o
    `Transport(session=session, ...)`.

Combina com: [tenacity](#3-tenacity-repetir-com-limite-e-com-criterio) para
repetir só falhas de transporte (nunca `Fault`) e o [Celery](../libs/celery.md),
porque SOAP lento não pode ficar no caminho da requisição.

### 5. django-storages + boto3 — anexos públicos e privados no S3

!!! quote "📖 Documentação oficial"
    - [django-storages: Amazon S3](https://django-storages.readthedocs.io/en/latest/backends/amazon-S3.html)
    - [Boto3: presigned URLs](https://boto3.amazonaws.com/v1/documentation/api/latest/guide/s3-presigned-urls.html)

O `STORAGES` e a API de um storage estão em [Storages](../referencia/storages.md).
A receita de produção separa **dois** storages no mesmo bucket: um público (capa,
miniatura) e um privado (anexo só para quem pode ver), cada um com seu prefixo.

```bash
uv add "django-storages[s3]"
```

O extra `[s3]` instala o `boto3`.

```python
# config/settings.py
import os
from pathlib import Path

USE_S3: bool = os.environ.get("DJANGO_USE_S3", "false") == "true"

if USE_S3:
    AWS_STORAGE_BUCKET_NAME: str = os.environ["AWS_STORAGE_BUCKET_NAME"]
    AWS_S3_REGION_NAME: str = os.environ["AWS_S3_REGION_NAME"]
    AWS_S3_SIGNATURE_VERSION: str = "s3v4"
    AWS_S3_FILE_OVERWRITE: bool = False
    AWS_QUERYSTRING_EXPIRE: int = 600
    STORAGES = {
        "default": {"BACKEND": "apps.blog.storages.PrivateMediaStorage"},
        "public": {"BACKEND": "apps.blog.storages.PublicMediaStorage"},
        "staticfiles": {
            "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
        },
    }
else:
    MEDIA_ROOT: Path = BASE_DIR / "media"
    MEDIA_URL: str = "/media/"
    STORAGES = {
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "public": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {
            "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
        },
    }
```

```python
# apps/blog/storages.py
from django.core.files.storage import Storage, storages
from storages.backends.s3 import S3Storage


class PublicMediaStorage(S3Storage):
    """Files anyone may read, served by plain, cacheable URLs."""

    location = "media/public"
    querystring_auth = False
    file_overwrite = False


class PrivateMediaStorage(S3Storage):
    """Files behind permission checks, served by short-lived signed URLs."""

    location = "media/private"
    querystring_auth = True
    file_overwrite = False


def public_storage() -> Storage:
    """Return the storage configured under the ``public`` alias.

    Fields receive this callable instead of a storage instance, so the
    migration records the function and stays the same in every environment.

    Returns:
        The public storage for the current settings.
    """
    return storages["public"]
```

O model de anexo entra no fim do `apps/blog/models.py`:

```python
# apps/blog/models.py
from django.db import models

from apps.blog.storages import public_storage
from apps.blog.validators import validate_attachment
from apps.core.models import TimeStampedModel


class PostAttachment(TimeStampedModel):
    """A file attached to a post, with an optional public preview.

    Attributes:
        post (Post): The post the file belongs to.
        file (FieldFile): The original, in private storage (the default),
            checked by ``validate_attachment`` (recipe 6).
        preview (FieldFile): A public thumbnail; empty when there is none.
    """

    post = models.ForeignKey(
        "blog.Post",
        on_delete=models.CASCADE,
        related_name="attachments",
    )
    file = models.FileField(
        upload_to="attachments/%Y/%m/",
        validators=[validate_attachment],
    )
    preview = models.FileField(
        upload_to="previews/%Y/%m/",
        storage=public_storage,
        blank=True,
    )

    class Meta:
        db_table = "blog_post_attachment"
        ordering = ["-created_at"]
```

A view confere a permissão e só então redireciona para a URL assinada, que
expira em 10 minutos. Registre-a no `apps/blog/urls.py` com
`path("attachments/<int:pk>/", download_attachment, name="attachment-download")`:

```python
# apps/blog/attachments.py
from typing import Any

from django.contrib.auth.decorators import login_required
from django.core.files.storage import storages
from django.http import HttpRequest, HttpResponseRedirect
from django.shortcuts import get_object_or_404

from apps.blog.models import PostAttachment

MAX_UPLOAD_BYTES: int = 10 * 1024 * 1024


@login_required
def download_attachment(request: HttpRequest, pk: int) -> HttpResponseRedirect:
    """Redirect an allowed reader to a short-lived URL of the private file.

    Args:
        request: The current request.
        pk: The attachment id.

    Returns:
        A redirect to the signed URL; it expires after
        ``AWS_QUERYSTRING_EXPIRE`` seconds.
    """
    attachment = get_object_or_404(
        PostAttachment,
        pk=pk,
        post__author__user=request.user,
    )
    return HttpResponseRedirect(attachment.file.url)


def presigned_upload(key: str) -> dict[str, Any]:
    """Let the browser upload straight to S3, without passing through Django.

    django-storages has no API for presigned *uploads*, so this drops to boto3,
    reusing the storage's own client, bucket and prefix.

    Args:
        key: The object name, relative to the private storage prefix.

    Returns:
        The ``url`` and ``fields`` the browser must send in a multipart POST.
    """
    storage = storages["default"]
    client = storage.connection.meta.client
    return client.generate_presigned_post(
        Bucket=storage.bucket_name,
        Key=f"{storage.location}/{key}",
        Conditions=[["content-length-range", 1, MAX_UPLOAD_BYTES]],
        ExpiresIn=300,
    )
```

E nos testes, nada de S3 nem de disco: o `InMemoryStorage` do Django serve para
os dois aliases.

```python
# config/settings_test.py
from config.settings import *  # noqa: F403

STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
    "public": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
    },
}
NEWSLETTER_URL = ""
SPAM_CHECK_URL = ""
```

Aponte o pytest para ele no `pyproject.toml`:
`DJANGO_SETTINGS_MODULE = "config.settings_test"`.

!!! danger "No S3, `file_overwrite` é `True` por padrão"
    O `FileSystemStorage` acrescenta um sufixo quando o nome já existe. O
    `S3Storage`, por padrão, **sobrescreve**: dois usuários que sobem
    `contrato.pdf` no mesmo dia, com o mesmo `upload_to`, ficam com um arquivo
    só, o do segundo. Os projetos que já passaram por isso declaram
    `AWS_S3_FILE_OVERWRITE = False` no settings **e** `file_overwrite = False`
    em cada classe.

!!! warning "ACL pública num bucket novo dá erro"
    Buckets criados hoje vêm com ACLs desligadas (Object Ownership: *bucket
    owner enforced*). `default_acl = "public-read"` faz todo upload falhar com
    `AccessControlListNotSupported`. Deixe `default_acl` em `None` e torne o
    prefixo `media/public/` público por **bucket policy** (ou, melhor, por uma
    CDN na frente).

!!! warning "Use a API do storage, não um `boto3.client` à mão"
    Em código antigo aparece `boto3.client("s3", aws_access_key_id=...,
    aws_secret_access_key=...)` com um `if settings.DEBUG:` que lê do disco. São
    dois caminhos de código, credencial espalhada e um que nunca roda em dev.
    `storages["default"].open(name)` funciona igual no disco, no S3 e no
    `InMemoryStorage`. Desça para o boto3 só no que o storage não tem (upload
    pré-assinado, cópia entre buckets), e pelo `storage.connection` dele.

!!! tip "`storage=` recebe uma função"
    Passar a **instância** (`storage=PublicMediaStorage()`) grava a classe na
    migration, e o dev (com disco) e a produção (com S3) brigam por migration
    nova. Com o callable `public_storage`, a migration guarda só a função, e o
    `STORAGES` de cada ambiente decide.

!!! tip "Credenciais: deixe o boto3 achar sozinho"
    Sem `AWS_ACCESS_KEY_ID` no settings, o boto3 segue a cadeia padrão: variável
    de ambiente, perfil, papel IAM da máquina ou do container. Em produção na
    AWS, um papel IAM com acesso **só** ao bucket é melhor que chave fixa.

!!! note "URL assinada tem prazo"
    Uma página em cache com `attachment.file.url` dentro para de funcionar quando
    a assinatura expira. Não guarde em cache, por mais tempo que
    `AWS_QUERYSTRING_EXPIRE`, HTML que contém URL privada.

!!! note "Nome novo da classe"
    Desde a versão 1.14, a classe é `storages.backends.s3.S3Storage`. O caminho
    antigo, `storages.backends.s3boto3.S3Boto3Storage`, ainda funciona e aparece
    em muito código.

Combina com: [python-magic](#6-python-magic-o-tipo-real-do-arquivo) para
validar o anexo antes de salvar, e com o
[stack de produção](../libs/production-stack.md) (WhiteNoise para os estáticos).

### 6. python-magic — o tipo real do arquivo

!!! quote "📖 Documentação oficial"
    - [python-magic](https://github.com/ahupp/python-magic)

A extensão do nome e o `Content-Type` do upload são o que o **cliente** diz. O
`python-magic` lê os primeiros bytes do arquivo e diz o que ele **é**, usando a
`libmagic` (a mesma do comando `file`).

```bash
sudo apt-get install -y libmagic1
uv add python-magic
```

```python
# apps/blog/validators.py
from pathlib import Path

import magic
from django.core.exceptions import ValidationError
from django.core.files import File

SNIFF_BYTES: int = 2048
ALLOWED_TYPES: dict[str, frozenset[str]] = {
    "application/pdf": frozenset({".pdf"}),
    "image/png": frozenset({".png"}),
    "image/jpeg": frozenset({".jpg", ".jpeg"}),
}


def validate_attachment(file: File) -> None:
    """Accept only PDF, PNG and JPEG files whose extension matches the content.

    Only the first bytes are read, and the file is rewound afterwards, so the
    storage still saves it whole.

    Args:
        file: The uploaded file.

    Raises:
        ValidationError: If the detected type is not allowed, or the extension
            does not match it.
    """
    file.seek(0)
    head = file.read(SNIFF_BYTES)
    file.seek(0)
    mime = magic.from_buffer(head, mime=True)
    extensions = ALLOWED_TYPES.get(mime)
    if extensions is None:
        raise ValidationError(
            "Files of type %(mime)s are not accepted.",
            code="unsupported_type",
            params={"mime": mime},
        )
    if Path(file.name or "").suffix.lower() not in extensions:
        raise ValidationError(
            "The file extension does not match its content (%(mime)s).",
            code="extension_mismatch",
            params={"mime": mime},
        )
```

O campo `file` do `PostAttachment` (receita 5) já declara
`validators=[validate_attachment]`. Validators de campo rodam no `full_clean()`,
ou seja, em todo `ModelForm` e `ModelSerializer` que usa o model.

```python
# apps/blog/tests/test_validators.py
import pytest
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.blog.validators import validate_attachment

PDF_BYTES = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"


def test_real_pdf_passes_and_stays_whole() -> None:
    """A PDF named .pdf passes, and the file is rewound for the storage."""
    upload = SimpleUploadedFile("guia.pdf", PDF_BYTES)

    validate_attachment(upload)

    assert upload.read() == PDF_BYTES


def test_html_renamed_to_pdf_is_rejected() -> None:
    """The extension lies; the content wins."""
    upload = SimpleUploadedFile("guia.pdf", b"<html><script>alert(1)</script></html>")

    with pytest.raises(ValidationError) as excinfo:
        validate_attachment(upload)

    assert excinfo.value.code == "unsupported_type"


def test_pdf_named_png_is_rejected() -> None:
    """Allowed content with the wrong extension is still refused."""
    upload = SimpleUploadedFile("foto.png", PDF_BYTES)

    with pytest.raises(ValidationError) as excinfo:
        validate_attachment(upload)

    assert excinfo.value.code == "extension_mismatch"
```

!!! warning "Leia só o começo, e volte o ponteiro"
    O código comum em produção é `magic.from_buffer(upload.read(), mime=True)`.
    Isso carrega o arquivo **inteiro** na memória (um upload de 2 GB vira 2 GB de
    RAM) e deixa o ponteiro no fim. O Django volta o ponteiro ao salvar, mas o
    próximo código que ler o arquivo (Pillow, um parser) recebe vazio. Os
    primeiros 2048 bytes bastam para a `libmagic`, e o `seek(0)` deixa o arquivo
    como estava.

!!! danger "Compare com uma lista fechada, não com `in`"
    `if "pdf" not in mime` aceita qualquer tipo que contenha "pdf" no nome. Use
    um dicionário de tipos permitidos, com o valor **exato**, e confira também se
    a extensão combina: é a extensão que decide como o navegador abre o arquivo
    depois.

!!! warning "A `libmagic` é do sistema, não do Python"
    O `python-magic` é só a ponte. Sem a `libmagic` instalada, o `import magic`
    falha com `failed to find libmagic`. No Dockerfile, `apt-get install -y
    libmagic1`; no macOS, `brew install libmagic`. E cuidado com o nome: `uv add
    magic` instala **outro** pacote.

!!! note "O nome do tipo muda entre versões da `libmagic`"
    O mesmo XML sai como `text/xml` numa versão e `application/xml` em outra.
    Se você aceita XML, aceite os dois. E para **ler** XML de upload, use
    `defusedxml`: o parser da stdlib não protege contra entidades maliciosas.

!!! note "Tipo certo não é arquivo seguro"
    O `python-magic` diz que é um PDF, não que é um PDF inofensivo. Limite o
    tamanho (veja [Upload de arquivos](../referencia/file-uploads.md)), sirva
    anexos com `Content-Disposition: attachment` e, onde o risco pede, passe por
    um antivírus. A lib não tem release desde 2022: é estável, mas fixe a versão.

Combina com: [django-storages](#5-django-storages-boto3-anexos-publicos-e-privados-no-s3)
(o validator roda antes do upload para o S3) e [Validators](../referencia/validators.md).

## Recap

- **Timeout sempre**: o `requests` não tem padrão, o `operation_timeout` do zeep
  também não. Uma fábrica de sessão resolve de uma vez.
- **Retry com critério**: só falha transitória, só método idempotente, com
  `stop`, com `reraise=True`, e numa camada só.
- **Adaptador por serviço**: o resto do projeto vê exceções de domínio, e
  "fora do ar" é diferente de "recusou".
- **Teste sem rede**: `MockTransport` no `httpx`, URLs vazias no settings de
  teste, `InMemoryStorage` para arquivos.
- **SOAP**: um `Client` por processo, WSDL em cache ou versionado.
- **S3**: storage público e privado separados, `file_overwrite = False`, sem ACL,
  `storage=` com callable, boto3 só para o que falta.
- **Upload**: tipo real pelos primeiros bytes, lista fechada, extensão
  coerente, ponteiro de volta ao início.

Voltar para [Receitas](index.md).
