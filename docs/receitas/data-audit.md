# Receitas: dados e auditoria

A página [Libs de dados](../libs/data-libs.md) apresenta o catálogo: o que cada
biblioteca faz e o "olá, mundo" dela. Esta página vai um passo além. Ela junta
as **receitas que sobrevivem em produção**, com as pegadinhas que só aparecem
quando o sistema tem anos de dados, vários times mexendo e tarefas em
background salvando models sem passar pelo admin.

O grupo é o mesmo da [Stack de produção](../libs/production-stack.md): versões
com `django-reversion`, "o que mudou?" com `django-dirtyfields`, planilhas com
`django-import-export`, tags livres com `django-taggit` e, como opção, os
mixins de model do `django-extensions`.

!!! quote "Pensa como criança 🧒"
    Pensa num **caderno de lição de casa** que a professora corrige. A
    **fotocópia de cada página** guardada na gaveta é o reversion: dá para
    voltar ao desenho de ontem. A **caneta marca-texto** que destaca só o que
    você apagou e reescreveu é o dirtyfields. A **máquina de xerox** que copia
    a lista da turma para dentro do caderno (e de volta) é o import-export. E
    os **adesivos coloridos** na capa são as tags. Cada um resolve uma coisa,
    mas todos mexem no mesmo caderno.

## Caso de uso

O blog do projeto `example/` (`Post`, `Author`, `Tag`, `Comment`) virou o
produto principal da empresa. Agora o editor-chefe pede:

- "Quero ver **quem mudou** um post, **o que mudou** e **desfazer** pelo admin
  — inclusive quando a mudança veio de uma tarefa, não de uma tela."
- "Quando um post for **publicado**, avise o time. Só quando o status mudar de
  verdade, não a cada save."
- "Recebi **500 posts numa planilha**. Quero conferir antes de gravar, e
  reimportar a mesma planilha sem duplicar nada."
- "Os autores querem **palavras-chave livres** além das tags oficiais."
- "Alguns autores saem da empresa: quero **desativar** sem apagar."

## Receitas

### 1. django-reversion — versões que funcionam fora do admin

!!! quote "📖 Documentação oficial"
    - [django-reversion](https://django-reversion.readthedocs.io/en/stable/)
    - [Comandos de gestão (`deleterevisions`)](https://django-reversion.readthedocs.io/en/stable/commands.html)

```bash
uv add django-reversion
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
    "reversion",
    "apps.core",
    "apps.accounts",
    "apps.blog",
]
```

```bash
python manage.py migrate
```

Registre os models **no próprio `models.py`**, com o decorator. Assim o
registro existe em qualquer processo que importar o model (servidor web,
worker do Celery, comando de gestão), e não só quando o admin carrega. Abaixo,
só os campos que importam para a receita; o model completo está em
`example/apps/blog/models.py`.

```python
# apps/blog/models.py
import reversion
from django.db import models

from apps.core.models import TimeStampedModel


@reversion.register(follow=["comments"])
class Post(TimeStampedModel):
    """A blog post; each revision also stores a snapshot of its comments."""

    class Status(models.TextChoices):
        """Publication state of a post."""

        DRAFT = "draft", "Draft"
        PUBLISHED = "published", "Published"

    title = models.CharField(max_length=200)
    author = models.ForeignKey("Author", on_delete=models.CASCADE, related_name="posts")
    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.DRAFT,
    )

    def __str__(self) -> str:
        """Return the post title."""
        return self.title


@reversion.register()
class Comment(TimeStampedModel):
    """A reader comment; registered so ``follow`` can snapshot it."""

    post = models.ForeignKey(Post, on_delete=models.CASCADE, related_name="comments")
    body = models.TextField()

    def __str__(self) -> str:
        """Return the first characters of the comment."""
        return self.body[:40]
```

No admin, troque `admin.ModelAdmin` por `VersionAdmin`. Você ganha os botões
**Histórico** e **Recuperar apagados**:

```python
# apps/blog/admin.py
from django.contrib import admin
from reversion.admin import VersionAdmin

from apps.blog.models import Comment, Post


class CommentInline(admin.TabularInline):
    """Comments edited on the post page."""

    model = Comment
    extra = 0


@admin.register(Post)
class PostAdmin(VersionAdmin):
    """Post admin with history, revert and recover buttons."""

    list_display = ["title", "author", "status"]
    list_select_related = ["author"]
    search_fields = ["title"]
    inlines = [CommentInline]
```

Até aqui é o que todo tutorial mostra. O problema começa quando o post é
salvo **fora do admin**.

#### Fora do admin: `create_revision` no service

O reversion só grava uma versão quando o `save()` acontece **dentro de uma
revisão aberta**. No admin, o `VersionAdmin` abre a revisão para você. Num
service, numa task ou num comando, ninguém abre — e nada é gravado, sem erro
nenhum.

```python
# apps/blog/services.py
import reversion

from apps.accounts.models import User
from apps.blog.models import Post


def publish_post(post: Post, editor: User) -> Post:
    """Publish a post and record who did it in the revision history.

    When the caller already runs inside a revision (a view using
    ``RevisionMixin``, for instance), the save simply joins it. Opening a
    nested block there would overwrite the outer revision's user and comment.

    Args:
        post: The post to publish.
        editor: The user responsible for the change.

    Returns:
        The saved post.
    """
    post.status = Post.Status.PUBLISHED
    if reversion.is_active():
        post.save()
        return post
    with reversion.create_revision():
        post.save()
        reversion.set_user(editor)
        reversion.set_comment("Publicado pelo fluxo editorial")
    return post
```

Nas suas views (fora do admin), o `RevisionMixin` abre uma revisão por
requisição que muda dados (`POST`, `PUT`, `PATCH`, `DELETE`) e já preenche o
usuário logado:

```python
# apps/blog/views.py
from django.contrib.auth.mixins import LoginRequiredMixin
from django.views.generic import UpdateView
from reversion.views import RevisionMixin

from apps.blog.forms import PostForm
from apps.blog.models import Post


class PostUpdateView(LoginRequiredMixin, RevisionMixin, UpdateView):
    """Edit a post; each submitted form becomes one revision signed by the user."""

    model = Post
    form_class = PostForm
    template_name = "blog/post_form.html"
```

O mesmo mixin funciona num `ViewSet` do DRF: `class PostViewSet(RevisionMixin,
viewsets.ModelViewSet)`.

#### Lendo o histórico e recuperando um post apagado

```python
# apps/blog/history.py
from dataclasses import dataclass
from datetime import datetime

from reversion.models import Version

from apps.blog.models import Post


@dataclass(frozen=True)
class PostChange:
    """One entry of a post's history, ready for a template.

    Attributes:
        when: When the revision was saved.
        who: Username of the author of the change, or an empty string.
        comment: The comment attached to the revision.
        title: The post title as it was in that version.
    """

    when: datetime
    who: str
    comment: str
    title: str


def post_history(post: Post) -> list[PostChange]:
    """Return the versions of ``post``, newest first.

    Args:
        post: The post whose history is requested.

    Returns:
        One :class:`PostChange` per stored version; empty when none exist.
    """
    versions = Version.objects.get_for_object(post).select_related("revision__user")
    return [
        PostChange(
            when=version.revision.date_created,
            who=version.revision.user.get_username() if version.revision.user else "",
            comment=version.revision.comment,
            title=version.field_dict["title"],
        )
        for version in versions
    ]


def restore_deleted_post(post_id: int) -> None:
    """Bring back a deleted post from its last stored version.

    Args:
        post_id: Primary key the post had before it was deleted.

    Raises:
        Version.DoesNotExist: When no version of that post was ever stored.
    """
    version = Version.objects.get_deleted(Post).get(object_id=str(post_id))
    version.revision.revert(delete=False)
```

`revision.revert()` restaura **a revisão inteira**: o post e os comentários que
o `follow` guardou junto.

!!! danger "Save fora de `create_revision` não gera versão — e não avisa"
    Este é o furo mais comum. A tela de edição gera histórico, mas a task
    noturna que atualiza o mesmo model não, e ninguém percebe até precisar
    desfazer algo. Regra prática: **todo service que muda um model registrado
    abre `create_revision()`** (ou confia numa revisão já aberta, como no
    `publish_post` acima) e chama `set_user`/`set_comment`.

!!! danger "`update()`, `bulk_create()` e `bulk_update()` não passam pelo reversion"
    O reversion escuta o sinal `post_save`. Operações em lote não disparam
    sinais, então não viram versão. A ação "Aprovar comentários" do admin do
    blog usa `queryset.update()`: rápida, mas **invisível no histórico**. Se a
    trilha importa mais que a velocidade, salve objeto por objeto dentro de
    uma revisão.

!!! warning "Revisão aninhada sobrescreve a de fora"
    Um `create_revision()` dentro de outro não cria uma revisão separada: o
    bloco de dentro se junta ao de fora e, ao fechar, **o usuário e o
    comentário dele substituem os do bloco externo**. Se o seu service roda
    dentro de uma view com `RevisionMixin`, abrir outro bloco apaga o "quem
    fez" da requisição. Use `reversion.is_active()` para só abrir quando
    ninguém abriu antes.

!!! warning "`follow` multiplica o armazenamento"
    Com `follow=["comments"]`, **cada** save de um post grava também uma cópia
    de **todos** os comentários dele. É ótimo para restaurar o conjunto, mas
    um post com 2 000 comentários editado 50 vezes vira 100 000 linhas na
    tabela `reversion_version`. Siga só o que você precisa restaurar junto.

!!! warning "Não use `exclude` em campo obrigatório"
    É tentador fazer `exclude=["updated_at"]` (junto com
    `ignore_duplicates=True`) para não gerar versão quando só o carimbo de
    data mudou. Funciona para deduplicar, mas **quebra o "reverter"**: a versão
    guardada não tem `updated_at`, e o `INSERT` da recuperação falha com
    `NOT NULL constraint failed`. Só exclua campos que aceitam nulo ou têm
    default no banco.

!!! tip "Agende a faxina com `deleterevisions`"
    A tabela de versões só cresce. Rode a limpeza num agendador (cron, Celery
    beat) e guarde só o que alguém vai consultar:

    ```bash
    python manage.py deleterevisions blog.Post --keep=20 --days=180
    ```

    `--keep=20` preserva as 20 revisões mais recentes de cada post, e
    `--days=180` só apaga o que tiver mais de 180 dias. Lembre que a revisão é
    apagada inteira, com as versões dos comentários seguidos junto.

**Combina com:** `django-dirtyfields` (reagir a **um** campo, abaixo) e
`django-import-export` (a importação pelo admin também passa pelo `save()`).

### 2. django-dirtyfields — reagir só quando um campo muda de verdade

!!! quote "📖 Documentação oficial"
    - [django-dirtyfields](https://django-dirtyfields.readthedocs.io/en/stable/)

O reversion guarda a **foto inteira**. Muitas regras de negócio só querem
saber **se um campo específico mudou** antes de gravar: "o status virou
publicado?", "o autor foi trocado?".

```bash
uv add django-dirtyfields
```

Não precisa de `INSTALLED_APPS`: é só um mixin de model.

```python
# apps/blog/models.py
from dirtyfields import DirtyFieldsMixin
from django.db import models

from apps.core.models import TimeStampedModel


class Post(DirtyFieldsMixin, TimeStampedModel):
    """A blog post that can tell which of its tracked fields changed.

    Attributes:
        FIELDS_TO_CHECK: The only fields dirtyfields compares, which keeps
            the check cheap and its meaning explicit.
    """

    class Status(models.TextChoices):
        """Publication state of a post."""

        DRAFT = "draft", "Draft"
        PUBLISHED = "published", "Published"

    FIELDS_TO_CHECK: list[str] = ["status", "author"]

    title = models.CharField(max_length=200)
    author = models.ForeignKey("Author", on_delete=models.CASCADE, related_name="posts")
    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.DRAFT,
    )

    def __str__(self) -> str:
        """Return the post title."""
        return self.title
```

A reação fica num receiver de `pre_save`, e o efeito colateral espera o
`commit`:

```python
# apps/blog/signals.py
import logging
from typing import Any

from django.db import transaction
from django.db.models.signals import pre_save
from django.dispatch import receiver

from apps.blog.models import Post

logger = logging.getLogger(__name__)


@receiver(pre_save, sender=Post)
def announce_publication(
    sender: type[Post],
    instance: Post,
    update_fields: frozenset[str] | None = None,
    **kwargs: Any,
) -> None:
    """Log, after commit, every post that has just become published.

    The decision happens in ``pre_save``: the dirty state is still intact and
    does not depend on the order in which ``post_save`` receivers run. The side
    effect waits for ``on_commit`` so a rolled-back save announces nothing.

    Args:
        sender: The model class being saved.
        instance: The post about to be saved.
        update_fields: Fields passed to ``save(update_fields=...)``, if any.
        **kwargs: Remaining signal arguments, unused.
    """
    if update_fields is not None and "status" not in update_fields:
        return
    if "status" not in instance.get_dirty_fields():
        return
    if instance.status != Post.Status.PUBLISHED:
        return
    transaction.on_commit(lambda: logger.info("Post %s publicado", instance.pk))
```

```python
# apps/blog/apps.py
from importlib import import_module

from django.apps import AppConfig


class BlogConfig(AppConfig):
    """Blog app configuration that wires the signal receivers."""

    default_auto_field: str = "django.db.models.BigAutoField"
    name: str = "apps.blog"
    label: str = "blog"

    def ready(self) -> None:
        """Import the receivers module so ``@receiver`` connects them."""
        import_module("apps.blog.signals")
```

`get_dirty_fields()` devolve um dicionário com o **valor antigo** de cada campo
alterado, por exemplo `{"status": "draft"}`.

!!! warning "`ForeignKey` só aparece com `check_relationship=True`"
    Por padrão, `get_dirty_fields()` ignora relações. Trocar o autor de um post
    devolve `{}`. Para enxergar a FK, peça explicitamente:
    `post.get_dirty_fields(check_relationship=True)` — aí vem
    `{"author": 7}`, com o **id** antigo.

!!! warning "Decida no `pre_save`, não no `post_save`"
    O dirtyfields zera o estado "sujo" num receiver de `post_save` que ele
    mesmo conecta quando o **primeiro objeto** do model é instanciado. Os
    receivers do seu app, conectados antes no `ready()`, costumam rodar
    primeiro — então `is_dirty()` dentro de um `post_save` funciona, mas por
    **acidente de ordem**. Leia o estado no `pre_save` (ou no `save()`, antes
    do `super()`), e deixe o efeito para o `transaction.on_commit`.

!!! warning "`update_fields` só limpa os campos que você salvou"
    `post.save(update_fields=["title"])` grava só o título e marca só o título
    como limpo. Se o status também mudou em memória, ele **continua sujo**
    depois do save. E cuidado com `auto_now`: o `updated_at` só vai para o
    banco se estiver na lista — `save(update_fields=["status", "updated_at"])`.

!!! danger "Operações em lote não passam pelo `save()`"
    `Post.objects.filter(...).update(status="published")`, `bulk_update()` e
    `bulk_create()` não chamam `save()` nem disparam sinais. O dirtyfields não
    vê nada e o aviso de publicação **não sai**. Se a regra é importante, faça
    o laço com `save()` ou chame a mesma função de domínio explicitamente.

!!! tip "Prefira perguntar por nome a usar `is_dirty()` puro"
    `FIELDS_TO_CHECK` deixa a checagem barata, mas tem um efeito colateral:
    campos fora da lista ficam **invisíveis**. Se um dia outra regra precisar
    de um campo novo, ampliar a lista faz todo `is_dirty()` "genérico" do
    sistema disparar mais vezes. Por isso escreva `"status" in
    instance.get_dirty_fields()` em vez de `instance.is_dirty()`: a intenção
    fica no código e ampliar a lista não muda o comportamento dos outros.

!!! tip "Objeto novo: tudo está sujo"
    Antes do primeiro `save()`, todos os campos rastreados aparecem como
    alterados. Se a regra é "só em edição", teste `instance._state.adding`
    primeiro.

**Combina com:** `django-reversion` (o dirtyfields decide **se** reage; o
reversion guarda **o que** era) e [Celery](../libs/celery.md) (o
`on_commit` é o lugar certo para enfileirar a task).

### 3. django-import-export — planilha com ensaio antes de gravar { #django-import-export }

!!! quote "📖 Documentação oficial"
    - [django-import-export](https://django-import-export.readthedocs.io/en/stable/)

```bash
uv add django-import-export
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
    "import_export",
    "apps.core",
    "apps.accounts",
    "apps.blog",
]

IMPORT_EXPORT_ESCAPE_FORMULAE_ON_EXPORT: bool = True
```

O `Resource` é o contrato entre a planilha e o model. Três decisões fazem a
diferença em produção: **chave natural** (o `slug`, não o `id` do banco),
**relações por nome** (o autor pelo nome, não por um número) e **consultas
fixas** na exportação.

```python
# apps/blog/resources.py
from typing import Any

from django.db.models import Count, QuerySet
from import_export import fields, resources
from import_export.widgets import ForeignKeyWidget, ManyToManyWidget

from apps.blog.models import Author, Post, Tag


class PostResource(resources.ModelResource):
    """Spreadsheet mapping for posts, keyed by slug instead of id.

    Attributes:
        author: Resolved by the author's display name, not by a raw id.
        tags: Comma-separated tag names, matched against existing tags.
        comment_count: Export-only column filled by an annotation.
    """

    author = fields.Field(
        attribute="author",
        column_name="author",
        widget=ForeignKeyWidget(Author, field="display_name"),
    )
    tags = fields.Field(
        attribute="tags",
        column_name="tags",
        widget=ManyToManyWidget(Tag, separator=",", field="name"),
    )
    comment_count = fields.Field(
        attribute="comment_count",
        column_name="comments",
        readonly=True,
    )

    class Meta:
        model = Post
        fields = ("slug", "title", "body", "status", "author", "tags", "comment_count")
        import_id_fields = ("slug",)
        skip_unchanged = True
        report_skipped = True
        clean_model_instances = True

    def filter_export(self, queryset: QuerySet[Post], **kwargs: Any) -> QuerySet[Post]:
        """Load every relation the export touches in a fixed number of queries.

        Args:
            queryset: The posts chosen for export (all of them, or the admin's
                filtered changelist).
            **kwargs: Extra export options, forwarded unchanged.

        Returns:
            The same posts with author, tags and comment count preloaded.
        """
        queryset = super().filter_export(queryset, **kwargs)
        return (
            queryset.select_related("author")
            .prefetch_related("tags")
            .annotate(comment_count=Count("comments"))
        )
```

Para importar fora do admin (um arquivo grande, um job agendado), um comando
de gestão que **simula por padrão** e só grava com `--commit`:

```python
# apps/blog/management/commands/import_posts.py
from pathlib import Path
from typing import Any

import tablib
from django.core.management.base import BaseCommand, CommandError, CommandParser

from apps.blog.resources import PostResource


class Command(BaseCommand):
    """Import posts from a CSV file, as a dry run unless ``--commit`` is given."""

    help = "Import posts from a CSV file (dry run by default)."

    def add_arguments(self, parser: CommandParser) -> None:
        """Declare the CSV path and the ``--commit`` switch.

        Args:
            parser: The argument parser of the command.
        """
        parser.add_argument("path", type=Path)
        parser.add_argument("--commit", action="store_true")

    def handle(self, *args: Any, **options: Any) -> None:
        """Validate every row and only write when ``--commit`` is passed.

        Args:
            *args: Positional arguments, unused.
            **options: Parsed command-line options.

        Raises:
            CommandError: When any row fails validation or raises an error.
        """
        path: Path = options["path"]
        dataset = tablib.Dataset().load(path.read_text(encoding="utf-8"), format="csv")
        result = PostResource().import_data(
            dataset,
            dry_run=not options["commit"],
            raise_errors=False,
            rollback_on_validation_errors=True,
        )
        for invalid in result.invalid_rows:
            self.stderr.write(f"Linha {invalid.number}: {invalid.error_dict}")
        for number, errors in result.row_errors():
            for error in errors:
                self.stderr.write(f"Linha {number}: {error.error}")
        if result.has_errors() or result.has_validation_errors():
            raise CommandError("Nada foi gravado: corrija a planilha e rode de novo.")
        mode = "gravado" if options["commit"] else "simulado (use --commit)"
        self.stdout.write(f"{dict(result.totals)} — {mode}")
```

```bash
python manage.py import_posts posts.csv
python manage.py import_posts posts.csv --commit
python manage.py import_posts posts.csv --commit
```

A segunda execução com `--commit` grava; a terceira mostra `'skip': 1` para
cada linha igual — graças a `skip_unchanged` e ao `slug` como chave, reimportar
a mesma planilha **não duplica nada**.

!!! warning "Erro de validação não desfaz a importação sozinho"
    Com `raise_errors=False`, uma linha com **erro** (exceção) faz o
    import-export desfazer a transação. Mas uma linha **inválida** (falhou na
    validação do model) não: as linhas boas são gravadas e as ruins ficam de
    fora. Se a planilha é "tudo ou nada", passe
    `rollback_on_validation_errors=True`, como no comando acima.

!!! warning "`dehydrate_*` com consulta dentro é N+1 disfarçado"
    Coluna calculada com `def dehydrate_<campo>(self, post)` que faz
    `post.comments.count()` ou `post.algo_set.order_by(...).last()` roda **uma
    consulta por linha**. Exportar 50 000 linhas vira 50 000 consultas e o
    request do admin estoura o timeout. Carregue tudo de uma vez no
    `filter_export` (que roda tanto no admin quanto no código) com
    `select_related`, `prefetch_related` e `annotate`. O `PostResource` acima
    exporta qualquer quantidade de posts em 3 consultas.

!!! danger "Planilha exportada pode virar ataque"
    Uma célula que começa com `=` é executada como fórmula quando alguém abre o
    arquivo no Excel (*CSV injection*). Se o conteúdo vem de usuários (título
    de post, comentário), ligue `IMPORT_EXPORT_ESCAPE_FORMULAE_ON_EXPORT = True`.

!!! tip "`import_id_fields` com chave natural"
    O padrão é `id`. Planilha que vem de fora não conhece os seus ids, e usar
    `id` faz cada reimportação **criar** linhas novas. Escolha um campo único e
    estável (`slug`, um código, um e-mail) como chave.

!!! tip "Ensaio antes de gravar"
    No admin, a tela de importação já faz o ensaio: mostra a prévia linha a
    linha e só grava quando você confirma. No código, faça o mesmo com
    `dry_run=True`. Planilha nunca vai direto para o banco.

O botão de importar/exportar no admin está na receita
[Admin turbinado](admin.md#import-export-no-admin).

**Combina com:** `django-reversion` (cada linha importada passa pelo `save()`;
se a importação roda dentro de `create_revision()`, vira uma revisão) e
[`openpyxl`/`xlsxwriter`](../libs/production-stack.md) quando o relatório
precisa de formatação que o `tablib` não faz.

### 4. django-taggit — palavras-chave livres, com tabela própria

!!! quote "📖 Documentação oficial"
    - [django-taggit](https://django-taggit.readthedocs.io/en/stable/)

O blog já tem o model `Tag`: uma **taxonomia curada**, com página própria. O
taggit entra para outra coisa: **palavras-chave livres** que o autor digita
separadas por vírgula, sem ninguém cadastrar antes.

```bash
uv add django-taggit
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
    "taggit",
    "apps.core",
    "apps.accounts",
    "apps.blog",
]

TAGGIT_CASE_INSENSITIVE: bool = True
```

Use uma **tabela de ligação própria** (`through`) com uma `ForeignKey` de
verdade para o post, em vez da tabela genérica padrão:

```python
# apps/blog/models.py
from django.db import models
from taggit.managers import TaggableManager
from taggit.models import TaggedItemBase


class PostKeyword(TaggedItemBase):
    """Typed through table: a real FK to Post instead of a generic relation."""

    content_object = models.ForeignKey(
        "Post",
        on_delete=models.CASCADE,
        related_name="keyword_items",
    )

    class Meta:
        db_table = "blog_post_keyword"


class Post(models.Model):
    """A blog post with free-form keywords typed by its author."""

    title = models.CharField(max_length=200)
    keywords = TaggableManager(
        through=PostKeyword,
        blank=True,
        help_text="Separe por vírgulas. Ex.: django, orm, performance",
    )

    def __str__(self) -> str:
        """Return the post title."""
        return self.title
```

```python
# apps/blog/selectors.py
from django.db.models import QuerySet

from apps.blog.models import Post


def posts_with_keyword(keyword: str) -> QuerySet[Post]:
    """Return the posts carrying ``keyword``, with keywords preloaded.

    Args:
        keyword: The keyword to look for, in any letter case.

    Returns:
        Matching posts, each listed once; empty when none match.
    """
    return (
        Post.objects.filter(keywords__name__iexact=keyword)
        .prefetch_related("keywords")
        .distinct()
    )
```

```python
post.keywords.add("Django", "ORM")
post.keywords.names()
Post.keywords.most_common()[:10]
```

!!! warning "A tabela padrão é genérica — e assume `id` inteiro"
    Sem `through`, o taggit guarda tudo numa única tabela `taggit_taggeditem`
    com `content_type` + `object_id` (uma `GenericForeignKey`). Toda busca por
    tag passa por essa tabela de **todos** os models, sem FK para o banco
    garantir integridade. E o `object_id` é inteiro: model com chave `UUID`
    precisa de `GenericUUIDTaggedItemBase`. Com o `through` tipado você ganha
    FK real, índice próprio, e mover tags entre dois posts vira um
    `PostKeyword.objects.filter(...).update(content_object=...)` simples.

!!! warning "Maiúsculas viram tags duplicadas"
    Sem `TAGGIT_CASE_INSENSITIVE = True`, "Django" e "django" são duas tags
    diferentes, e a nuvem de tags fica com as duas. Ligue antes de ter dados;
    depois, é migração de limpeza.

!!! tip "Prefetch na listagem, `distinct()` no filtro"
    `post.keywords.all()` numa lista de posts é uma consulta por post. Use
    `prefetch_related("keywords")`. E filtrar por várias tags
    (`keywords__name__in=[...]`) repete o post uma vez por tag que casou —
    feche com `.distinct()`.

!!! tip "Tag não é lista de strings"
    O taggit é para rótulos que **pessoas** escolhem e reaproveitam. Já vimos
    `TaggableManager` usado para guardar "quais campos foram editados à mão" —
    dado interno, sem reaproveitamento, que acaba misturado na mesma tabela de
    tags do sistema. Para isso, um `JSONField(default=list)` (ou `ArrayField` no
    PostgreSQL) é mais simples e não polui a nuvem de tags.

**Combina com:** `django-autocomplete-light` (o extra `[tags]` dá um widget de
tags com busca) e `django-import-export` (`ManyToManyWidget` lê "a, b, c" de
uma célula).

### 5. django-extensions — mixins de model (opcional)

!!! quote "📖 Documentação oficial"
    - [django-extensions: Model Extensions](https://django-extensions.readthedocs.io/en/stable/model_extensions.html)

O `django-extensions` é famoso pelos comandos de desenvolvimento
(`shell_plus`, `graph_models`, `runserver_plus`). Ele também traz classes
abstratas de model: `TimeStampedModel` (campos `created`/`modified`),
`ActivatorModel` (status ativo/inativo com datas) e
`TitleSlugDescriptionModel`.

```bash
uv add django-extensions
```

```python
# apps/blog/models.py
from django.conf import settings
from django.db import models
from django_extensions.db.models import ActivatorModel, TimeStampedModel


class Author(ActivatorModel, TimeStampedModel):
    """An author profile that can be deactivated instead of deleted."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    display_name = models.CharField(max_length=80)

    def __str__(self) -> str:
        """Return the author's public name."""
        return self.display_name
```

```python
Author.objects.active()
Author.objects.inactive()
```

!!! warning "`ActivatorModel` não carimba a desativação"
    O mixin preenche `activate_date` no primeiro save, mas **não** preenche
    `deactivate_date` quando o `status` vira inativo: esse campo é uma data
    *agendada* que você mesmo define. E `.active()` olha **só o `status`**,
    ignorando as duas datas. Se você precisa de "inativo desde", carimbe num
    `pre_save` (ou num service) quando o status mudar — o dirtyfields ajuda.

!!! warning "Manager próprio esconde o `.active()`"
    `ActivatorModel` define `objects = ActivatorModelManager()`. Se o seu model
    declara outro `objects` (como o `PostQuerySet.as_manager()` do blog), o
    `.active()` some. Herde a sua queryset de `ActivatorQuerySet` para ter os
    dois.

!!! warning "`modified` e `update_fields`"
    O `modified` é atualizado em memória a cada `save()`, mas com
    `save(update_fields=["status"])` ele **não vai para o banco**. Inclua na
    lista: `save(update_fields=["status", "modified"])`. Para um ajuste em massa
    que não deve mexer na data, `save(update_modified=False)`.

!!! tip "Precisa mesmo da dependência?"
    O projeto `example/` já tem `TimeStampedModel` e `SluggedModel` em
    `apps.core.models`, com dez linhas cada e nomes do próprio projeto
    (`created_at`/`updated_at`). Trazer o `django-extensions` para o runtime
    **só por dois mixins** é pagar uma dependência inteira por pouco. Ele vale
    quando você já usa os comandos de desenvolvimento — e nesse caso, ainda
    assim, não misture os dois `TimeStampedModel`: escolha **um** padrão de
    nome de campo para o projeto todo.

**Combina com:** `django-dirtyfields` (carimbar a desativação quando o
`status` muda) e [django-model-utils](../libs/data-libs.md) como alternativa
mais focada em models.

### 6. django-tenants — um banco, vários clientes

Quando o mesmo sistema atende vários clientes com dados isolados (um schema do
PostgreSQL por cliente), a auditoria e as importações acima continuam valendo,
mas **cada uma roda dentro do schema do cliente**. A receita completa, com as
pegadinhas de migração e de tarefas em background, está em
[django-tenants](../libs/django-tenants.md).

## Recap

- **reversion**: registre no `models.py`; todo service que salva abre
  `create_revision()` (ou entra numa já aberta com `is_active()`); `update()`
  e operações em lote não geram versão; `follow` custa armazenamento e
  `deleterevisions` precisa de agenda; não exclua campo obrigatório.
- **dirtyfields**: `FIELDS_TO_CHECK` explícito, FK só com
  `check_relationship=True`, decida no `pre_save` e aja no `on_commit`;
  `update_fields` limpa só o que foi salvo.
- **import-export**: chave natural em `import_id_fields`, `skip_unchanged`,
  ensaio com `dry_run`, `rollback_on_validation_errors` para "tudo ou nada",
  `filter_export` contra N+1 e escape de fórmulas.
- **taggit**: `through` tipado, `TAGGIT_CASE_INSENSITIVE`, prefetch +
  `distinct()`; não use tag como lista interna.
- **django-extensions**: opcional; conheça o que o `ActivatorModel` não faz e
  não misture com os seus próprios mixins.

Voltar para [Receitas](index.md).
