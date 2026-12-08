# API recipes: DRF and its crew in production

The [DRF](../advanced/drf.md) and [DRF in depth](../advanced/drf-advanced.md)
pages teach **how** each piece works. This page is something else: it is the
notebook of people who already shipped Django APIs to production and tripped on
the same stones. Each recipe takes one library from the API kit, shows the
configuration that survives the real world and lists the traps that only show
up after the deploy. 🚀

!!! quote "Think like a child 🧒"
    Knowing how to build a soapbox cart is one thing. Knowing that the **front
    wheel comes off on the way down** is another — and only those who already
    rode down the hill know it. The DRF pages teach you to build the cart. This
    page is the note from your older sibling: "tighten this screw here, or you
    will scrape your knee".

## Use case

The blog in the `example/` project (`Post`, `Author`, `Tag`, `Comment`) already
has a DRF API. Now it is going to grow:

- the React front needs to list posts with **filtering, search and pagination**
  without choking the database;
- an **external partner** will pull the published posts with a token, and only
  that partner;
- the front wants **TypeScript types generated** from the OpenAPI schema, with
  no names that change by themselves;
- comments move to `/api/posts/<slug>/comments/`;
- readers can **bookmark** a post **or** a comment;
- the front runs on another origin during development.

Each request becomes a recipe below.

## Recipes

### 1. djangorestframework — the API contract in one place

!!! quote "📖 Official documentation"
    - [Django REST framework](https://www.django-rest-framework.org/)
    - [Pagination](https://www.django-rest-framework.org/api-guide/pagination/)
    - [Exceptions](https://www.django-rest-framework.org/api-guide/exceptions/)

The `REST_FRAMEWORK` setting is the **default contract** of the whole API. In
production, the projects that age well settle three things there: pagination
with a ceiling, a single error format and minimal authentication.

```bash
uv add djangorestframework
```

```python
# config/settings.py
REST_FRAMEWORK: dict[str, object] = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticatedOrReadOnly",
    ],
    "DEFAULT_PAGINATION_CLASS": "apps.core.api.pagination.BlogPagination",
    "EXCEPTION_HANDLER": "apps.core.api.errors.handle_api_error",
}
```

Pagination lives in `apps.core`, because every API app uses the same one:

```python
# apps/core/api/pagination.py
from rest_framework.pagination import CursorPagination, PageNumberPagination


class BlogPagination(PageNumberPagination):
    """Page-number pagination whose page size the client may tune, up to a cap.

    Attributes:
        page_size: Items per page when the client does not ask for a size.
        page_size_query_param: Query parameter that lets the client pick a size.
        max_page_size: Hard ceiling, so ``?page_size=100000`` cannot dump a table.
    """

    page_size = 20
    page_size_query_param = "page_size"
    max_page_size = 100


class FeedPagination(CursorPagination):
    """Cursor pagination for endless feeds, which never runs ``COUNT(*)``.

    Attributes:
        page_size: Items per page.
        ordering: A stable, indexed ordering; the cursor encodes its last value.
    """

    page_size = 20
    ordering = "-created_at"
```

So does the error format. A business rule that refuses an operation becomes a
`DomainError`, with a **stable code** the front can test:

```python
# apps/core/api/errors.py
from typing import Any

from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import exception_handler


class DomainError(Exception):
    """A business rule refused the operation.

    Attributes:
        code: Stable machine-readable identifier the client can switch on.
        status_code: HTTP status the API answers with.
    """

    status_code: int = status.HTTP_409_CONFLICT

    def __init__(self, message: str, *, code: str) -> None:
        """Store the human message and the stable code.

        Args:
            message: Text safe to show to the end user.
            code: Identifier that never changes when the message is reworded.
        """
        super().__init__(message)
        self.code = code


def handle_api_error(exc: Exception, context: dict[str, Any]) -> Response | None:
    """Translate domain errors into one JSON shape, then defer to DRF.

    Args:
        exc: The exception raised by the view.
        context: DRF's handler context (view, request, args, kwargs).

    Returns:
        A response for known errors, or ``None`` so Django turns the rest
        into a ``500``.
    """
    if isinstance(exc, DomainError):
        return Response(
            {"code": exc.code, "detail": str(exc)},
            status=exc.status_code,
        )
    return exception_handler(exc, context)
```

Now two blog views using the pieces: publishing a post (which may be refused)
and a comment feed without `COUNT(*)`:

```python
# apps/blog/api/publishing.py
from django.shortcuts import get_object_or_404
from rest_framework import viewsets
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.blog.api.serializers import CommentSerializer, PostSerializer
from apps.blog.models import Comment, Post
from apps.core.api.errors import DomainError
from apps.core.api.pagination import FeedPagination


class PublishPostView(APIView):
    """Publish one of the logged-in author's drafts."""

    permission_classes = [IsAuthenticated]

    def post(self, request: Request, slug: str) -> Response:
        """Flip the post to published, refusing posts that already are.

        Args:
            request: The authenticated request.
            slug: The slug of the post to publish.

        Returns:
            The serialized post after publication.

        Raises:
            DomainError: If the post is already published.
        """
        post = get_object_or_404(Post, slug=slug, author__user=request.user)
        if post.is_published:
            raise DomainError(
                "This post is already published.",
                code="post_already_published",
            )
        post.status = Post.Status.PUBLISHED
        post.save()
        return Response(PostSerializer(post).data)


class CommentFeedViewSet(viewsets.ReadOnlyModelViewSet):
    """Endless feed of approved comments, newest first, plus their detail."""

    serializer_class = CommentSerializer
    pagination_class = FeedPagination
    queryset = Comment.objects.filter(is_approved=True).select_related("post")
```

The routes for these views go into the complete `urls.py` of
[recipe 5](#5-drf-nested-routers-comments-inside-the-post). The result:

```bash
curl -X POST http://127.0.0.1:8000/api/posts/ola-mundo/publish/ -b "sessionid=..."
# {"code": "post_already_published", "detail": "This post is already published."}

curl "http://127.0.0.1:8000/api/feed/comments/"
# {"next": "http://127.0.0.1:8000/api/feed/comments/?cursor=cD0y...", "previous": null, "results": [...]}
```

!!! warning "`max_page_size` is not optional"
    With `page_size_query_param` and **without** `max_page_size`, any client asks
    for `?page_size=1000000` and serializes the whole table in one response. In
    production the ceiling is commonly 100: a front that needs more asks for
    more pages.

!!! tip "Big table? The bottleneck is `COUNT(*)`"
    `PageNumberPagination` runs a `COUNT(*)` on every page to compute `count`
    and the number of pages. On a table with millions of rows and a filter, that
    `COUNT` costs more than the page. Large projects even write their own
    paginator that reads **one extra item** to know whether there is a next
    page. Before that, use the built-in one: `CursorPagination` counts nothing
    and stays stable when new rows arrive mid-read. The price is losing "jump to
    page 37".

!!! danger "Never turn on `BasicAuthentication` in production"
    `BasicAuthentication` accepts **username and password on every request**.
    That opens a silent brute-force surface: it skips the login screen and the
    lockout after failed attempts (like `django-axes`). In production the API
    authenticates by session or by token, never by password. If you need it for
    debugging, enable it only under `DEBUG`.

!!! tip "Stable error code, free-form message"
    The front tests `code == "post_already_published"`, not the text. So you can
    fix the sentence, translate the message or change the tone without breaking
    any client.

Pairs with: [django-filter](#3-django-filter-declarative-filters-that-do-not-leak-data)
to filter the page and [drf-spectacular](#4-drf-spectacular-a-stable-openapi-schema)
to document the error format.

### 2. djangorestframework-simplejwt — tokens only where needed

!!! quote "📖 Official documentation"
    - [Simple JWT](https://django-rest-framework-simplejwt.readthedocs.io/en/latest/)
    - [Settings](https://django-rest-framework-simplejwt.readthedocs.io/en/latest/settings.html)
    - [Repository](https://github.com/jazzband/djangorestframework-simplejwt)

The JWT basics (access/refresh pair, rotation) are in
[DRF in depth](../advanced/drf-advanced.md). The production recipe is about
**scope**: the external partner uses JWT, but the rest of the API keeps using
the session. Instead of turning JWT on for everything, you turn it on **per
view**.

```bash
uv add djangorestframework-simplejwt
```

```python
# config/settings.py
from datetime import timedelta

INSTALLED_APPS += ["rest_framework_simplejwt.token_blacklist"]

SIMPLE_JWT: dict[str, object] = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=15),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=7),
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
}
```

The `DEFAULT_AUTHENTICATION_CLASSES` from recipe 1 does **not** change: JWT is
not in it. Only the partner view declares that it accepts a token:

```python
# apps/blog/api/partners.py
from django.db.models import QuerySet
from rest_framework import viewsets
from rest_framework.permissions import IsAuthenticated
from rest_framework_simplejwt.authentication import JWTAuthentication

from apps.blog.api.serializers import PostSerializer
from apps.blog.models import Post


class PartnerPostViewSet(viewsets.ReadOnlyModelViewSet):
    """Published posts for external partners, reachable only with a JWT.

    The authentication classes are set here on purpose: the project default
    stays session-only, so a token never unlocks the rest of the API.
    """

    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]
    serializer_class = PostSerializer
    lookup_field = "slug"

    def get_queryset(self) -> QuerySet[Post]:
        """Return published posts with their author and tags preloaded.

        Returns:
            The published posts, ordered by id so partner syncs are stable.
        """
        return (
            Post.objects.published()
            .select_related("author")
            .prefetch_related("tags")
            .order_by("id")
        )
```

The token routes live in `config/urls.py`:

```python
# config/urls.py
from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import URLPattern, URLResolver, include, path
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

urlpatterns: list[URLPattern | URLResolver] = [
    path("admin/", admin.site.urls),
    path("login/", auth_views.LoginView.as_view(), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("api/token/", TokenObtainPairView.as_view(), name="token-obtain"),
    path("api/token/refresh/", TokenRefreshView.as_view(), name="token-refresh"),
    path("api/", include("apps.blog.api.urls", namespace="blog-api")),
    path("", include("apps.blog.urls", namespace="blog")),
]
```

Sometimes the token arrives **outside** DRF: in a Channels consumer, in a
command, in a server for another protocol. Do not decode the JWT by hand. Reuse
the same validation DRF uses:

```python
# apps/core/api/tokens.py
from django.contrib.auth.base_user import AbstractBaseUser
from rest_framework.exceptions import AuthenticationFailed
from rest_framework_simplejwt.authentication import JWTAuthentication


def user_from_token(raw_token: str) -> AbstractBaseUser | None:
    """Return the active user an access token belongs to.

    Reuses ``JWTAuthentication``, so signature, expiry, token type and the
    ``is_active`` check are exactly the ones the API applies.

    Args:
        raw_token: The encoded access token, without the ``Bearer`` prefix.

    Returns:
        The user, or ``None`` when the token is invalid, expired or belongs to
        an inactive or deleted user.
    """
    authenticator = JWTAuthentication()
    try:
        validated = authenticator.get_validated_token(raw_token.encode())
        return authenticator.get_user(validated)
    except AuthenticationFailed:
        return None
```

```bash
curl -X POST http://127.0.0.1:8000/api/token/ -d "username=ada&password=segredo123"
# {"refresh": "eyJ...", "access": "eyJ..."}

curl http://127.0.0.1:8000/api/partners/posts/ -H "Authorization: Bearer eyJ..."
# {"count": 3, "next": null, "previous": null, "results": [...]}
```

!!! danger "Session before JWT = a mysterious 403 on the front"
    If you **turn JWT on in the default** together with the session, order
    matters. DRF tries the classes in list order. With `SessionAuthentication`
    first, a browser that holds a `sessionid` (because someone opened the admin)
    is authenticated by the session, and the session **enforces CSRF**. The
    front's `POST`, which only sent the `Bearer`, gets `403 CSRF Failed` and JWT
    is never consulted. Put `JWTAuthentication` **before** the session, or keep
    the session only under `DEBUG`.

!!! warning "Unknown keys in `SIMPLE_JWT` are silently ignored"
    Settings copied from the old `djangorestframework-jwt` (`JWT_ALLOW_REFRESH`,
    `JWT_EXPIRATION_DELTA`) **raise no error**: simplejwt only reads the keys it
    knows. You think you configured something and nothing changed. Check every
    key against the settings page of the documentation.

!!! warning "A one-day access token is not an access token"
    In production you will find `ACCESS_TOKEN_LIFETIME = timedelta(days=1)` "so
    the front does not need to refresh". A leaked access token is valid all day,
    and a JWT cannot be revoked before it expires. Keep the access token in
    minutes and implement the refresh in the client.

!!! tip "Refresh rotation needs the blacklist app"
    `BLACKLIST_AFTER_ROTATION` only works with
    `rest_framework_simplejwt.token_blacklist` in `INSTALLED_APPS` (and a
    `migrate`). Without it, the old refresh token stays valid after rotation.

!!! note "The signature uses `SECRET_KEY`"
    By default, `SIGNING_KEY` is the `SECRET_KEY`. Changing the `SECRET_KEY`
    invalidates every token, and leaking it lets anyone forge tokens. See
    [Security](../referencia/security.md).

Pairs with: [drf-spectacular](#4-drf-spectacular-a-stable-openapi-schema) to
publish only the partner endpoints and
[django-cors-headers](#7-django-cors-headers-the-front-on-another-origin) when
the client runs in the browser.

### 3. django-filter — declarative filters that do not leak data

!!! quote "📖 Official documentation"
    - [django-filter](https://django-filter.readthedocs.io/en/stable/)
    - [DRF integration](https://django-filter.readthedocs.io/en/stable/guide/rest_framework.html)

The introduction is in [django-filter](../libs/django-filter.md). Here come the
three details that turn into bugs in production: **duplicated rows**, **choices
that leak** and **free ordering**.

```bash
uv add django-filter
```

```python
# config/settings.py
INSTALLED_APPS += ["django_filters"]

REST_FRAMEWORK["DEFAULT_FILTER_BACKENDS"] = [
    "django_filters.rest_framework.DjangoFilterBackend",
]
```

```python
# apps/blog/filters.py
import django_filters
from django.db.models import Exists, OuterRef, QuerySet
from django.http import HttpRequest

from apps.blog.models import Author, Comment, Post, Tag


def visible_authors(request: HttpRequest | None) -> QuerySet[Author]:
    """Return the authors a client may filter by.

    django-filter calls this with the current request, so the valid choices
    follow the same visibility rule as the list itself.

    Args:
        request: The current request, or ``None`` outside a request cycle.

    Returns:
        Every author for logged-in users, only authors with a published post
        for anonymous clients.
    """
    if request is not None and request.user.is_authenticated:
        return Author.objects.all()
    return Author.objects.filter(posts__status=Post.Status.PUBLISHED).distinct()


class PostFilter(django_filters.FilterSet):
    """Filters for the post list: tags, author, dates, comments and ordering."""

    tag = django_filters.ModelMultipleChoiceFilter(
        field_name="tags__slug",
        to_field_name="slug",
        queryset=Tag.objects.all(),
    )
    author = django_filters.ModelChoiceFilter(queryset=visible_authors)
    published_after = django_filters.DateFilter(
        field_name="published_at",
        lookup_expr="date__gte",
    )
    commented_by = django_filters.CharFilter(
        field_name="comments__author_name",
        lookup_expr="icontains",
        distinct=True,
    )
    has_comments = django_filters.BooleanFilter(method="filter_has_comments")
    ordering = django_filters.OrderingFilter(
        fields=(
            ("published_at", "published_at"),
            ("title", "title"),
        ),
    )

    class Meta:
        model = Post
        fields = ["status"]

    def filter_has_comments(
        self,
        queryset: QuerySet[Post],
        name: str,
        value: bool,
    ) -> QuerySet[Post]:
        """Keep posts with (or without) at least one approved comment.

        Args:
            queryset: The queryset being filtered.
            name: The filter's field name (unused, required by django-filter).
            value: ``True`` for posts with comments, ``False`` for posts without.

        Returns:
            The narrowed queryset, using ``EXISTS`` instead of a join.
        """
        approved = Comment.objects.filter(post=OuterRef("pk"), is_approved=True)
        return queryset.filter(Exists(approved) if value else ~Exists(approved))
```

```python
# apps/blog/api/search.py
from django.db.models import QuerySet
from rest_framework import viewsets

from apps.blog.api.serializers import PostSerializer
from apps.blog.filters import PostFilter
from apps.blog.models import Post


class PostSearchViewSet(viewsets.ReadOnlyModelViewSet):
    """Read-only post list driven entirely by ``PostFilter``."""

    serializer_class = PostSerializer
    filterset_class = PostFilter
    lookup_field = "slug"

    def get_queryset(self) -> QuerySet[Post]:
        """Return the posts visible to the client, relations preloaded.

        Returns:
            All posts for logged-in users, published posts otherwise.
        """
        base = Post.objects.select_related("author").prefetch_related("tags")
        if self.request.user.is_authenticated:
            return base
        return base.published()
```

```bash
curl "http://127.0.0.1:8000/api/search/posts/?tag=django&tag=python&ordering=-published_at"
curl "http://127.0.0.1:8000/api/search/posts/?commented_by=ana&has_comments=true"
```

!!! warning "Filtering across a reverse relation duplicates rows"
    `comments__author_name__icontains="ana"` makes a `JOIN` with the comments: a
    post with three comments from Ana shows up **three times** in the list, and
    pagination counts wrong. A filter over a reverse FK or a "many" M2M needs
    `distinct=True`. Multiple-choice filters (`ModelMultipleChoiceFilter`)
    already come with `distinct=True`; `CharFilter` does not. When the question
    is only "has it or not", `Exists` (as in `has_comments`) avoids the `JOIN`
    altogether.

!!! danger "A static `queryset` leaks what the client should not see"
    A `ModelChoiceFilter(queryset=Author.objects.all())` accepts **any** id and
    answers `400` for a missing id and `200` for an existing one. That is
    already an oracle: the client learns which records exist. In a system with
    several customers in the same database, it is a cross-customer leak. Pass a
    **function** that receives the `request` and returns only what that user
    can see, like `visible_authors`.

!!! danger "Never feed the client's `?ordering=` straight into `order_by`"
    A hand-written ordering filter (`queryset.order_by(*value.split(","))`) is
    common in older projects and accepts **any** field, including
    `author__user__password`. Ordering by a secret field, page after page,
    reveals its value bit by bit. Use `OrderingFilter(fields=...)` with a closed
    list.

!!! note "Upgrade it together with Django"
    django-filter tracks Django releases closely, and a project stuck on an old
    Django ends up stuck on an old django-filter. Upgrade both in the same PR and
    run the API test suite.

Pairs with: [djangorestframework](#1-djangorestframework-the-api-contract-in-one-place)
(pagination of the filtered list) and
[drf-spectacular](#4-drf-spectacular-a-stable-openapi-schema), which documents
each filter as a schema parameter.

### 4. drf-spectacular — a stable OpenAPI schema

!!! quote "📖 Official documentation"
    - [drf-spectacular](https://drf-spectacular.readthedocs.io/en/latest/)
    - [Settings](https://drf-spectacular.readthedocs.io/en/latest/settings.html)

The setup and the generated TypeScript client are in
[DRF in depth](../advanced/drf-advanced.md#openapiswagger-with-drf-spectacular).
The production recipe solves three pains: **when** to expose Swagger, **what**
goes into the public schema and **enum names** that change by themselves.

```bash
uv add drf-spectacular
```

```python
# config/settings.py
import os

API_DOCS_ENABLED: bool = os.environ.get("DJANGO_API_DOCS", "false") == "true"

INSTALLED_APPS += ["drf_spectacular"]

REST_FRAMEWORK["DEFAULT_SCHEMA_CLASS"] = "drf_spectacular.openapi.AutoSchema"

SPECTACULAR_SETTINGS: dict[str, object] = {
    "TITLE": "Blog API",
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "COMPONENT_SPLIT_REQUEST": True,
    "PREPROCESSING_HOOKS": ["apps.core.api.schema.public_endpoints_only"],
    "ENUM_NAME_OVERRIDES": {
        "PostStatusEnum": "apps.blog.models.Post.Status",
    },
}
```

The hook receives the list of endpoints the generator found and returns only the
ones you want to publish:

```python
# apps/core/api/schema.py
from collections.abc import Callable
from typing import Any

PUBLIC_PREFIXES: tuple[str, ...] = (
    "/api/token/",
    "/api/partners/",
)

Endpoint = tuple[str, str, str, Callable[..., Any]]


def public_endpoints_only(endpoints: list[Endpoint], **kwargs: Any) -> list[Endpoint]:
    """Keep only the endpoints external clients are allowed to see.

    drf-spectacular calls every ``PREPROCESSING_HOOKS`` entry with the
    discovered endpoints before it builds the schema.

    Args:
        endpoints: ``(path, path_regex, method, callback)`` tuples.
        **kwargs: Extra arguments drf-spectacular may pass in future versions.

    Returns:
        The endpoints whose path starts with one of ``PUBLIC_PREFIXES``.
    """
    return [
        endpoint for endpoint in endpoints if endpoint[0].startswith(PUBLIC_PREFIXES)
    ]
```

The Swagger routes only exist when the flag is on. The app stays installed, so
CI can still generate the schema with `manage.py spectacular`:

```python
# config/urls.py
from django.conf import settings
from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import URLPattern, URLResolver, include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

urlpatterns: list[URLPattern | URLResolver] = [
    path("admin/", admin.site.urls),
    path("login/", auth_views.LoginView.as_view(), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("api/token/", TokenObtainPairView.as_view(), name="token-obtain"),
    path("api/token/refresh/", TokenRefreshView.as_view(), name="token-refresh"),
    path("api/", include("apps.blog.api.urls", namespace="blog-api")),
    path("", include("apps.blog.urls", namespace="blog")),
]

if settings.API_DOCS_ENABLED:
    urlpatterns += [
        path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
        path(
            "api/docs/",
            SpectacularSwaggerView.as_view(url_name="schema"),
            name="swagger-ui",
        ),
    ]
```

```bash
uv run python manage.py spectacular --file schema.yml --validate
DJANGO_API_DOCS=true uv run python manage.py runserver
```

!!! warning "Hash-suffixed enum names break the TypeScript client"
    When two serializers expose a `status` field with **different choices**, the
    generator breaks the tie with a hash suffix: `Status7a3Enum`,
    `Status2f1Enum`. All it takes is another app gaining a `status` for the hash
    to change, and the generated TypeScript client **renames types** in a PR
    that did not even touch the blog. Give each set of choices an explicit name
    in `ENUM_NAME_OVERRIDES`, prefixed by its domain (`PostStatusEnum`). The path
    can point straight at the `TextChoices` class.

!!! tip "A public schema is a contract"
    An endpoint that shows up in a partner's schema cannot change shape without
    notice. That is why the hook works with an **allowlist**, not a blocklist: a
    new endpoint is born private and only becomes public by an explicit
    decision. Leave a docstring on the view warning that it is an external
    contract.

!!! warning "Swagger open in production"
    In production it is common to see Swagger turned on by an environment
    variable and `SERVE_INCLUDE_SCHEMA=False`, so the schema route itself does
    not show up in the list. If Swagger stays open in production, it needs the
    same authentication as the API: `SpectacularAPIView` honours
    `SERVE_PERMISSIONS` (default: `AllowAny`).

Pairs with: the [typed TypeScript client](../advanced/drf-advanced.md#a-typed-typescript-client-from-the-schema),
[django-filter](#3-django-filter-declarative-filters-that-do-not-leak-data)
(each filter becomes a documented parameter) and
[simplejwt](#2-djangorestframework-simplejwt-tokens-only-where-needed).

### 5. drf-nested-routers — comments inside the post

!!! quote "📖 Official documentation"
    - [drf-nested-routers](https://github.com/alanjds/drf-nested-routers)

Basic nested routing is in
[DRF in depth](../advanced/drf-advanced.md#nested-serializers-and-drf-nested-routers).
What that example does not show is the **missing parent**: only filtering by
`post__slug` makes `/api/posts/does-not-exist/comments/` answer `200 []`, and a
`POST` to that URL has nowhere to hang the comment.

```bash
uv add drf-nested-routers
```

```python
# apps/blog/api/nested.py
from typing import Any

from django.db.models import QuerySet
from django.shortcuts import get_object_or_404
from rest_framework import viewsets
from rest_framework.request import Request
from rest_framework.serializers import BaseSerializer

from apps.blog.api.serializers import CommentSerializer
from apps.blog.models import Comment, Post


class PostCommentSerializer(CommentSerializer):
    """Comment serializer for the nested route, where the URL names the post."""

    class Meta(CommentSerializer.Meta):
        read_only_fields = ["post", "is_approved", "created_at"]


class PostCommentViewSet(viewsets.ModelViewSet):
    """Comments of a single post, under ``/posts/<post_slug>/comments/``.

    The parent post is resolved once, in ``initial``, with the same visibility
    rule as the post endpoints. A missing or hidden post is a ``404`` for every
    action, instead of an empty list or an orphan comment.

    Attributes:
        parent_post: The parent post resolved from the URL. It is not called
            ``post``: that name belongs to the view's HTTP ``POST`` handler.
    """

    serializer_class = PostCommentSerializer
    parent_post: Post

    def initial(self, request: Request, *args: Any, **kwargs: Any) -> None:
        """Resolve the parent post before permissions and the action run.

        Args:
            request: The incoming request.
            *args: Positional URL arguments.
            **kwargs: Keyword URL arguments, including ``post_slug``.
        """
        super().initial(request, *args, **kwargs)
        self.parent_post = get_object_or_404(
            Post.objects.published(),
            slug=self.kwargs["post_slug"],
        )

    def get_queryset(self) -> QuerySet[Comment]:
        """Return the approved comments of the parent post.

        Returns:
            The parent post's approved comments, newest first.
        """
        return self.parent_post.approved_comments()

    def perform_create(self, serializer: BaseSerializer[Comment]) -> None:
        """Attach the new comment to the parent post from the URL.

        Args:
            serializer: The validated comment serializer.
        """
        serializer.save(post=self.parent_post)
```

This is the complete API `urls.py`, joining the views from every recipe:

```python
# apps/blog/api/urls.py
from django.urls import URLPattern, URLResolver, include, path
from rest_framework.routers import DefaultRouter
from rest_framework_nested.routers import NestedDefaultRouter

from apps.blog.api.bookmarks import BookmarkViewSet
from apps.blog.api.nested import PostCommentViewSet
from apps.blog.api.partners import PartnerPostViewSet
from apps.blog.api.publishing import CommentFeedViewSet, PublishPostView
from apps.blog.api.search import PostSearchViewSet
from apps.blog.api.views import CommentViewSet, PostViewSet, TagViewSet

app_name = "blog-api"

router = DefaultRouter()
router.register("posts", PostViewSet, basename="post")
router.register("tags", TagViewSet, basename="tag")
router.register("comments", CommentViewSet, basename="comment")
router.register("feed/comments", CommentFeedViewSet, basename="comment-feed")
router.register("partners/posts", PartnerPostViewSet, basename="partner-post")
router.register("search/posts", PostSearchViewSet, basename="post-search")
router.register("bookmarks", BookmarkViewSet, basename="bookmark")

posts_router = NestedDefaultRouter(router, "posts", lookup="post")
posts_router.register("comments", PostCommentViewSet, basename="post-comment")

urlpatterns: list[URLPattern | URLResolver] = [
    path("posts/<slug:slug>/publish/", PublishPostView.as_view(), name="post-publish"),
    path("", include(router.urls)),
    path("", include(posts_router.urls)),
]
```

```bash
curl http://127.0.0.1:8000/api/posts/nao-existe/comments/
# {"detail": "No Post matches the given query."}

curl -X POST http://127.0.0.1:8000/api/posts/ola-mundo/comments/ \
  -H "Content-Type: application/json" \
  -d '{"author_name": "Ana", "email": "ana@example.com", "body": "Muito bom!"}'
```

!!! warning "The kwarg name comes from `lookup` **and** the parent's `lookup_field`"
    With `lookup="post"` and `PostViewSet.lookup_field = "slug"`, the kwarg is
    `post_slug`. If the parent used the `pk`, it would be `post_pk`. Changing the
    parent's `lookup_field` renames the kwarg of every child. A test that calls
    the nested URL catches it right away.

!!! danger "Resolve the parent with the visibility rule, not with `.objects.all()`"
    Fetching the parent with `Post.objects.all()` lets anyone read and comment on
    drafts just by guessing the slug. In production, the pattern that works is a
    mixin that resolves the parent **once**, with the same visibility queryset as
    the parent's view (per user, per organization), and stores the object on
    `self`.

!!! warning "The parent comes from the URL, not from the body"
    The regular `CommentSerializer` requires a `post` field in the JSON. On the
    nested route that yields `400 {"post": ["This field is required."]}`, or
    worse: it accepts a `post` in the body different from the one in the URL.
    Use a serializer with `post` in `read_only_fields` and fill in the parent in
    `perform_create`.

!!! danger "Do not call the parent `self.post`"
    The obvious name to store the parent post is `self.post`, and it **wipes out
    the view's `POST` handler**: DRF dispatches `POST` by calling
    `self.post(request)`, and now calls your `Post` object. The symptom is a
    `500` with `TypeError: 'Post' object is not callable`, only on `POST`. The
    same goes for `get`, `put`, `patch`, `delete` and `options`. Use
    `parent_post`.

!!! note "The version follows DRF's"
    Each `drf-nested-routers` release declares a DRF floor in its
    `requires-dist`. Upgrading DRF without it (or the other way around) can block
    `uv lock`. Upgrade both together.

Pairs with: [djangorestframework](#1-djangorestframework-the-api-contract-in-one-place)
(`perform_create` and permissions) and
[drf-spectacular](#4-drf-spectacular-a-stable-openapi-schema), which documents
`post_slug` as a path parameter.

### 6. rest-framework-generic-relations — bookmarking a post or a comment

!!! quote "📖 Official documentation"
    - [rest-framework-generic-relations](https://github.com/LilyFoote/rest-framework-generic-relations)

A `GenericForeignKey` points at **any** model (see
[Content types](../referencia/contenttypes.md)). DRF cannot serialize it on its
own. This library brings `GenericRelatedField`: you say which serializer to use
for each model, and it picks one by the object's type.

```bash
uv add rest-framework-generic-relations
```

```python
# config/settings.py
INSTALLED_APPS += ["generic_relations"]
```

The bookmark model goes at the end of `apps/blog/models.py`:

```python
# apps/blog/models.py
from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.db import models


class Bookmark(models.Model):
    """A reader saving a post or a comment for later.

    Attributes:
        user (User): Who saved it.
        content_type (ContentType): The model of the saved object.
        object_id (int): The primary key of the saved object.
        target (Post | Comment): The saved object itself.
        created_at (datetime): When it was saved.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="bookmarks",
    )
    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    object_id = models.PositiveBigIntegerField()
    target = GenericForeignKey("content_type", "object_id")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "blog_bookmark"
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["content_type", "object_id"])]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "content_type", "object_id"],
                name="unique_bookmark_per_user",
            ),
        ]
```

The serializer has **two** generic fields: one to read (full objects) and one to
write (URLs of the API itself):

```python
# apps/blog/api/bookmarks.py
from django.db.models import QuerySet
from generic_relations.relations import GenericRelatedField
from rest_framework import mixins, serializers, viewsets
from rest_framework.permissions import IsAuthenticated

from apps.blog.models import Bookmark, Comment, Post


class PostCardSerializer(serializers.ModelSerializer):
    """Compact post representation used inside a bookmark."""

    class Meta:
        model = Post
        fields = ["id", "title", "slug"]


class CommentCardSerializer(serializers.ModelSerializer):
    """Compact comment representation used inside a bookmark."""

    class Meta:
        model = Comment
        fields = ["id", "author_name", "body"]


class BookmarkSerializer(serializers.ModelSerializer):
    """Read a bookmark as a nested object, write it as an API URL."""

    target = GenericRelatedField(
        {Post: PostCardSerializer(), Comment: CommentCardSerializer()},
        read_only=True,
    )
    target_url = GenericRelatedField(
        {
            Post: serializers.HyperlinkedRelatedField(
                view_name="blog-api:post-detail",
                lookup_field="slug",
                queryset=Post.objects.published(),
            ),
            Comment: serializers.HyperlinkedRelatedField(
                view_name="blog-api:comment-feed-detail",
                queryset=Comment.objects.filter(is_approved=True),
            ),
        },
        source="target",
        write_only=True,
    )

    class Meta:
        model = Bookmark
        fields = ["id", "target", "target_url", "created_at"]


class BookmarkViewSet(
    mixins.CreateModelMixin,
    mixins.ListModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    """The logged-in reader's bookmarks."""

    serializer_class = BookmarkSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self) -> QuerySet[Bookmark]:
        """Return the reader's bookmarks with their targets prefetched.

        Returns:
            The bookmarks of ``request.user``, one query per target model.
        """
        return Bookmark.objects.filter(user=self.request.user).prefetch_related(
            "target"
        )

    def perform_create(self, serializer: serializers.BaseSerializer[Bookmark]) -> None:
        """Save the bookmark for the logged-in reader.

        Args:
            serializer: The validated bookmark serializer.
        """
        serializer.save(user=self.request.user)
```

```bash
curl -X POST http://127.0.0.1:8000/api/bookmarks/ -b "sessionid=..." \
  -H "Content-Type: application/json" -H "X-CSRFToken: ..." \
  -d '{"target_url": "http://127.0.0.1:8000/api/posts/ola-mundo/"}'
# {"id": 1, "target": {"id": 4, "title": "Olá, mundo", "slug": "ola-mundo"}, "created_at": "..."}
```

!!! warning "To write, use fields that only one model accepts"
    On write, `GenericRelatedField` tries the incoming value against **every**
    serializer in the mapping and requires exactly one to accept it. With
    `HyperlinkedRelatedField` that works, because a post URL never resolves as a
    comment. With nested serializers (a dict with an `id`), both accept it and
    you get "multiple serializers found". That is why the example splits reading
    (`target`) from writing (`target_url`).

!!! warning "One serializer instance per field"
    Each serializer in the mapping is "bound" to the field. Reusing the same
    instance in two `GenericRelatedField`s raises `RuntimeError: ... cannot be
    re-used`. Create fresh instances in each field, as in the example.

!!! tip "`prefetch_related` on the `GenericForeignKey` fixes the N+1"
    Without a prefetch, each bookmark fires a query to fetch its target. With
    `prefetch_related("target")`, Django runs **one query per target type** (one
    for posts, one for comments), however long the list.

!!! note "Small, quiet library: pin the version"
    The last release came out in 2024 and the surface is small. Pin the version,
    cover the serialization with an API test and reassess on every DRF upgrade.
    If it stops working, a `SerializerMethodField` that picks the serializer by
    type replaces the read side.

Pairs with: [Content types](../referencia/contenttypes.md) (the generic model)
and [drf-spectacular](#4-drf-spectacular-a-stable-openapi-schema), which needs
an `@extend_schema_field` to describe a polymorphic field.

### 7. django-cors-headers — the front on another origin

!!! quote "📖 Official documentation"
    - [django-cors-headers](https://github.com/adamchainz/django-cors-headers)

The summary is in [Friends](../libs/afins.md). In practice the
questions are: which origins, which routes, with or without cookies, and what
else besides CORS must be configured for session login to work.

```bash
uv add django-cors-headers
```

```python
# config/settings.py
import os

INSTALLED_APPS += ["corsheaders"]

MIDDLEWARE.insert(
    MIDDLEWARE.index("django.middleware.common.CommonMiddleware"),
    "corsheaders.middleware.CorsMiddleware",
)

CORS_ALLOWED_ORIGINS: list[str] = [
    origin
    for origin in os.environ.get("DJANGO_CORS_ORIGINS", "").split(",")
    if origin
]
CORS_URLS_REGEX: str = r"^/api/.*$"
CORS_ALLOW_CREDENTIALS: bool = True
CSRF_TRUSTED_ORIGINS: list[str] = CORS_ALLOWED_ORIGINS
```

A test makes the behaviour explicit:

```python
# apps/blog/tests/test_cors.py
import pytest
from django.test import Client, override_settings


@pytest.mark.django_db
@override_settings(CORS_ALLOWED_ORIGINS=["http://localhost:5173"])
def test_known_origin_gets_cors_headers(client: Client) -> None:
    """The front's origin is echoed back, with credentials allowed."""
    response = client.get("/api/tags/", headers={"Origin": "http://localhost:5173"})

    assert response["Access-Control-Allow-Origin"] == "http://localhost:5173"
    assert response["Access-Control-Allow-Credentials"] == "true"


@pytest.mark.django_db
@override_settings(CORS_ALLOWED_ORIGINS=["http://localhost:5173"])
def test_unknown_origin_gets_nothing(client: Client) -> None:
    """Any other origin gets no CORS header, so the browser blocks the read."""
    response = client.get("/api/tags/", headers={"Origin": "https://evil.example"})

    assert "Access-Control-Allow-Origin" not in response
```

```bash
DJANGO_CORS_ORIGINS=http://localhost:5173 uv run python manage.py runserver
```

!!! danger "`CORS_ALLOW_ALL_ORIGINS` + `CORS_ALLOW_CREDENTIALS` = any site logged into your API"
    With both on, the library does not answer `*` (the browser would refuse `*`
    with cookies): it **echoes back the requesting origin**, whatever it is. Any
    site the user opens reads the API with the user's cookie. Projects expose
    `CORS_ALLOW_ALL_ORIGINS` as an environment variable "to make dev easier", and
    a wrong `.env` carries it to production. List the origins, always.

!!! warning "CORS does not replace CSRF"
    For a front on another origin to use the **session**, three things must
    line up: `CORS_ALLOW_CREDENTIALS = True`, the origin in
    `CSRF_TRUSTED_ORIGINS`, and the front sending `credentials: "include"` plus
    the `X-CSRFToken` header. Without the origin in `CSRF_TRUSTED_ORIGINS`, every
    `POST` becomes a `403` even with CORS right. Cookies across different
    domains still depend on `SameSite`: see [Security](../referencia/security.md).

!!! warning "The middleware goes before `CommonMiddleware`"
    `CorsMiddleware` must run before any middleware that may answer on its own,
    like the trailing-slash redirect of `CommonMiddleware`. If it comes after,
    the redirect response leaves without CORS headers and the browser shows a
    CORS error that is really a `301`.

!!! tip "The best CORS configuration is none"
    In production, put the front and the API **on the same domain**, behind a
    reverse proxy (`/` for the front, `/api/` for Django). With no cross origin
    there is no CORS, and session plus CSRF works with no tweaks. Keep
    `django-cors-headers` for development only, with Vite on `localhost:5173`.

!!! note "Old names still work"
    `CORS_ORIGIN_WHITELIST` and `CORS_ORIGIN_ALLOW_ALL` are the old names of
    `CORS_ALLOWED_ORIGINS` and `CORS_ALLOW_ALL_ORIGINS`. The library still reads
    both, so grepping for the new name misses the old configuration. Search for
    both when auditing.

Pairs with: [simplejwt](#2-djangorestframework-simplejwt-tokens-only-where-needed)
(with a `Bearer` token there is no cookie, and CSRF leaves the stage) and
[Security](../referencia/security.md).

## Recap

- Settle the contract in `REST_FRAMEWORK`: pagination **with a ceiling**, errors
  with a **stable code**, no `BasicAuthentication`. A huge table calls for
  `CursorPagination`.
- JWT **per view** limits what a token unlocks. If it is global, it goes
  **before** the session. A wrong key in `SIMPLE_JWT` gives no warning.
- In django-filter: `distinct=True` across reverse relations, `queryset` as a
  **function of the request** and ordering from a **closed list**.
- In drf-spectacular: public schema by **allowlist**, enums with an **explicit
  name**, Swagger behind a flag.
- In nested routes, resolve the **parent** once, with the visibility rule.
- `GenericRelatedField` reads with nested serializers and writes with URLs.
- CORS: listed origins, never "all of them with cookies". Same domain behind a
  proxy needs no CORS.

Back to [Recipes](index.md).
