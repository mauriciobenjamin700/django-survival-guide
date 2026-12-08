# External integration recipes: HTTP, SOAP, files and types

Every production Django system talks to someone outside: a moderation API, a
newsletter provider, an old SOAP service, an S3 bucket. The
[external APIs reference](../referencia/external-apis.md) teaches the basics of
`requests` and `httpx`. This page gathers the recipes that survived the real
world and the traps that only show up when the **other side** fails at three in
the morning. 🌙

!!! quote "Think like a child 🧒"
    Ordering pizza by phone looks simple. But sometimes nobody picks up,
    sometimes the line drops in the middle of the order, sometimes **two pizzas**
    arrive because you called again. Whoever has ordered a lot of pizza learned:
    wait a maximum time, call again only if the order was not taken down, write
    down the order number and check that what arrived really is pizza. This page
    is that little notebook.

## Use case

The blog in the `example/` project (`Post`, `Author`, `Tag`, `Comment`) is going
to depend on outside services:

- every **comment** goes through a paid spam-detection API;
- when a post is **published**, a newsletter provider notifies subscribers;
- the author card shows the **title of the author's website**, fetched with
  controlled retries;
- an old partner portal receives the posts over **SOAP**;
- post **attachments** go to S3, some public and some private;
- an attachment upload must check the file's **real type**.

Each item becomes a recipe below. The clients live in
`apps/blog/integrations/`, one module per external service.

## Recipes

### 1. requests — a session with real timeouts and retries

!!! quote "📖 Official documentation"
    - [Requests](https://requests.readthedocs.io/en/latest/)
    - [Advanced usage: Transport adapters](https://requests.readthedocs.io/en/latest/user/advanced/#transport-adapters)
    - [urllib3 `Retry`](https://urllib3.readthedocs.io/en/stable/reference/urllib3.util.html#urllib3.util.Retry)

`requests` has no default timeout: without `timeout=`, a call can wait
**forever**. The recipe is a session factory that comes out with timeout and
retries already configured, so nobody forgets.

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

Now the spam API client. Every lookup is **paid**, so the result goes to the
cache and the same text is never charged twice:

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

!!! danger "`verify=False` does not fix a certificate error"
    In production it is common to find `urllib3.disable_warnings()` at the top
    of a module and `verify=False` on every call, because one day the partner's
    certificate failed. That turns off the check of **who** is on the other
    side: a man-in-the-middle reads the token and alters the response, and the
    warning that would have reported it was silenced. If the partner uses its
    own CA, point at it: `session.verify = "/path/partner-ca.pem"`.

!!! warning "Retrying a `POST` duplicates things"
    urllib3's `Retry` only repeats `GET`, `HEAD`, `PUT`, `DELETE`, `OPTIONS` and
    `TRACE` by default, on purpose. Projects override
    `allowed_methods=["POST"]` to "make it more robust" around an authentication
    or a payment. If the server received the `POST` and the response got lost,
    the retry **creates it again**. Repeat a `POST` only when the API accepts an
    idempotency key.

!!! warning "A `401` is not solved by trying again"
    Seeing `401` in `status_forcelist` is the sign of an expired token handled by
    brute force. Retries are for **transient** failures (`429`, `502`, `503`,
    `504`). An expired token is solved by renewing it and repeating **once**.

!!! tip "The `(connect, read)` tuple"
    The first number limits the time to **open** the connection, and it should
    be short (if the host does not answer in 3 s, it will not answer). The
    second limits each **read**. An OCR or a slow report may need `(10, 600)`,
    but that must be explicit on that call, never the project default.

!!! tip "Paid API? Keep the answer"
    The pattern seen in production for paid lookups (registry data, credit,
    spam) is to store the result with a **maximum age**: the cache for short
    answers, a table with `updated_at` for those that are good for weeks. Clients
    of this kind of API usually limit lookups per second, and the cache also
    protects that limit.

!!! note "SOCKS proxy"
    Partners that only allow one fixed IP are common. The `requests[socks]`
    extra accepts `session.proxies = {"https": "socks5h://host:port"}`. The `h`
    at the end makes DNS resolve on the proxy side.

Pairs with: [tenacity](#3-tenacity-retry-with-a-limit-and-a-criterion) when
retrying depends on more than the HTTP status, and the
[external APIs reference](../referencia/external-apis.md) for mocks in tests.

### 2. httpx — an adapter with domain errors

!!! quote "📖 Official documentation"
    - [HTTPX](https://www.python-httpx.org/)
    - [Timeouts](https://www.python-httpx.org/advanced/timeouts/)
    - [Transports (MockTransport)](https://www.python-httpx.org/advanced/transports/)

`httpx` has a default timeout (5 s) and the same API in sync and async. The
production recipe is the **adapter**: one class per external service that
speaks HTTP inside and hands the rest of the project only **domain
exceptions**. Callers do not import `httpx`, and a provider being down never
turns into a `500`.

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

The test does not touch the network: `httpx`'s own `MockTransport` plays the
provider.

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

!!! danger "A provider that is down is not an operation that failed"
    Split **"I could not talk to it"** (`NewsletterUnavailableError`) from **"I
    talked to it and it refused"** (`NewsletterRejectedError`). In a payment
    gateway, treating a timeout as "payment declined" cancels an order that may
    be **paid** on the other side. A network failure leaves the state as it is
    and schedules another attempt; only an explicit refusal changes the state.

!!! warning "Blank the URLs in the test settings"
    A development `.env` with `NEWSLETTER_URL` filled in makes a test that forgot
    the mock call the **real** service. If the service is paid, you pay for the
    test. In the test settings, blank the URLs and tokens of every integration
    (`NEWSLETTER_URL = ""`). A test without a mock then fails with
    `NewsletterUnavailableError`, which is what you want to see.

!!! tip "Money in JSON: `parse_float=Decimal`"
    A provider that answers `19.99` sends a `float`. Converting with
    `Decimal(19.99)` inherits the floating-point error (`19.989999...`). Read
    the body as `Decimal` from the start: `response.json(parse_float=Decimal)`.
    `httpx` forwards the arguments to `json.loads`.

!!! tip "When to move to `httpx.AsyncClient`"
    In a sync view and in a Celery task, the sync client is enough.
    `AsyncClient` pays off when you need **several** calls in parallel inside an
    async view. See
    [Async with httpx](../referencia/external-apis.md#async-with-httpxasyncclient).

Pairs with: [tenacity](#3-tenacity-retry-with-a-limit-and-a-criterion) to
retry only `NewsletterUnavailableError`, and [Celery](../libs/celery.md) to take
the call out of the request.

### 3. tenacity — retry with a limit and a criterion

!!! quote "📖 Official documentation"
    - [Tenacity](https://tenacity.readthedocs.io/en/latest/)
    - [Repository](https://github.com/jd/tenacity)

urllib3's `Retry` decides by **HTTP status**. When the criterion is something
else (an exception of yours, a body that says "try again", an SDK that is not
HTTP), use `tenacity`. The recipe fetches the title of the author's website for
the byline card.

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

In tests, nobody wants to wait for the backoff. `retry_with` creates a copy of
the function with another policy:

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

!!! danger "A bare `@retry` retries forever"
    tenacity's plain `@retry` **has no `stop`**: it retries without limit and,
    without `wait`, without pause. In production it shows up in crawler commands
    and tasks, and the process gets stuck in a silent loop hammering the same
    server. Always declare `stop=` and `wait=`.

!!! warning "Choose what to retry"
    Without `retry=`, tenacity retries **any** exception, including `KeyError`
    and `TypeError`, which are your bugs and will fail the same way on all four
    attempts. Use `retry_if_exception_type` with the transient failures, as in
    the example.

!!! warning "Retry inside retry multiplies"
    A function with `@retry(stop=stop_after_attempt(4))` that uses a session with
    urllib3's `Retry(total=3)` can make **16** requests (4 × 4) and add up both
    backoffs. Pick **one** layer to retry: the adapter for HTTP statuses,
    tenacity for the rest.

!!! warning "`reraise=True`, or the original error disappears"
    Without `reraise=True`, when the attempts run out tenacity raises
    `RetryError`, and the caller's `except httpx.TransportError` no longer
    catches anything. A home-grown retry decorator that, once exhausted, **logs
    and returns `None`** is worse: the failure becomes an empty value that flows
    through the system.

!!! tip "Inside Celery, prefer the task's retry"
    In a Celery task, a tenacity `sleep` holds the worker during the backoff.
    `autoretry_for` with `retry_backoff=True` (or `self.retry`) puts the task
    back on the queue and frees the worker. See [Celery](../libs/celery.md).

!!! danger "A user-supplied URL is SSRF"
    `fetch_site_title` fetches a URL the author typed. If any reader could
    supply the URL, they would make **your server** hit
    `http://169.254.169.254/` (cloud metadata) or internal services. Only fetch
    URLs from people you trust, or check the resolved host against private IPs
    before fetching.

Pairs with: [httpx](#2-httpx-an-adapter-with-domain-errors) (retry only
`NewsletterUnavailableError`, never `NewsletterRejectedError`) and
[requests](#1-requests-a-session-with-real-timeouts-and-retries).

### 4. zeep — a SOAP client that does not download the WSDL on every call

!!! quote "📖 Official documentation"
    - [Zeep](https://docs.python-zeep.org/en/master/)
    - [Transports and caching](https://docs.python-zeep.org/en/master/transport.html)

Many government agencies, banks and legacy systems still expose only **SOAP**
with a WSDL. `zeep` reads the WSDL and generates the methods:
`client.service.PublishArticle(...)`. The recipe fixes the most expensive
mistake: creating the `Client` on every call.

```bash
uv add zeep
```

To discover the operations and types the WSDL declares:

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

!!! danger "`operation_timeout` is `None` by default"
    In zeep's `Transport`, `timeout` only applies to **downloading the WSDL and
    the XSDs** (and the default is 300 s). The time for **calls** is
    `operation_timeout`, and the default is **no limit**. A slow SOAP server
    holds the worker forever. Always set both.

!!! warning "One `Client` per call downloads the WSDL every time"
    The naive pattern is a `soap_client()` function that returns `Client(wsdl)`
    and is called on every lookup. Each call downloads and parses the whole
    WSDL, plus the XSDs it imports: seconds of latency and a dependency on the
    partner's server just to **start**. Create it once (`functools.cache`) and
    turn on the disk cache.

!!! warning "An old zeep is debt"
    Old projects carry `zeep==3.x` (from 2019) because "it works". The 4.x series
    runs on current Pythons and brings safe XML defaults
    (`forbid_entities=True`). If the upgrade breaks, it is almost always a
    non-standard WSDL: `Settings(strict=False)` solves it, but only in **that**
    client.

!!! tip "The response is a zeep object, not a dict"
    The return value is an object generated from the XSD. To store it in a
    `JSONField`, log it or compare it in a test, use
    `serialize_object(result, dict)`. When the service returns **XML inside a
    string field** (it happens), parse that XML with `defusedxml`, never with the
    stdlib's `xml.etree`.

!!! tip "WSDL versioned in the repository"
    If the partner's server is down, the `Client` is not even created. Keep a
    copy of the WSDL (and the XSDs) in the repository and point
    `SYNDICATION_WSDL` at the local path. The service address comes from inside
    the WSDL, so calls go to the right server. To debug the exchanged XML, use
    the `HistoryPlugin`.

!!! note "Client certificate"
    Bank services often require mutual TLS. Build a `requests.Session` with
    `session.cert = ("client.crt", "client.key")` and pass it to
    `Transport(session=session, ...)`.

Pairs with: [tenacity](#3-tenacity-retry-with-a-limit-and-a-criterion) to
retry only transport failures (never a `Fault`) and [Celery](../libs/celery.md),
because slow SOAP cannot sit in the request path.

### 5. django-storages + boto3 — public and private attachments on S3

!!! quote "📖 Official documentation"
    - [django-storages: Amazon S3](https://django-storages.readthedocs.io/en/latest/backends/amazon-S3.html)
    - [Boto3: presigned URLs](https://boto3.amazonaws.com/v1/documentation/api/latest/guide/s3-presigned-urls.html)

`STORAGES` and the storage API are in [Storages](../referencia/storages.md). The
production recipe splits **two** storages in the same bucket: a public one
(cover, thumbnail) and a private one (an attachment only for those allowed to
see it), each with its own prefix.

```bash
uv add "django-storages[s3]"
```

The `[s3]` extra installs `boto3`.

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

The attachment model goes at the end of `apps/blog/models.py`:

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

The view checks permission and only then redirects to the signed URL, which
expires in 10 minutes. Register it in `apps/blog/urls.py` with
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

And in tests, no S3 and no disk: Django's `InMemoryStorage` serves both aliases.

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

Point pytest at it in `pyproject.toml`:
`DJANGO_SETTINGS_MODULE = "config.settings_test"`.

!!! danger "On S3, `file_overwrite` is `True` by default"
    `FileSystemStorage` appends a suffix when the name already exists.
    `S3Storage`, by default, **overwrites**: two users who upload `contract.pdf`
    on the same day, with the same `upload_to`, end up with a single file, the
    second one's. Projects that have been through this declare
    `AWS_S3_FILE_OVERWRITE = False` in settings **and** `file_overwrite = False`
    on each class.

!!! warning "A public ACL on a new bucket fails"
    Buckets created today come with ACLs disabled (Object Ownership: *bucket
    owner enforced*). `default_acl = "public-read"` makes every upload fail with
    `AccessControlListNotSupported`. Leave `default_acl` as `None` and make the
    `media/public/` prefix public through a **bucket policy** (or, better, a CDN
    in front).

!!! warning "Use the storage API, not a hand-made `boto3.client`"
    Older code has `boto3.client("s3", aws_access_key_id=...,
    aws_secret_access_key=...)` with an `if settings.DEBUG:` that reads from
    disk. That is two code paths, scattered credentials and one path that never
    runs in dev. `storages["default"].open(name)` works the same on disk, on S3
    and on `InMemoryStorage`. Drop down to boto3 only for what the storage lacks
    (presigned uploads, cross-bucket copies), and through its
    `storage.connection`.

!!! tip "`storage=` takes a function"
    Passing the **instance** (`storage=PublicMediaStorage()`) writes the class
    into the migration, and dev (with disk) and production (with S3) fight over
    new migrations. With the `public_storage` callable, the migration only keeps
    the function, and each environment's `STORAGES` decides.

!!! tip "Credentials: let boto3 find them"
    Without `AWS_ACCESS_KEY_ID` in settings, boto3 follows the default chain:
    environment variable, profile, IAM role of the machine or container. In
    production on AWS, an IAM role with access to **only** the bucket beats a
    fixed key.

!!! note "A signed URL has a deadline"
    A cached page with `attachment.file.url` inside stops working when the
    signature expires. Do not cache HTML that contains a private URL for longer
    than `AWS_QUERYSTRING_EXPIRE`.

!!! note "The class's new name"
    Since version 1.14, the class is `storages.backends.s3.S3Storage`. The old
    path, `storages.backends.s3boto3.S3Boto3Storage`, still works and shows up in
    a lot of code.

Pairs with: [python-magic](#6-python-magic-the-files-real-type) to validate the
attachment before saving it, and the
[production stack](../libs/production-stack.md) (WhiteNoise for static files).

### 6. python-magic — the file's real type

!!! quote "📖 Official documentation"
    - [python-magic](https://github.com/ahupp/python-magic)

The file name's extension and the upload's `Content-Type` are what the
**client** says. `python-magic` reads the first bytes of the file and tells you
what it **is**, using `libmagic` (the same one behind the `file` command).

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

The `file` field of `PostAttachment` (recipe 5) already declares
`validators=[validate_attachment]`. Field validators run in `full_clean()`, that
is, in every `ModelForm` and `ModelSerializer` that uses the model.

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

!!! warning "Read only the start, and rewind"
    The common production code is `magic.from_buffer(upload.read(), mime=True)`.
    That loads the **whole** file into memory (a 2 GB upload becomes 2 GB of RAM)
    and leaves the pointer at the end. Django rewinds when saving, but the next
    code that reads the file (Pillow, a parser) gets nothing. The first 2048
    bytes are enough for `libmagic`, and `seek(0)` leaves the file as it was.

!!! danger "Compare against a closed list, not with `in`"
    `if "pdf" not in mime` accepts any type that contains "pdf" in its name. Use
    a dictionary of allowed types, with the **exact** value, and also check that
    the extension matches: the extension decides how the browser opens the file
    later.

!!! warning "`libmagic` belongs to the system, not to Python"
    `python-magic` is only the bridge. Without `libmagic` installed,
    `import magic` fails with `failed to find libmagic`. In the Dockerfile,
    `apt-get install -y libmagic1`; on macOS, `brew install libmagic`. And mind
    the name: `uv add magic` installs **another** package.

!!! note "The type name changes between `libmagic` versions"
    The same XML comes out as `text/xml` in one version and `application/xml` in
    another. If you accept XML, accept both. And to **read** uploaded XML, use
    `defusedxml`: the stdlib parser does not protect against malicious
    entities.

!!! note "The right type is not a safe file"
    `python-magic` says it is a PDF, not that it is a harmless PDF. Limit the
    size (see [File uploads](../referencia/file-uploads.md)), serve attachments
    with `Content-Disposition: attachment` and, where the risk calls for it, run
    an antivirus. The library has had no release since 2022: it is stable, but
    pin the version.

Pairs with: [django-storages](#5-django-storages-boto3-public-and-private-attachments-on-s3)
(the validator runs before the upload to S3) and
[Validators](../referencia/validators.md).

## Recap

- **Always a timeout**: `requests` has no default, and neither does zeep's
  `operation_timeout`. A session factory solves it once.
- **Retry with a criterion**: only transient failures, only idempotent methods,
  with `stop`, with `reraise=True`, and in a single layer.
- **One adapter per service**: the rest of the project sees domain exceptions,
  and "down" is different from "refused".
- **Tests without network**: `MockTransport` in `httpx`, blank URLs in the test
  settings, `InMemoryStorage` for files.
- **SOAP**: one `Client` per process, WSDL cached or versioned.
- **S3**: separate public and private storages, `file_overwrite = False`, no
  ACL, `storage=` with a callable, boto3 only for what is missing.
- **Uploads**: real type from the first bytes, a closed list, a matching
  extension, the pointer back at the start.

Back to [Recipes](index.md).
