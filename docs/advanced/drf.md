# API REST com DRF

Até aqui, o blog renderiza **HTML** no servidor. Agora vamos expor os **mesmos
modelos** como uma **API REST** em JSON, usando o
[Django REST Framework](https://www.django-rest-framework.org/) (DRF).

!!! quote "A ponte mental"
    O DRF é o espelho da parte web que você já conhece:

    | Web (HTML) | API (DRF) |
    | --- | --- |
    | `ModelForm` | `ModelSerializer` |
    | Template | Serializer (renderiza JSON) |
    | `ListView`/`DetailView` | `ViewSet` |
    | `urls.py` + `path` | `Router` |

    Mesma orientação a objetos, mesma filosofia — só muda o formato de saída.

## Instalação e configuração

```bash
uv add djangorestframework
```

Registre em `INSTALLED_APPS` e configure o comportamento padrão:

```python
INSTALLED_APPS = [
    # ...
    "rest_framework",
    "apps.blog",
]

REST_FRAMEWORK: dict[str, object] = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticatedOrReadOnly",
    ],
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 5,
}
```

!!! info "`IsAuthenticatedOrReadOnly`"
    Essa permissão padrão libera **leitura** (GET) para qualquer um, mas exige
    **login** para escrever (POST/PUT/DELETE). É o comportamento típico de um
    blog: todos leem, só autores publicam.

## Onde a API mora

A API é uma **camada nova sobre o mesmo app**, não um app novo: mesmos modelos,
mesmo banco, outra saída. Ela ganha um subpacote dentro do `blog`:

```bash
mkdir -p apps/blog/api
touch apps/blog/api/__init__.py
```

```text
apps/blog/
├── models.py          # já existe — a API não toca nele
├── views.py           # views HTML
├── urls.py            # rotas HTML
└── api/               # ← a camada nova
    ├── __init__.py
    ├── serializers.py # o "ModelForm" da API
    ├── views.py       # os viewsets
    └── urls.py        # o router
```

!!! tip "Por que separar `api/` de `views.py`?"
    Porque as duas camadas mudam por motivos diferentes: a página HTML muda
    quando o design muda; a API muda quando o contrato com o cliente muda. Com
    os arquivos separados, um `import` mostra na hora qual camada você está
    lendo.

## Serializers: validação e JSON

Um `ModelSerializer` faz para JSON o que o `ModelForm` faz para HTML: deriva os
campos do modelo, **valida a entrada** e **renderiza a saída**. Vamos escrever o
arquivo inteiro, começando pelos três mais simples.

```python
# apps/blog/api/serializers.py
from rest_framework import serializers

from apps.blog.models import Author, Comment, Post, Tag


class TagSerializer(serializers.ModelSerializer):
    """Serialize a :class:`~apps.blog.models.Tag`."""

    class Meta:
        model = Tag  # (1)!
        fields = ["id", "name", "slug"]  # (2)!


class AuthorSerializer(serializers.ModelSerializer):
    """Serialize an :class:`~apps.blog.models.Author` profile."""

    class Meta:
        model = Author
        fields = ["id", "display_name", "bio", "website"]  # (3)!


class CommentSerializer(serializers.ModelSerializer):
    """Serialize a :class:`~apps.blog.models.Comment`."""

    class Meta:
        model = Comment
        fields = [
            "id",
            "post",
            "author_name",
            "email",
            "body",
            "is_approved",
            "created_at",
        ]
        read_only_fields = ["is_approved", "created_at"]  # (4)!
```

1. De qual modelo os campos são derivados — o mesmo papel do `Meta.model` do
   `ModelForm`.
2. **Sempre liste os campos.** `fields = "__all__"` é um convite a vazar a
   próxima coluna que alguém adicionar no modelo.
3. Repare no que **não** está aqui: nada do `User`. E-mail, senha e permissões
   ficam no usuário; o serializer do autor só expõe o perfil público.
4. Só leitura: o leitor manda o comentário, mas quem aprova é a moderação.
   Mandar `"is_approved": true` no POST não tem efeito nenhum.

Agora o `Post`, que é o caso interessante porque tem relação:

```python
class PostSerializer(serializers.ModelSerializer):
    """Serialize a :class:`~apps.blog.models.Post`."""

    author = AuthorSerializer(read_only=True)  # (1)!
    tags = TagSerializer(many=True, read_only=True)  # (2)!
    tag_ids = serializers.PrimaryKeyRelatedField(  # (3)!
        many=True,
        write_only=True,
        queryset=Tag.objects.all(),
        source="tags",  # (4)!
        required=False,
    )

    class Meta:
        model = Post
        fields = [
            "id",
            "title",
            "slug",
            "author",
            "body",
            "tags",
            "tag_ids",
            "status",
            "published_at",
            "created_at",
        ]
        read_only_fields = ["slug", "published_at", "created_at"]  # (5)!
```

1. **Leitura**: o autor sai como objeto aninhado, não como um número solto.
2. **Leitura**: as tags saem como lista de objetos. `many=True` porque a
   relação é N:N.
3. **Escrita**: o cliente manda `"tag_ids": [1, 2]` — só as chaves. O
   `queryset` é o que o DRF usa para transformar cada id no objeto real (e
   responder 400 se o id não existir).
4. `source="tags"` liga esse campo de escrita à relação `tags` do modelo. Sem
   isso, o DRF procuraria um atributo chamado `tag_ids` no `Post`.
5. Campos derivados: o `slug` sai do título, `published_at` é carimbado no
   `save()` e `created_at` é do banco. Aceitar qualquer um dos três na entrada
   seria deixar o cliente mentir sobre eles.

!!! tip "Separar leitura de escrita"
    Aninhar objetos é ótimo para *ler* (o cliente recebe tudo mastigado), mas
    ruim para *escrever* (ele teria que reenviar o objeto inteiro só para trocar
    uma tag). O par `tags` (leitura aninhada) + `tag_ids` (escrita por chave)
    resolve os dois lados sem ambiguidade.

### O que sai: o JSON

O serializer não é teoria — dá para conversar com ele no shell:

```bash
uv run python manage.py shell
```

```pycon
>>> from apps.blog.api.serializers import PostSerializer
>>> from apps.blog.models import Post
>>> post = Post.objects.published().first()
>>> PostSerializer(post).data
```

```json
{
  "id": 4,
  "title": "From templates to DRF",
  "slug": "from-templates-to-drf",
  "author": {
    "id": 1,
    "display_name": "Demo Author",
    "bio": "Writes about Django.",
    "website": ""
  },
  "body": "The same models power server-rendered pages and a REST API.",
  "tags": [
    {"id": 6, "name": "api", "slug": "api"},
    {"id": 5, "name": "drf", "slug": "drf"}
  ],
  "status": "published",
  "published_at": "2026-08-15T16:22:45.117084Z",
  "created_at": "2026-08-15T16:22:45.117132Z"
}
```

Repare que `tag_ids` **não** aparece: ele é `write_only`. E `author` veio
inteiro, porque é o `AuthorSerializer` aninhado fazendo o trabalho.

### O que entra: validação

Na entrada, o serializer troca de papel e vira o `ModelForm`. O ciclo é o mesmo
de um formulário, com outros nomes:

| Web (form) | API (serializer) |
| --- | --- |
| `form = PostForm(request.POST)` | `serializer = PostSerializer(data=request.data)` |
| `form.is_valid()` | `serializer.is_valid()` |
| `form.errors` | `serializer.errors` |
| `form.cleaned_data` | `serializer.validated_data` |
| `form.save()` | `serializer.save()` |
| `clean_<campo>()` | `validate_<campo>(self, value)` |
| `clean()` | `validate(self, attrs)` |

Ainda no shell:

```pycon
>>> serializer = PostSerializer(data={"body": "sem título"})
>>> serializer.is_valid()
False
>>> serializer.errors
{'title': [ErrorDetail(string='This field is required.', code='required')]}
```

Essas validações vieram **de graça** do modelo: `title` é obrigatório porque o
field não aceita vazio. Para as regras que só você conhece, escreva um método
`validate_<campo>`. O `CommentSerializer` fica assim:

```python
class CommentSerializer(serializers.ModelSerializer):
    """Serialize a :class:`~apps.blog.models.Comment`."""

    class Meta:
        model = Comment
        fields = [
            "id",
            "post",
            "author_name",
            "email",
            "body",
            "is_approved",
            "created_at",
        ]
        read_only_fields = ["is_approved", "created_at"]

    def validate_body(self, value: str) -> str:
        """Reject comments too short to say anything.

        Args:
            value: The submitted comment text.

        Returns:
            The text, unchanged, when it is long enough.

        Raises:
            ValidationError: If the text has fewer than 5 visible characters.
        """
        if len(value.strip()) < 5:
            raise serializers.ValidationError("Comment is too short.")
        return value
```

Três detalhes que fazem esse método funcionar:

- O **nome** é `validate_` + o nome do campo. É por ele que o DRF acha o método;
  não existe registro nenhum.
- Ele **devolve o valor**. O que você retorna é o que vai para
  `validated_data` — dá para normalizar aqui (`return value.strip()`).
- O erro é `serializers.ValidationError`, e a mensagem sai **arquivada no
  campo**:

```pycon
>>> from apps.blog.api.serializers import CommentSerializer
>>> data = {"post": 1, "author_name": "Reader", "email": "not-an-email", "body": "ok"}
>>> serializer = CommentSerializer(data=data)
>>> serializer.is_valid()
False
>>> serializer.errors
{'email': [ErrorDetail(string='Enter a valid email address.', code='invalid')],
 'body': [ErrorDetail(string='Comment is too short.', code='invalid')]}
```

Esse dicionário é exatamente o corpo do `400` que o cliente recebe — cada erro
debaixo do campo que o causou, todos de uma vez.

!!! info "E quando a regra envolve dois campos?"
    Aí o método é `validate(self, attrs)`, que roda depois dos campos e recebe
    todos os valores juntos ("data de fim não pode ser antes da de início").
    Exemplos em **[DRF — serializers e viewsets](../referencia/drf.md#validacao-no-serializer)**.

## ViewSets: o CRUD em uma classe

Um `ViewSet` é a versão API das generic views: uma classe entrega list,
retrieve, create, update e destroy de uma vez. O arquivo inteiro:

```python
# apps/blog/api/views.py
from django.core.exceptions import PermissionDenied
from django.db.models import QuerySet
from rest_framework import viewsets
from rest_framework.serializers import BaseSerializer

from apps.blog.api.serializers import CommentSerializer, PostSerializer, TagSerializer
from apps.blog.models import Comment, Post, Tag


class TagViewSet(viewsets.ReadOnlyModelViewSet):  # (1)!
    """Read-only list/detail endpoints for tags."""

    queryset = Tag.objects.all()  # (2)!
    serializer_class = TagSerializer


class PostViewSet(viewsets.ModelViewSet):
    """Full CRUD API for posts."""

    serializer_class = PostSerializer
    lookup_field = "slug"  # (3)!

    def get_queryset(self) -> QuerySet[Post]:
        """Return posts visible to the current client."""
        base = Post.objects.select_related("author").prefetch_related("tags")  # (4)!
        if self.request.user.is_authenticated:
            return base
        return base.filter(status=Post.Status.PUBLISHED)

    def perform_create(self, serializer: BaseSerializer[Post]) -> None:
        """Attach the logged-in user's author profile to the new post."""
        user = self.request.user
        if not user.is_authenticated:
            raise PermissionDenied
        serializer.save(author=user.author_profile)  # (5)!


class CommentViewSet(viewsets.ModelViewSet):
    """CRUD API for comments, filterable by post via ``?post=<id>``."""

    serializer_class = CommentSerializer

    def get_queryset(self) -> QuerySet[Comment]:
        """Return approved comments, optionally filtered by post id."""
        queryset = Comment.objects.filter(is_approved=True)
        post_id = self.request.query_params.get("post")  # (6)!
        if post_id:
            return queryset.filter(post_id=post_id)
        return queryset
```

1. `ReadOnlyModelViewSet` só entrega `GET` (lista e detalhe). Tag se cria pelo
   admin, não pela API — e o jeito de dizer isso é escolher a classe base
   certa, não escrever permissão nenhuma.
2. Quando o conjunto é fixo, o atributo `queryset` basta. Quando ele depende de
   quem está pedindo, use `get_queryset()` — como nos outros dois.
3. A URL de detalhe passa a ser `/api/posts/<slug>/` em vez de `/api/posts/4/`.
4. Mesmo cuidado com N+1 da `ListView`: sem isso, uma lista de 5 posts faz uma
   consulta por autor e outra por conjunto de tags.
5. O autor vem do **usuário logado**, nunca do payload. É o equivalente exato
   do `form_valid` que você escreveu na `PostCreateView`.
6. `?post=3` filtra os comentários de um post. `query_params` é o `request.GET`
   do DRF.

Os ganchos são os mesmos da web, com outro nome:

| Web (CBV) | API (ViewSet) | Para quê |
| --- | --- | --- |
| `get_queryset()` | `get_queryset()` | Decidir o que o cliente pode ver |
| `form_class` | `serializer_class` | Quem valida e serializa |
| `form_valid()` | `perform_create()` | Preencher campos que o cliente não manda |
| `slug_url_kwarg` | `lookup_field` | O que identifica o objeto na URL |

!!! info "`PermissionDenied` do Django dentro do DRF?"
    Funciona: o DRF captura a exceção do Django e responde `403`. Você também
    pode levantar `rest_framework.exceptions.PermissionDenied`, que é a versão
    "nativa" e aceita uma mensagem personalizada. Nas duas o cliente recebe
    `403`.

## Routers: URLs automáticas

Um `DefaultRouter` inspeciona cada ViewSet e **gera todas as rotas REST**:

```python
# apps/blog/api/urls.py
from django.urls import URLResolver, include, path
from rest_framework.routers import DefaultRouter

from apps.blog.api.views import CommentViewSet, PostViewSet, TagViewSet

app_name = "blog-api"  # (1)!

router = DefaultRouter()
router.register("posts", PostViewSet, basename="post")  # (2)!
router.register("tags", TagViewSet, basename="tag")
router.register("comments", CommentViewSet, basename="comment")

urlpatterns: list[URLResolver] = [
    path("", include(router.urls)),
]
```

1. Namespace próprio: os nomes gerados viram `blog-api:post-list`,
   `blog-api:post-detail` — sem colidir com o `blog:post-list` das páginas HTML.
2. O `basename` é o prefixo desses nomes. Ele é **obrigatório** aqui porque
   `PostViewSet` não tem atributo `queryset` — sem ele, o router não teria de
   onde adivinhar o nome do modelo e levanta um erro na hora de subir.

Falta pendurar isso na raiz, em `config/urls.py`:

```python
from django.contrib import admin
from django.urls import URLPattern, URLResolver, include, path

urlpatterns: list[URLPattern | URLResolver] = [
    path("admin/", admin.site.urls),
    path("api/", include("apps.blog.api.urls", namespace="blog-api")),
    path("", include("apps.blog.urls", namespace="blog")),
]
```

E as rotas nascem prontas:

| Método + URL | Ação | Nome |
| --- | --- | --- |
| `GET /api/posts/` | listar (paginado) | `blog-api:post-list` |
| `POST /api/posts/` | criar (requer login) | `blog-api:post-list` |
| `GET /api/posts/<slug>/` | detalhe | `blog-api:post-detail` |
| `PUT/PATCH /api/posts/<slug>/` | atualizar | `blog-api:post-detail` |
| `DELETE /api/posts/<slug>/` | remover | `blog-api:post-detail` |

## Experimentando

Suba o servidor e abra **<http://127.0.0.1:8000/api/>** — o `DefaultRouter`
traz uma **API navegável** no próprio navegador, com formulário de POST e botão
de login. É o jeito mais rápido de testar escrita sem lutar com token.

<figure markdown="span">
  ![API navegável do DRF exibindo a lista de tags](../img/drf-browsable-api.png){ loading=lazy }
  <figcaption>A API navegável em <code>/api/tags/</code>: o JSON, os cabeçalhos e a paginação na mesma tela.</figcaption>
</figure>

Via linha de comando, leitura é pública:

```bash
curl http://127.0.0.1:8000/api/posts/
```

A resposta paginada tem o formato:

```json
{
  "count": 4,
  "next": null,
  "previous": null,
  "results": [ { "id": 1, "title": "...", "author": {...}, "tags": [...] } ]
}
```

E a validação que você escreveu responde assim:

```bash
curl -X POST http://127.0.0.1:8000/api/comments/ \
  -H "Content-Type: application/json" \
  -d '{"post": 1, "author_name": "Reader", "email": "reader@example.com", "body": "ok"}'
```

```json
{"body": ["Comment is too short."]}
```

!!! warning "`403` no `curl`, mesmo logado?"
    A configuração usa `SessionAuthentication`, que exige **cookie de sessão +
    token CSRF** — coisas que o `curl` não tem sozinho. Para escrever, use a API
    navegável (que faz login por formulário) ou, nos testes,
    `APIClient().force_authenticate(user=...)`. Autenticação por token/JWT é
    assunto de **[DRF a fundo](drf-advanced.md)**.

Nos testes, o mesmo caminho fica assim:

```python
import pytest
from rest_framework.test import APIClient

from apps.blog.models import Post


@pytest.mark.django_db
def test_api_rejects_a_too_short_comment(user, published_post: Post) -> None:
    """Field-level validation answers 400 and names the offending field."""
    client = APIClient()
    client.force_authenticate(user=user)
    response = client.post(
        "/api/comments/",
        {
            "post": published_post.pk,
            "author_name": "Reader",
            "email": "reader@example.com",
            "body": "ok",
        },
        format="json",
    )
    assert response.status_code == 400
    assert response.json() == {"body": ["Comment is too short."]}
```

!!! quote "📖 Na documentação oficial"
    - [Django REST Framework](https://www.django-rest-framework.org/)
    - [Serializers](https://www.django-rest-framework.org/api-guide/serializers/)
    - [ViewSets](https://www.django-rest-framework.org/api-guide/viewsets/)
    - [Routers](https://www.django-rest-framework.org/api-guide/routers/)

## Recapitulando

- A API é uma camada nova sobre o mesmo app: `apps/blog/api/` com
  `serializers.py`, `views.py` e `urls.py`. Os modelos não mudam.
- **Serializer** = `ModelForm` da API: `data=` na entrada, `.data` na saída;
  liste os campos à mão e proteja os derivados com `read_only_fields`.
- Separe leitura aninhada de escrita por chave (`tags` + `tag_ids` com
  `source="tags"`).
- Regra sua vira `validate_<campo>`, que **devolve o valor** e levanta
  `serializers.ValidationError` — o erro sai arquivado no campo, dentro de um
  `400`.
- **ViewSet** = CBV da API: `get_queryset` decide o que aparece,
  `perform_create` preenche o que o cliente não manda, `lookup_field` escolhe o
  identificador da URL. O N+1 continua sendo problema seu.
- **Router** gera as rotas e os nomes; `basename` é obrigatório quando o viewset
  não tem `queryset`.

Construímos web e API sobre a mesma base. Falta garantir que tudo continue
funcionando conforme o projeto cresce — os **[Testes](testing.md)**.
