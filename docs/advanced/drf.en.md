# REST API with DRF

So far, the blog renders **HTML** on the server. Now we're going to expose the **same
models** as a **REST API** in JSON, using the
[Django REST Framework](https://www.django-rest-framework.org/) (DRF).

!!! quote "The mental bridge"
    DRF is the mirror of the web part you already know:

    | Web (HTML) | API (DRF) |
    | --- | --- |
    | `ModelForm` | `ModelSerializer` |
    | Template | Serializer (renders JSON) |
    | `ListView`/`DetailView` | `ViewSet` |
    | `urls.py` + `path` | `Router` |

    Same object orientation, same philosophy — only the output format changes.

## Installation and configuration

```bash
uv add djangorestframework
```

Register it in `INSTALLED_APPS` and configure the default behavior:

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
    This default permission allows **reading** (GET) for anyone, but requires
    **login** to write (POST/PUT/DELETE). It's the typical behavior of a
    blog: everyone reads, only authors publish.

## Where the API lives

The API is a **new layer over the same app**, not a new app: same models, same
database, different output. It gets a subpackage inside `blog`:

```bash
mkdir -p apps/blog/api
touch apps/blog/api/__init__.py
```

```text
apps/blog/
├── models.py          # already there — the API never touches it
├── views.py           # HTML views
├── urls.py            # HTML routes
└── api/               # ← the new layer
    ├── __init__.py
    ├── serializers.py # the API's "ModelForm"
    ├── views.py       # the viewsets
    └── urls.py        # the router
```

!!! tip "Why separate `api/` from `views.py`?"
    Because the two layers change for different reasons: the HTML page changes
    when the design changes; the API changes when the contract with the client
    changes. With the files apart, one `import` tells you instantly which layer
    you are reading.

## Serializers: validation and JSON

A `ModelSerializer` does for JSON what `ModelForm` does for HTML: it derives the
fields from the model, **validates the input** and **renders the output**. Let's
write the whole file, starting with the three simple ones.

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

1. Which model the fields are derived from — the same job `Meta.model` does on a
   `ModelForm`.
2. **Always list the fields.** `fields = "__all__"` is an invitation to leak the
   next column somebody adds to the model.
3. Notice what is **not** here: nothing from `User`. Email, password and
   permissions stay on the user; the author serializer exposes the public
   profile only.
4. Read-only: the reader submits the comment, moderation decides on approval.
   Sending `"is_approved": true` in the POST does nothing at all.

Now `Post`, the interesting one, because it has relations:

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

1. **Reading**: the author comes out as a nested object, not a bare number.
2. **Reading**: tags come out as a list of objects. `many=True` because the
   relation is N:N.
3. **Writing**: the client sends `"tag_ids": [1, 2]` — keys only. The `queryset`
   is what DRF uses to turn each id into the real object (and to answer 400 when
   an id does not exist).
4. `source="tags"` binds this write field to the model's `tags` relation.
   Without it, DRF would look for an attribute called `tag_ids` on `Post`.
5. Derived fields: `slug` comes from the title, `published_at` is stamped in
   `save()` and `created_at` belongs to the database. Accepting any of the three
   on input would let the client lie about them.

!!! tip "Separate reading from writing"
    Nesting objects is great for *reading* (the client gets everything chewed),
    and bad for *writing* (it would have to resend the whole object just to swap
    a tag). The `tags` (nested read) + `tag_ids` (write by key) pair settles both
    sides with no ambiguity.

### What comes out: the JSON

The serializer is not theory — you can talk to it in the shell:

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

Notice `tag_ids` is **not** there: it is `write_only`. And `author` came out
whole, because the nested `AuthorSerializer` did the work.

### What goes in: validation

On the way in, the serializer swaps roles and becomes the `ModelForm`. The cycle
is a form's, under different names:

| Web (form) | API (serializer) |
| --- | --- |
| `form = PostForm(request.POST)` | `serializer = PostSerializer(data=request.data)` |
| `form.is_valid()` | `serializer.is_valid()` |
| `form.errors` | `serializer.errors` |
| `form.cleaned_data` | `serializer.validated_data` |
| `form.save()` | `serializer.save()` |
| `clean_<field>()` | `validate_<field>(self, value)` |
| `clean()` | `validate(self, attrs)` |

Still in the shell:

```pycon
>>> serializer = PostSerializer(data={"body": "no title"})
>>> serializer.is_valid()
False
>>> serializer.errors
{'title': [ErrorDetail(string='This field is required.', code='required')]}
```

Those checks came **for free** from the model: `title` is required because the
field does not accept empty. For the rules only you know, write a
`validate_<field>` method. `CommentSerializer` becomes:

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

Three details make that method work:

- The **name** is `validate_` + the field name. That is how DRF finds it; there
  is no registration anywhere.
- It **returns the value**. What you return is what lands in `validated_data`,
  so this is also the place to normalise (`return value.strip()`).
- The error is a `serializers.ValidationError`, and the message comes out
  **filed under the field**:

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

That dictionary is exactly the body of the `400` the client receives — each
error under the field that caused it, all of them at once.

!!! info "And when the rule spans two fields?"
    Then the method is `validate(self, attrs)`, which runs after the fields and
    receives all values together ("end date cannot precede start date").
    Examples in
    **[DRF — serializers and viewsets](../referencia/drf.md#validation-in-the-serializer)**.

## ViewSets: CRUD in one class

A `ViewSet` is the API version of the generic views: one class delivers list,
retrieve, create, update and destroy at once. The whole file:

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

1. `ReadOnlyModelViewSet` only serves `GET` (list and detail). Tags are created
   in the admin, not through the API — and the way to say that is picking the
   right base class, not writing a permission.
2. When the set is fixed, the `queryset` attribute is enough. When it depends on
   who is asking, use `get_queryset()` — as the other two do.
3. The detail URL becomes `/api/posts/<slug>/` instead of `/api/posts/4/`.
4. Same N+1 care as `ListView`: without this, a list of 5 posts runs one query
   per author and another per tag set.
5. The author comes from the **logged-in user**, never from the payload. It is
   the exact counterpart of the `form_valid` you wrote in `PostCreateView`.
6. `?post=3` narrows the comments to one post. `query_params` is DRF's
   `request.GET`.

The hooks are the web ones, renamed:

| Web (CBV) | API (ViewSet) | What for |
| --- | --- | --- |
| `get_queryset()` | `get_queryset()` | Deciding what the client may see |
| `form_class` | `serializer_class` | Who validates and serialises |
| `form_valid()` | `perform_create()` | Filling fields the client does not send |
| `slug_url_kwarg` | `lookup_field` | What identifies the object in the URL |

!!! info "Django's `PermissionDenied` inside DRF?"
    It works: DRF catches Django's exception and answers `403`. You can also
    raise `rest_framework.exceptions.PermissionDenied`, the native one, which
    takes a custom message. Either way the client gets a `403`.

## Routers: automatic URLs

A `DefaultRouter` inspects each ViewSet and **generates every REST route**:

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

1. A namespace of its own: the generated names become `blog-api:post-list`,
   `blog-api:post-detail` — never colliding with the HTML pages'
   `blog:post-list`.
2. `basename` is the prefix of those names. It is **required** here because
   `PostViewSet` has no `queryset` attribute — without it, the router has no way
   to guess the model name and raises at startup.

It still has to be hung at the root, in `config/urls.py`:

```python
from django.contrib import admin
from django.urls import URLPattern, URLResolver, include, path

urlpatterns: list[URLPattern | URLResolver] = [
    path("admin/", admin.site.urls),
    path("api/", include("apps.blog.api.urls", namespace="blog-api")),
    path("", include("apps.blog.urls", namespace="blog")),
]
```

And the routes are born ready:

| Method + URL | Action | Name |
| --- | --- | --- |
| `GET /api/posts/` | list (paginated) | `blog-api:post-list` |
| `POST /api/posts/` | create (login required) | `blog-api:post-list` |
| `GET /api/posts/<slug>/` | detail | `blog-api:post-detail` |
| `PUT/PATCH /api/posts/<slug>/` | update | `blog-api:post-detail` |
| `DELETE /api/posts/<slug>/` | delete | `blog-api:post-detail` |

## Trying it out

Start the server and open **<http://127.0.0.1:8000/api/>** — the `DefaultRouter`
ships a **browsable API** right in the browser, with a POST form and a login
button. It is the quickest way to test writes without fighting tokens.

<figure markdown="span">
  ![DRF browsable API showing the tag list](../img/drf-browsable-api.png){ loading=lazy }
  <figcaption>The browsable API at <code>/api/tags/</code>: JSON, headers and pagination on one screen.</figcaption>
</figure>

From the command line, reading is public:

```bash
curl http://127.0.0.1:8000/api/posts/
```

The paginated response looks like:

```json
{
  "count": 4,
  "next": null,
  "previous": null,
  "results": [ { "id": 1, "title": "...", "author": {...}, "tags": [...] } ]
}
```

And the validation you wrote answers like this:

```bash
curl -X POST http://127.0.0.1:8000/api/comments/ \
  -H "Content-Type: application/json" \
  -d '{"post": 1, "author_name": "Reader", "email": "reader@example.com", "body": "ok"}'
```

```json
{"body": ["Comment is too short."]}
```

!!! warning "`403` from `curl`, even when logged in?"
    The configuration uses `SessionAuthentication`, which needs a **session
    cookie + CSRF token** — things `curl` does not have on its own. To write, use
    the browsable API (it logs in through a form) or, in tests,
    `APIClient().force_authenticate(user=...)`. Token/JWT authentication is the
    subject of **[DRF in depth](drf-advanced.md)**.

In tests, the same path looks like this:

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

!!! quote "📖 In the official docs"
    - [Django REST Framework](https://www.django-rest-framework.org/)
    - [Serializers](https://www.django-rest-framework.org/api-guide/serializers/)
    - [ViewSets](https://www.django-rest-framework.org/api-guide/viewsets/)
    - [Routers](https://www.django-rest-framework.org/api-guide/routers/)

## Recap

- The API is a new layer over the same app: `apps/blog/api/` with
  `serializers.py`, `views.py` and `urls.py`. The models do not change.
- **Serializer** = the API's `ModelForm`: `data=` on the way in, `.data` on the
  way out; list the fields by hand and protect derived ones with
  `read_only_fields`.
- Separate nested reading from key-based writing (`tags` + `tag_ids` with
  `source="tags"`).
- A rule of your own becomes `validate_<field>`, which **returns the value** and
  raises `serializers.ValidationError` — the error comes out filed under the
  field, inside a `400`.
- **ViewSet** = the API's CBV: `get_queryset` decides what shows up,
  `perform_create` fills what the client does not send, `lookup_field` picks the
  URL identifier. N+1 is still your problem.
- **Router** generates the routes and their names; `basename` is required when
  the viewset has no `queryset`.

We built web and API on the same foundation. What's left is making sure it all
keeps working as the project grows — **[Testing](testing.md)**.
