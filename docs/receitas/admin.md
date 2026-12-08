# Receitas: admin turbinado

Em projeto pequeno, o admin é um CRUD de conveniência. Em projeto com dezenas
de models e anos de dados, ele vira a **ferramenta de trabalho do time
interno** — e começa a doer: o select de autor demora para abrir, a listagem
faz centenas de consultas, o filtro lateral lista 40 000 opções.

Esta página junta as receitas que resolvem essas dores, **na ordem certa**:
primeiro o que o próprio Django já faz, depois as bibliotecas quando o nativo
não chega. O básico do admin está no [tutorial](../tutorial/admin.md) e na
[referência](../referencia/admin.md); aqui o foco é escala.

!!! quote "Pensa como criança 🧒"
    O admin é a **caixa de brinquedos** da sala. Com dez brinquedos, você vira
    a caixa no chão e acha tudo. Com dez mil, precisa de **gavetas com
    etiqueta** (filtros), de alguém que **busca para você** quando você diz o
    começo do nome (autocomplete) e de **prateleiras que você arruma com a
    mão** (arrastar e soltar). E de uma regra: não tire tudo da caixa de uma vez
    só para olhar um brinquedo.

## Caso de uso

O blog do projeto `example/` (`Post`, `Author`, `Tag`, `Comment`) cresceu. O
time editorial usa o admin o dia todo e reclama:

- "A lista de posts **demora** para carregar."
- "Para escolher o **post** de um comentário, o select carrega todos os posts."
- "Na moderação, quero escolher o **autor** primeiro e ver **só os posts
  dele**."
- "O filtro lateral de autor ficou **gigante**."
- "Quero definir a **ordem das tags** no menu arrastando."
- "Preciso **exportar** o que filtrei para uma planilha."

## Receitas

### 1. Admin nativo — `list_select_related`, `autocomplete_fields` e `search_fields`

!!! quote "📖 Documentação oficial"
    - [The Django admin site](https://docs.djangoproject.com/en/stable/ref/contrib/admin/)

Antes de instalar qualquer coisa, configure o que o Django já tem. Metade das
reclamações acima some aqui.

```python
# apps/blog/admin.py
from django.contrib import admin
from django.db.models import Count, QuerySet
from django.http import HttpRequest

from apps.blog.models import Author, Comment, Post, Tag


@admin.register(Post)
class PostAdmin(admin.ModelAdmin):
    """Post admin tuned for large tables."""

    list_display = ["title", "author", "status", "comment_count", "tag_names"]
    list_filter = ["status", ("author", admin.RelatedOnlyFieldListFilter)]
    list_select_related = ["author"]
    list_per_page = 50
    search_fields = ["title", "=slug", "author__display_name"]
    autocomplete_fields = ["author", "tags"]
    show_full_result_count = False

    def get_queryset(self, request: HttpRequest) -> QuerySet[Post]:
        """Annotate the comment count and prefetch tags for the list.

        Args:
            request: The current admin request.

        Returns:
            Posts with ``comment_count`` and their tags preloaded.
        """
        return (
            super()
            .get_queryset(request)
            .annotate(comment_count=Count("comments"))
            .prefetch_related("tags")
        )

    @admin.display(description="Comentários", ordering="comment_count")
    def comment_count(self, obj: Post) -> int:
        """Return the annotated number of comments.

        Args:
            obj: The post of the current row.

        Returns:
            How many comments the post has.
        """
        return getattr(obj, "comment_count", 0)

    @admin.display(description="Tags")
    def tag_names(self, obj: Post) -> str:
        """Return the post's tags, read from the prefetch cache.

        Args:
            obj: The post of the current row.

        Returns:
            Tag names joined by commas.
        """
        return ", ".join(tag.name for tag in obj.tags.all())


@admin.register(Author)
class AuthorAdmin(admin.ModelAdmin):
    """Authors; ``search_fields`` feeds every autocomplete pointing here."""

    list_display = ["display_name", "user"]
    list_select_related = ["user"]
    search_fields = ["display_name", "user__username"]


@admin.register(Tag)
class TagAdmin(admin.ModelAdmin):
    """Tags; searchable so posts can pick them by autocomplete."""

    list_display = ["name", "slug"]
    search_fields = ["name"]


@admin.register(Comment)
class CommentAdmin(admin.ModelAdmin):
    """Comment moderation; the post is picked by autocomplete."""

    list_display = ["author_name", "post", "is_approved", "created_at"]
    list_select_related = ["post"]
    list_filter = ["is_approved"]
    search_fields = ["author_name", "body"]
    autocomplete_fields = ["post"]
```

Com 20 posts ou com 20 000, essa listagem faz o **mesmo número de
consultas**. Sem o `get_queryset`, seriam duas consultas a mais **por
linha**: uma para contar comentários, outra para as tags.

!!! warning "Onde o N+1 se esconde no admin"
    Para `ForeignKey` que aparece direto em `list_display` (como `author`), o
    Django já aplica `select_related` sozinho. O N+1 vem de três lugares que
    ele **não** adivinha:

    - método em `list_display` que acessa **ManyToMany** ou relação reversa
      (`obj.tags.all()`, `obj.comments.count()`) → `prefetch_related` ou
      `annotate` no `get_queryset`;
    - `__str__` do model relacionado que acessa **outra** relação (o
      `__str__` de `Comment` usa `self.post`) → caminho completo em
      `list_select_related`;
    - colunas com `__` (`author__user__email`) → inclua o caminho em
      `list_select_related`.

    Meça com o [Debug Toolbar](../referencia/performance.md) aberto na
    listagem, não no olho.

!!! danger "Select com a tabela inteira dentro"
    Sem configuração, todo `ForeignKey` no formulário vira um `<select>` com
    **todas as linhas** da tabela relacionada. Com 50 000 posts, a tela de um
    comentário renderiza 50 000 `<option>` — e faz isso de novo em cada linha
    de um inline. Use `autocomplete_fields` (busca por AJAX) ou
    `raw_id_fields` (só o id, com lupa). Para filtros laterais, o mesmo
    problema: `RelatedOnlyFieldListFilter` mostra só os autores que têm post,
    mas ainda lista todos eles.

!!! warning "`autocomplete_fields` exige `search_fields` do outro lado"
    O `AuthorAdmin` **precisa** declarar `search_fields`, ou o `manage.py check`
    falha com `admin.E040`. A busca também respeita o `get_queryset` e a
    permissão de visualização do admin de destino: quem não pode ver autores
    não consegue buscá-los.

!!! tip "Busca barata em tabela grande"
    `search_fields = ["title"]` gera `ILIKE '%termo%'`, que não usa índice. Para
    campos de código ou slug, use os prefixos: `"=slug"` (igualdade exata) e
    `"^title"` (começa com). E `show_full_result_count = False` evita o
    `COUNT(*)` extra da tabela inteira a cada busca ou filtro.

!!! tip "Admin como ferramenta de leitura"
    Em sistemas com regra de negócio séria (dinheiro, estoque, trilhas de
    auditoria), um padrão que funciona bem é: o admin **lê e investiga**, e
    toda mudança de estado passa pelos services. Modelos de trilha ficam
    somente leitura (`has_add_permission`, `has_change_permission` e
    `has_delete_permission` retornando `False`), e as **ações** do admin
    chamam a mesma função de service que a API chama — nunca um
    `queryset.update()` que pula validação, sinais e histórico. Veja o porquê
    em [Dados e auditoria](data-audit.md).

**Combina com:** tudo abaixo. As libs desta página **assumem** que o nativo já
está configurado.

### 2. django-autocomplete-light — autocomplete fora do admin e campos dependentes

!!! quote "📖 Documentação oficial"
    - [django-autocomplete-light](https://django-autocomplete-light.readthedocs.io/en/master/)

O `autocomplete_fields` nativo resolve o admin. O `dal` entra quando você
precisa de autocomplete **em forms do site** (não só no admin), ou de um campo
que **depende de outro**: escolher o autor e o select de post mostrar só os
posts dele.

```bash
uv add django-autocomplete-light
```

```python
# config/settings.py
INSTALLED_APPS: list[str] = [
    "dal",
    "dal_select2",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "apps.core",
    "apps.accounts",
    "apps.blog",
]
```

Cada select é alimentado por uma **view JSON**. A view de posts lê os valores
**encaminhados** (`forwarded`) pelo formulário:

```python
# apps/blog/autocomplete.py
from dal_select2.views import Select2QuerySetView
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db.models import QuerySet

from apps.blog.models import Author, Post


class AuthorAutocomplete(LoginRequiredMixin, Select2QuerySetView):
    """JSON endpoint feeding the author select, searched by display name."""

    model = Author
    search_fields = ["display_name", "user__username"]

    def get_queryset(self) -> QuerySet[Author]:
        """Return the matching authors in a stable order.

        Returns:
            Authors whose name matches the typed text.
        """
        return super().get_queryset().order_by("display_name")


class PostAutocomplete(LoginRequiredMixin, Select2QuerySetView):
    """JSON endpoint feeding the post select, narrowed by forwarded values.

    Reads two forwarded keys: ``author`` (the id picked in another field of
    the same form) and ``published_only`` (a constant fixed by the form).
    """

    model = Post
    search_fields = ["title"]

    def get_queryset(self) -> QuerySet[Post]:
        """Return the posts the current user may pick.

        Returns:
            Posts matching the typed text, filtered by the forwarded author
            and, for non-staff users or when asked, by publication status.
        """
        queryset = super().get_queryset().select_related("author")
        author_id = self.forwarded.get("author")
        if author_id:
            queryset = queryset.filter(author_id=author_id)
        if self.forwarded.get("published_only") or not self.request.user.is_staff:
            queryset = queryset.published()
        return queryset.order_by("-created_at")
```

```python
# apps/blog/urls.py
from django.urls import URLPattern, path

from apps.blog import views
from apps.blog.autocomplete import AuthorAutocomplete, PostAutocomplete

app_name = "blog"

urlpatterns: list[URLPattern] = [
    path("", views.PostListView.as_view(), name="post-list"),
    path("posts/new/", views.PostCreateView.as_view(), name="post-create"),
    path("posts/<slug:slug>/", views.PostDetailView.as_view(), name="post-detail"),
    path("posts/<slug:slug>/edit/", views.PostUpdateView.as_view(), name="post-update"),
    path(
        "posts/<slug:slug>/delete/", views.PostDeleteView.as_view(), name="post-delete"
    ),
    path(
        "posts/<slug:slug>/comment/",
        views.CommentCreateView.as_view(),
        name="comment-create",
    ),
    path(
        "autocomplete/authors/",
        AuthorAutocomplete.as_view(),
        name="author-autocomplete",
    ),
    path(
        "autocomplete/posts/",
        PostAutocomplete.as_view(),
        name="post-autocomplete",
    ),
]
```

O formulário declara o encaminhamento. `"author"` manda o valor do campo
`author` do mesmo form; `forward.Const` manda um valor fixo:

```python
# apps/blog/admin_forms.py
from dal import forward
from dal_select2.widgets import ModelSelect2
from django import forms

from apps.blog.models import Author, Comment


class CommentModerationForm(forms.ModelForm):
    """Admin form where picking an author narrows the post select.

    ``author`` is not a model field: it only exists so its value can be
    forwarded to the post autocomplete, which filters by it.
    """

    author = forms.ModelChoiceField(
        queryset=Author.objects.all(),
        required=False,
        label="Autor do post",
        widget=ModelSelect2(url="blog:author-autocomplete"),
    )

    class Meta:
        model = Comment
        fields = ["author", "post", "author_name", "email", "body", "is_approved"]
        widgets = {
            "post": ModelSelect2(
                url="blog:post-autocomplete",
                forward=["author", forward.Const(True, "published_only")],
            ),
        }
```

```python
# apps/blog/admin.py
from django.contrib import admin

from apps.blog.admin_forms import CommentModerationForm
from apps.blog.models import Comment


@admin.register(Comment)
class CommentAdmin(admin.ModelAdmin):
    """Comment moderation with a dependent post select."""

    form = CommentModerationForm
    list_display = ["author_name", "post", "is_approved", "created_at"]
    list_select_related = ["post"]
    list_filter = ["is_approved"]
    search_fields = ["author_name", "body"]
```

O mesmo `CommentModerationForm` funciona numa view comum do site: basta
renderizar `{{ form.media }}` no template.

!!! danger "A view de autocomplete é uma URL pública"
    A view do `dal` é um endpoint JSON como qualquer outro, e **não exige
    login por padrão**: só a criação de itens (`create_field`) checa
    permissão. Sem `LoginRequiredMixin`, qualquer pessoa lista seus autores
    digitando letras. E não basta logar: **restrinja o `get_queryset` ao que
    o usuário pode ver** (o post de rascunho, o dado de outro cliente). Em
    produção, toda view de autocomplete filtra pelo escopo do usuário antes de
    aplicar a busca.

!!! warning "`dal` antes do admin no `INSTALLED_APPS`"
    A documentação oficial pede `dal` e `dal_select2` **antes** de
    `django.contrib.admin`, para que os templates de widget do `dal`
    sobrescrevam os do admin.

!!! warning "O que chega em `forwarded` é texto do navegador"
    `self.forwarded` vem do JavaScript: ids chegam como string e qualquer um
    pode mandar qualquer valor. Trate como entrada de usuário — filtre pelo
    escopo do usuário **depois** de aplicar o valor encaminhado, nunca confie
    nele para liberar acesso.

!!! tip "Uma view, várias flags — com moderação"
    `forward.Const(True, "published_only")` deixa uma única view servir vários
    formulários com pequenas variações. É prático, mas uma view com dez flags
    vira um labirinto de `if`. Quando o comportamento muda de verdade, crie
    outra view.

!!! info "dal 5"
    A versão 5 exige Django 5.2+, mantém o `dal_select2` e traz um front
    novo, `dal_alight` (web component, sem jQuery). Se o seu código
    sobrescreve `get_create_option()` (para traduzir o "Create" da opção de
    criar, por exemplo) ou `post()`, leia o
    [guia de upgrade](https://django-autocomplete-light.readthedocs.io/en/master/upgrade_from_v4_to_v5.html):
    os ganchos mudaram.

**Combina com:** `django-taggit` (extra `django-autocomplete-light[tags]`) e
`django-filter`, quando o mesmo autocomplete alimenta filtros de listagem do
site.

### 3. django-admin-autocomplete-filter — filtro lateral com busca

!!! quote "📖 Documentação oficial"
    - [django-admin-autocomplete-filter](https://github.com/farhan0581/django-admin-autocomplete-filter)

O `list_filter = ["author"]` desenha **um link por autor** na barra lateral.
Com milhares de autores, a barra vira um rolo infinito e a página fica
pesada. Esta lib troca o filtro por um **campo com busca**, reaproveitando o
autocomplete nativo do admin.

```bash
uv add django-admin-autocomplete-filter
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
    "rest_framework",
    "admin_auto_filters",
    "apps.core",
    "apps.accounts",
    "apps.blog",
]
```

```python
# apps/blog/admin.py
from typing import Any

from admin_auto_filters.filters import AutocompleteFilter
from django.contrib import admin
from django.db.models import Model, QuerySet

from apps.blog.models import Author, Post


class AuthorFilter(AutocompleteFilter):
    """Sidebar filter that searches authors instead of listing all of them."""

    title = "Autor"
    field_name = "author"

    @staticmethod
    def get_queryset_for_field(model: type[Model], name: str) -> QuerySet[Any]:
        """Return every row of the related model the filter points at.

        Overridden because the library's version calls a descriptor method
        whose signature changed in Django 6.1.

        Args:
            model: The model being listed in the changelist.
            name: The relation the filter is declared on.

        Returns:
            All rows of the related model, from its default manager.
        """
        related_model = model._meta.get_field(name).related_model
        return related_model._default_manager.all()


@admin.register(Post)
class PostAdmin(admin.ModelAdmin):
    """Posts filtered by a searchable author box."""

    list_display = ["title", "author", "status"]
    list_filter = [AuthorFilter, "status"]
    list_select_related = ["author"]
    search_fields = ["title"]


@admin.register(Author)
class AuthorAdmin(admin.ModelAdmin):
    """Authors; ``search_fields`` is what the filter searches."""

    list_display = ["display_name", "user"]
    search_fields = ["display_name", "user__username"]
```

!!! danger "Lib parada: quebra no Django 6.1"
    A última versão (0.7.1) é de **setembro de 2021**. Testamos no Django 6.0:
    funciona. No **Django 6.1** a listagem quebra com
    `TypeError: ForwardManyToOneDescriptor.get_queryset() missing 1 required
    keyword-only argument: 'instance'`, porque a lib chama um método interno
    do Django que mudou de assinatura. O `get_queryset_for_field` acima
    contorna o problema (e funciona nas duas versões). Isso é exatamente o
    risco de depender de uma lib fina e sem manutenção: antes de adotar, veja
    a seção [O que ficou de fora](../libs/production-stack.md) — talvez
    `RelatedOnlyFieldListFilter` mais um bom `search_fields` bastem.

!!! warning "`search_fields` no admin de destino é obrigatório"
    O filtro usa a busca do `AuthorAdmin`. Sem `search_fields` lá, o campo
    abre vazio.

!!! warning "Cuidado com `Media` herdado"
    Para injetar o JavaScript do filtro, a lib **escreve** na classe `Media` do
    seu `ModelAdmin`. Se o admin herda `class Media` de uma classe base
    compartilhada, quem é alterada é a **base** — e o JS vaza para todos os
    admins filhos. Por isso é comum ver, em projetos reais, um `class Media:
    pass` vazio em cada admin que usa o filtro: ele dá a cada admin a sua
    própria classe.

**Combina com:** `autocomplete_fields` nativo (mesma busca, mesmo
`search_fields`) e `django-autocomplete-light` quando o filtro precisa de
regras de escopo próprias.

### 4. django-admin-sortable2 — ordenar arrastando

!!! quote "📖 Documentação oficial"
    - [django-admin-sortable2](https://django-admin-sortable2.readthedocs.io/en/latest/)

O editor quer escolher a ordem das tags no menu do site. Em vez de digitar
números num campo `position`, ele arrasta as linhas na listagem do admin.

```bash
uv add django-admin-sortable2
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
    "rest_framework",
    "adminsortable2",
    "apps.core",
    "apps.accounts",
    "apps.blog",
]
```

O model precisa de um campo inteiro de posição, e ele tem que ser o
**primeiro** item de `Meta.ordering`:

```python
# apps/blog/models.py
from django.db import models

from apps.core.models import SluggedModel


class Tag(SluggedModel):
    """A label whose menu order is chosen by drag and drop in the admin."""

    name = models.CharField(max_length=40, unique=True)
    position = models.PositiveIntegerField(default=0, db_index=True)

    class Meta:
        db_table = "blog_tag"
        ordering = ["position"]

    def __str__(self) -> str:
        """Return the tag name."""
        return self.name
```

```python
# apps/blog/admin.py
from adminsortable2.admin import SortableAdminMixin
from django.contrib import admin

from apps.blog.models import Tag


@admin.register(Tag)
class TagAdmin(SortableAdminMixin, admin.ModelAdmin):
    """Tags ordered by drag and drop."""

    list_display = ["name", "slug"]
    search_fields = ["name"]
```

```bash
python manage.py makemigrations blog
python manage.py migrate
python manage.py reorder blog.Tag
```

O `reorder` numera as linhas que já existiam (todas nasceram com `0`).

!!! warning "O mixin vem antes do `ModelAdmin`"
    `class TagAdmin(SortableAdminMixin, admin.ModelAdmin)` — nessa ordem. Para
    ordenar **inlines** (`SortableInlineAdminMixin`), o admin pai precisa
    herdar de `SortableAdminBase`.

!!! warning "Reordenar usa `bulk_update`"
    Arrastar uma linha grava as novas posições com `bulk_update()`: sem
    `save()`, sem sinais. Ou seja, **não gera versão no reversion** nem
    dispara regras do dirtyfields. Para a ordem de um menu, tudo bem; se a
    posição tem valor de negócio auditável, isso importa.

!!! tip "Arrastar só funciona na ordem padrão"
    Se o usuário clica no cabeçalho de outra coluna para ordenar, o arrastar
    é desligado naquela visão. É proposital: a posição só faz sentido na ordem
    da própria posição.

**Combina com:** o `Meta.ordering` do model (a ordem vale no site todo, não só
no admin).

### 5. django-import-export no admin — exportar o que você filtrou { #import-export-no-admin }

!!! quote "📖 Documentação oficial"
    - [django-import-export](https://django-import-export.readthedocs.io/en/stable/)

O `Resource`, o ensaio antes de gravar e as pegadinhas de N+1 estão na
receita de [Dados e auditoria](data-audit.md#django-import-export). No admin,
o detalhe que importa é que a **exportação respeita a busca e os filtros** da
listagem: o editor filtra, clica em exportar e recebe exatamente aquilo.

```python
# apps/blog/admin.py
from django.contrib import admin
from import_export.admin import ImportExportMixin
from reversion.admin import VersionAdmin

from apps.blog.models import Post
from apps.blog.resources import PostResource


@admin.register(Post)
class PostAdmin(ImportExportMixin, VersionAdmin):
    """Post admin with import/export buttons and revision history."""

    resource_classes = [PostResource]
    list_display = ["title", "author", "status"]
    list_filter = ["status"]
    list_select_related = ["author"]
    search_fields = ["title"]
```

!!! tip "Dá para empilhar com o `VersionAdmin`"
    O import-export guarda o `change_list_template` que já existia e desenha
    os botões por cima. Por isso `ImportExportMixin` + `VersionAdmin` mostra
    os botões de importar, exportar **e** recuperar apagados na mesma tela.

!!! tip "Só exportar? Use a ação"
    Se o time não deve importar nada pelo admin, use `ExportActionMixin`: a
    exportação vira uma **ação** sobre as linhas marcadas, e o botão de
    importar nem aparece. Separe também as permissões: o import-export
    respeita `IMPORT_EXPORT_IMPORT_PERMISSION_CODE` e
    `IMPORT_EXPORT_EXPORT_PERMISSION_CODE`.

**Combina com:** `django-reversion` (cada linha importada pelo admin vira
revisão quando o admin é `VersionAdmin`).

### 6. Texto rico no admin — não use `django-summernote`

Muitos projetos antigos instalam o `django-summernote` para ter um editor
rico no admin. Não recomendamos para projeto novo: ele é construído sobre
jQuery, os plugins extras costumam virar arquivos JavaScript copiados para
dentro do projeto, e o HTML que ele grava precisa de sanitização igual a
qualquer outro editor.

Prefira um editor moderno mantido (`django-tinymce` ou `django-ckeditor-5`),
sempre com sanitização do HTML na saída. A comparação e o exemplo estão em
[Libs de UI: editores WYSIWYG](../libs/ui-libs.md).

## Recap

- **Nativo primeiro**: `list_select_related` para FK aninhada,
  `get_queryset` com `annotate`/`prefetch_related` para colunas calculadas,
  `autocomplete_fields` ou `raw_id_fields` contra select gigante,
  `search_fields` com `=`/`^`, `show_full_result_count = False`.
- **dal**: para autocomplete fora do admin e campos dependentes (`forward`);
  a view JSON precisa de login **e** de escopo.
- **admin-autocomplete-filter**: resolve o filtro lateral gigante, mas está
  parado desde 2021 e precisa de um ajuste para o Django 6.1.
- **admin-sortable2**: arrastar para ordenar; `ordering[0]` é a posição, e
  reordenar não passa pelo `save()`.
- **import-export no admin**: exporta o que foi filtrado; empilha com
  `VersionAdmin`.
- **Editor rico**: fuja do summernote; use um editor mantido e sanitize.

Voltar para [Receitas](index.md).
