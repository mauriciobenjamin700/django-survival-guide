# Receitas de API: DRF e a sua turma em produção

As páginas de [DRF](../advanced/drf.md) e [DRF a fundo](../advanced/drf-advanced.md)
ensinam **como** cada peça funciona. Esta página é outra coisa: é o caderno de
quem já colocou API Django em produção e tropeçou nas mesmas pedras. Cada receita
pega uma lib do kit de API, mostra a configuração que sobrevive ao mundo real e
lista as armadilhas que só aparecem depois do deploy. 🚀

!!! quote "Pensa como criança 🧒"
    Saber montar um carrinho de rolimã é uma coisa. Saber que a **roda da frente
    solta na descida** é outra — e só quem já desceu a ladeira sabe. As páginas de
    DRF te ensinam a montar o carrinho. Esta página é o recado do irmão mais velho:
    "aperta esse parafuso aqui, senão você vai ralar o joelho".

## Caso de uso

O blog do projeto `example/` (`Post`, `Author`, `Tag`, `Comment`) já tem uma API
com DRF. Agora ela vai crescer:

- o front React precisa listar posts com **filtro, busca e paginação** sem travar
  o banco;
- um **parceiro externo** vai puxar os posts publicados com um token, e só ele;
- o front quer **tipos TypeScript gerados** do schema OpenAPI, sem nomes que mudam
  sozinhos;
- os comentários passam a morar em `/api/posts/<slug>/comments/`;
- leitores podem **salvar** um post **ou** um comentário nos favoritos;
- o front roda em outra origem durante o desenvolvimento.

Cada pedido vira uma receita abaixo.

## Receitas

### 1. djangorestframework — o contrato da API num lugar só

!!! quote "📖 Documentação oficial"
    - [Django REST framework](https://www.django-rest-framework.org/)
    - [Pagination](https://www.django-rest-framework.org/api-guide/pagination/)
    - [Exceptions](https://www.django-rest-framework.org/api-guide/exceptions/)

O `REST_FRAMEWORK` do settings é o **contrato padrão** de toda a API. Em produção,
os projetos que envelhecem bem deixam três coisas decididas ali: paginação com
teto, formato único de erro e autenticação mínima.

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

A paginação mora no `apps.core`, porque todo app da API usa a mesma:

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

E o formato de erro também. Uma regra de negócio que recusa a operação vira um
`DomainError`, com um **código estável** que o front pode testar:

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

Agora duas views do blog usando as peças: publicar um post (que pode ser recusado)
e um feed de comentários sem `COUNT(*)`:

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

As rotas destas views entram no `urls.py` completo da
[receita 5](#5-drf-nested-routers-comentarios-dentro-do-post). O resultado:

```bash
curl -X POST http://127.0.0.1:8000/api/posts/ola-mundo/publish/ -b "sessionid=..."
# {"code": "post_already_published", "detail": "This post is already published."}

curl "http://127.0.0.1:8000/api/feed/comments/"
# {"next": "http://127.0.0.1:8000/api/feed/comments/?cursor=cD0y...", "previous": null, "results": [...]}
```

!!! warning "`max_page_size` não é opcional"
    Com `page_size_query_param` e **sem** `max_page_size`, qualquer cliente pede
    `?page_size=1000000` e serializa a tabela inteira numa resposta. Em produção é
    comum o teto ficar em 100: o front que precisa de mais pede mais páginas.

!!! tip "Tabela grande? O gargalo é o `COUNT(*)`"
    `PageNumberPagination` roda um `COUNT(*)` a cada página para calcular
    `count` e o número de páginas. Em tabela de milhões de linhas com filtro, esse
    `COUNT` custa mais que a página. Projetos grandes chegam a escrever um
    paginator próprio que lê **um item a mais** para saber se há próxima página.
    Antes disso, use o nativo: `CursorPagination` não conta nada e ainda fica
    estável quando entram linhas novas no meio da leitura. O preço é não ter
    "pular para a página 37".

!!! danger "Nunca ligue `BasicAuthentication` em produção"
    `BasicAuthentication` aceita **usuário e senha em toda requisição**. Isso abre
    uma superfície de força bruta silenciosa: não passa pela tela de login, nem
    pelo bloqueio por tentativas (como o `django-axes`). Em produção, a API
    autentica por sessão ou por token, nunca por senha. Se precisar dela para
    depurar, ligue só com `DEBUG`.

!!! tip "Código de erro estável, mensagem livre"
    O front testa `code == "post_already_published"`, não o texto. Assim você
    corrige a frase, traduz a mensagem ou muda o tom sem quebrar nenhum cliente.

Combina com: [django-filter](#3-django-filter-filtros-declarativos-sem-vazar-dados)
para filtrar a página e [drf-spectacular](#4-drf-spectacular-schema-openapi-estavel)
para documentar o formato do erro.

### 2. djangorestframework-simplejwt — token só onde precisa

!!! quote "📖 Documentação oficial"
    - [Simple JWT](https://django-rest-framework-simplejwt.readthedocs.io/en/latest/)
    - [Settings](https://django-rest-framework-simplejwt.readthedocs.io/en/latest/settings.html)
    - [Repositório](https://github.com/jazzband/djangorestframework-simplejwt)

O básico de JWT (par access/refresh, rotação) está em
[DRF a fundo](../advanced/drf-advanced.md). A receita de produção é sobre
**escopo**: o parceiro externo usa JWT, mas o resto da API continua com sessão.
Em vez de ligar o JWT para tudo, você liga **por view**.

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

O `DEFAULT_AUTHENTICATION_CLASSES` da receita 1 **não** muda: o JWT não entra
nele. Só a view do parceiro declara que aceita token:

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

As rotas de token ficam no `config/urls.py`:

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

Às vezes o token chega **fora** do DRF: num consumer do Channels, num comando,
num servidor de outro protocolo. Não decodifique o JWT à mão. Reaproveite a
mesma validação do DRF:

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

!!! danger "Sessão antes de JWT = 403 misterioso no front"
    Se você **ligar o JWT no default** junto com a sessão, a ordem importa. O DRF
    tenta as classes na ordem da lista. Com `SessionAuthentication` primeiro, o
    navegador que tem um `sessionid` (porque alguém abriu o admin) é autenticado
    pela sessão, e a sessão **exige CSRF**. O `POST` do front, que mandava só o
    `Bearer`, leva `403 CSRF Failed` e o JWT nem é consultado. Coloque
    `JWTAuthentication` **antes** da sessão, ou deixe a sessão só com `DEBUG`.

!!! warning "Chave desconhecida em `SIMPLE_JWT` é ignorada em silêncio"
    Configuração copiada do antigo `djangorestframework-jwt` (`JWT_ALLOW_REFRESH`,
    `JWT_EXPIRATION_DELTA`) **não dá erro**: o simplejwt só lê as chaves que
    conhece. Você acha que configurou algo e nada mudou. Confira cada chave na
    página de settings da documentação.

!!! warning "Access de um dia não é access"
    Em produção aparece `ACCESS_TOKEN_LIFETIME = timedelta(days=1)` "para o front
    não precisar de refresh". Um access vazado vale o dia inteiro, e o JWT não tem
    como ser revogado antes de expirar. Deixe o access em minutos e implemente o
    refresh no cliente.

!!! tip "Rotação de refresh precisa do app de blacklist"
    `BLACKLIST_AFTER_ROTATION` só funciona com
    `rest_framework_simplejwt.token_blacklist` no `INSTALLED_APPS` (e o
    `migrate`). Sem ele, o refresh antigo continua válido depois da rotação.

!!! note "A assinatura usa a `SECRET_KEY`"
    Por padrão, `SIGNING_KEY` é a `SECRET_KEY`. Trocar a `SECRET_KEY` invalida
    todos os tokens, e vazar a `SECRET_KEY` deixa qualquer um forjar token. Veja
    [Segurança](../referencia/security.md).

Combina com: [drf-spectacular](#4-drf-spectacular-schema-openapi-estavel) para
publicar só os endpoints do parceiro e
[django-cors-headers](#7-django-cors-headers-o-front-em-outra-origem) quando o
cliente roda no navegador.

### 3. django-filter — filtros declarativos sem vazar dados

!!! quote "📖 Documentação oficial"
    - [django-filter](https://django-filter.readthedocs.io/en/stable/)
    - [Integração com DRF](https://django-filter.readthedocs.io/en/stable/guide/rest_framework.html)

A introdução está em [django-filter](../libs/django-filter.md). Aqui entram os
três detalhes que, em produção, viram bug: **linhas duplicadas**, **escolhas que
vazam** e **ordenação livre**.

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

!!! warning "Filtro por relação reversa duplica linhas"
    `comments__author_name__icontains="ana"` faz um `JOIN` com os comentários: um
    post com três comentários da Ana aparece **três vezes** na lista, e a
    paginação conta errado. Filtro sobre FK reversa ou M2M de "muitos" precisa de
    `distinct=True`. Os filtros de múltipla escolha (`ModelMultipleChoiceFilter`)
    já vêm com `distinct=True`; o `CharFilter` não. Quando a pergunta é só "tem
    ou não tem", `Exists` (como no `has_comments`) evita o `JOIN` de vez.

!!! danger "`queryset` estático vaza o que o cliente não deveria ver"
    Um `ModelChoiceFilter(queryset=Author.objects.all())` aceita **qualquer** id e
    responde `400` para id inexistente e `200` para id existente. Isso já é um
    oráculo: o cliente descobre quais registros existem. Em sistema com vários
    clientes no mesmo banco, é vazamento entre clientes. Passe uma **função** que
    recebe o `request` e devolve só o que aquele usuário enxerga, como o
    `visible_authors`.

!!! danger "Nunca jogue o `?ordering=` do cliente direto no `order_by`"
    Filtro de ordenação escrito à mão (`queryset.order_by(*value.split(","))`) é
    comum em projeto antigo e aceita **qualquer** campo, inclusive
    `author__user__password`. Ordenar por um campo secreto, página a página,
    revela o valor dele aos poucos. Use `OrderingFilter(fields=...)` com uma lista
    fechada.

!!! note "Atualize junto com o Django"
    O django-filter acompanha as versões do Django de perto, e um projeto preso
    numa versão antiga do Django acaba preso numa versão antiga do filtro. Suba os
    dois no mesmo PR e rode a suíte de testes de API.

Combina com: [djangorestframework](#1-djangorestframework-o-contrato-da-api-num-lugar-so)
(paginação da lista filtrada) e
[drf-spectacular](#4-drf-spectacular-schema-openapi-estavel), que documenta cada
filtro como parâmetro no schema.

### 4. drf-spectacular — schema OpenAPI estável

!!! quote "📖 Documentação oficial"
    - [drf-spectacular](https://drf-spectacular.readthedocs.io/en/latest/)
    - [Settings](https://drf-spectacular.readthedocs.io/en/latest/settings.html)

O setup e o cliente TypeScript gerado estão em
[DRF a fundo](../advanced/drf-advanced.md#openapiswagger-com-drf-spectacular). A
receita de produção resolve três dores: **quando** expor o Swagger, **o que**
entra no schema público e **nomes de enum** que mudam sozinhos.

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

O hook recebe a lista de endpoints que o gerador encontrou e devolve só os que
você quer publicar:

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

As rotas do Swagger só entram quando a flag está ligada. O app continua
instalado, então o CI ainda gera o schema com `manage.py spectacular`:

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

!!! warning "Enum com hash no nome quebra o cliente TypeScript"
    Quando dois serializers expõem um campo `status` com **choices diferentes**, o
    gerador desempata com um sufixo de hash: `Status7a3Enum`, `Status2f1Enum`. Basta
    outro app ganhar um `status` para o hash mudar, e o cliente TypeScript gerado
    **renomeia tipos** num PR que nem tocou no blog. Dê nome explícito a cada
    conjunto de choices em `ENUM_NAME_OVERRIDES`, prefixado pelo domínio
    (`PostStatusEnum`). O caminho pode apontar direto para a classe `TextChoices`.

!!! tip "Schema público é contrato"
    Endpoint que aparece no schema de um parceiro não pode mudar de formato sem
    aviso. Por isso o hook trabalha com **lista de permitidos**, não de
    bloqueados: endpoint novo nasce privado e só fica público por decisão
    explícita. Deixe uma docstring na view avisando que ela é contrato externo.

!!! warning "Swagger aberto em produção"
    Em produção é comum ver o Swagger ligado por variável de ambiente e
    `SERVE_INCLUDE_SCHEMA=False`, para a própria rota do schema não aparecer na
    lista. Se o Swagger fica aberto em produção, ele precisa da mesma
    autenticação da API: `SpectacularAPIView` respeita
    `SERVE_PERMISSIONS` (padrão: `AllowAny`).

Combina com: o [cliente TypeScript tipado](../advanced/drf-advanced.md#cliente-typescript-tipado-a-partir-do-schema),
o [django-filter](#3-django-filter-filtros-declarativos-sem-vazar-dados) (cada
filtro vira parâmetro documentado) e o
[simplejwt](#2-djangorestframework-simplejwt-token-so-onde-precisa).

### 5. drf-nested-routers — comentários dentro do post

!!! quote "📖 Documentação oficial"
    - [drf-nested-routers](https://github.com/alanjds/drf-nested-routers)

O roteamento aninhado básico está em
[DRF a fundo](../advanced/drf-advanced.md#nested-serializers-e-drf-nested-routers).
O que aquele exemplo não mostra é o **pai inexistente**: só filtrar por
`post__slug` faz `/api/posts/nao-existe/comments/` responder `200 []`, e um
`POST` nessa URL não tem onde pendurar o comentário.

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

Este é o `urls.py` completo da API, juntando as views de todas as receitas:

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

!!! warning "O nome do kwarg vem do `lookup` **e** do `lookup_field` do pai"
    Com `lookup="post"` e `PostViewSet.lookup_field = "slug"`, o kwarg é
    `post_slug`. Se o pai usasse o `pk`, seria `post_pk`. Trocar o
    `lookup_field` do pai renomeia o kwarg de todos os filhos. Um teste que
    chama a URL aninhada pega isso na hora.

!!! danger "Resolva o pai com a regra de visibilidade, não com `.objects.all()`"
    Buscar o pai com `Post.objects.all()` deixa qualquer um ler e comentar
    rascunhos só adivinhando o slug. Em produção, o padrão que funciona é um mixin
    que resolve o pai **uma vez** com o mesmo queryset de visibilidade da view do
    pai (por usuário, por organização) e guarda o objeto em `self`.

!!! warning "O pai vem da URL, não do corpo"
    O `CommentSerializer` comum exige o campo `post` no JSON. Na rota aninhada,
    isso gera `400 {"post": ["This field is required."]}`, ou pior: aceita um
    `post` no corpo diferente do da URL. Use um serializer com `post` em
    `read_only_fields` e preencha o pai no `perform_create`.

!!! danger "Não chame o pai de `self.post`"
    O nome óbvio para guardar o post pai é `self.post`, e ele **apaga o handler do
    método `POST`** da view: o DRF despacha `POST` chamando `self.post(request)`,
    e passa a chamar o seu objeto `Post`. O sintoma é um `500` com
    `TypeError: 'Post' object is not callable` só no `POST`. O mesmo vale para
    `get`, `put`, `patch`, `delete` e `options`. Use `parent_post`.

!!! note "A versão acompanha a do DRF"
    Cada versão do `drf-nested-routers` declara um piso de DRF no
    `requires-dist`. Atualizar o DRF sem ele (ou o contrário) pode travar o
    `uv lock`. Suba os dois juntos.

Combina com: [djangorestframework](#1-djangorestframework-o-contrato-da-api-num-lugar-so)
(o `perform_create` e as permissões) e
[drf-spectacular](#4-drf-spectacular-schema-openapi-estavel), que documenta o
`post_slug` como parâmetro de caminho.

### 6. rest-framework-generic-relations — favoritar post ou comentário

!!! quote "📖 Documentação oficial"
    - [rest-framework-generic-relations](https://github.com/LilyFoote/rest-framework-generic-relations)

Um `GenericForeignKey` aponta para **qualquer** model (veja
[Content types](../referencia/contenttypes.md)). O DRF não sabe serializar isso
sozinho. Esta lib traz o `GenericRelatedField`: você diz qual serializer usar
para cada model, e ele escolhe pelo tipo do objeto.

```bash
uv add rest-framework-generic-relations
```

```python
# config/settings.py
INSTALLED_APPS += ["generic_relations"]
```

O model de favorito entra no fim do `apps/blog/models.py`:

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

O serializer tem **dois** campos genéricos: um para ler (objetos completos) e um
para escrever (URLs da própria API):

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

!!! warning "Para escrever, use campos que só um model aceita"
    Na escrita, o `GenericRelatedField` testa o valor recebido em **cada**
    serializer da lista e exige que exatamente um aceite. Com
    `HyperlinkedRelatedField` isso funciona, porque uma URL de post nunca resolve
    como comentário. Com serializers aninhados (um dict com `id`), os dois
    aceitam e você recebe "multiple serializers found". Por isso o exemplo separa
    leitura (`target`) de escrita (`target_url`).

!!! warning "Uma instância de serializer por campo"
    Cada serializer do dicionário é "amarrado" ao campo. Reaproveitar a mesma
    instância em dois `GenericRelatedField` levanta `RuntimeError: ... cannot be
    re-used`. Crie instâncias novas em cada campo, como no exemplo.

!!! tip "`prefetch_related` no `GenericForeignKey` resolve o N+1"
    Sem prefetch, cada favorito dispara uma query para buscar o alvo. Com
    `prefetch_related("target")`, o Django faz **uma query por tipo** de alvo
    (uma para posts, uma para comentários), não importa o tamanho da lista.

!!! note "Lib pequena e parada: fixe a versão"
    A última versão saiu em 2024 e a superfície é pequena. Fixe a versão, cubra
    a serialização com um teste de API e reavalie a cada upgrade do DRF. Se ela
    deixar de funcionar, um `SerializerMethodField` que escolhe o serializer pelo
    tipo substitui a leitura.

Combina com: [Content types](../referencia/contenttypes.md) (o model genérico) e
[drf-spectacular](#4-drf-spectacular-schema-openapi-estavel), que precisa de um
`@extend_schema_field` para descrever um campo polimórfico.

### 7. django-cors-headers — o front em outra origem

!!! quote "📖 Documentação oficial"
    - [django-cors-headers](https://github.com/adamchainz/django-cors-headers)

O resumo está em [Afins](../libs/afins.md). Na prática, as perguntas são: quais
origens, quais rotas, com ou sem cookie, e o que mais além de CORS precisa ser
configurado para o login por sessão funcionar.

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

Um teste deixa o comportamento explícito:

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

!!! danger "`CORS_ALLOW_ALL_ORIGINS` + `CORS_ALLOW_CREDENTIALS` = qualquer site logado na sua API"
    Com as duas ligadas, a lib não responde `*` (o navegador recusaria `*` com
    cookie): ela **devolve a origem que pediu**, seja qual for. Qualquer site que
    o usuário abrir lê a API com o cookie dele. Projetos expõem
    `CORS_ALLOW_ALL_ORIGINS` como variável de ambiente "para facilitar o dev", e
    um `.env` errado leva isso para produção. Liste as origens, sempre.

!!! warning "CORS não substitui CSRF"
    Para o front em outra origem usar **sessão**, três coisas precisam bater:
    `CORS_ALLOW_CREDENTIALS = True`, a origem em `CSRF_TRUSTED_ORIGINS` e o front
    mandando `credentials: "include"` mais o header `X-CSRFToken`. Sem a origem
    em `CSRF_TRUSTED_ORIGINS`, todo `POST` vira `403` mesmo com o CORS certo.
    Cookie entre domínios diferentes ainda depende de `SameSite`: veja
    [Segurança](../referencia/security.md).

!!! warning "O middleware vem antes do `CommonMiddleware`"
    O `CorsMiddleware` precisa rodar antes de qualquer middleware que possa
    responder sozinho, como o redirect de barra final do `CommonMiddleware`. Se
    ele vier depois, a resposta do redirect sai sem header de CORS e o navegador
    mostra um erro de CORS que, na verdade, é um `301`.

!!! tip "A melhor configuração de CORS é nenhuma"
    Em produção, ponha o front e a API **no mesmo domínio**, atrás de um proxy
    reverso (`/` para o front, `/api/` para o Django). Sem origem cruzada não há
    CORS, e a sessão com CSRF funciona sem nenhum ajuste. O `django-cors-headers`
    fica só para o dev, com o Vite em `localhost:5173`.

!!! note "Nomes antigos ainda funcionam"
    `CORS_ORIGIN_WHITELIST` e `CORS_ORIGIN_ALLOW_ALL` são os nomes antigos de
    `CORS_ALLOWED_ORIGINS` e `CORS_ALLOW_ALL_ORIGINS`. A lib ainda lê os dois,
    então um grep pelo nome novo não acha a configuração antiga. Procure pelos
    dois ao auditar.

Combina com: [simplejwt](#2-djangorestframework-simplejwt-token-so-onde-precisa)
(com `Bearer` não há cookie, e o CSRF sai de cena) e
[Segurança](../referencia/security.md).

## Recap

- Decida o contrato no `REST_FRAMEWORK`: paginação **com teto**, erro com
  **código estável**, nada de `BasicAuthentication`. Tabela enorme pede
  `CursorPagination`.
- JWT **por view** limita o que um token abre. Se for global, ele vem **antes**
  da sessão. Chave errada no `SIMPLE_JWT` não avisa.
- No django-filter: `distinct=True` em relação reversa, `queryset` como
  **função do request** e ordenação por **lista fechada**.
- No drf-spectacular: schema público por **lista de permitidos**, enums com
  **nome explícito**, Swagger atrás de flag.
- Em rotas aninhadas, resolva o **pai** uma vez, com a regra de visibilidade.
- `GenericRelatedField` lê com serializers aninhados e escreve com URLs.
- CORS: origens listadas, nunca "todas com cookie". Mesmo domínio atrás de proxy
  dispensa CORS.

Voltar para [Receitas](index.md).
