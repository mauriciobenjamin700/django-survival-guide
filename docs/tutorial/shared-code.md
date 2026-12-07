# Código compartilhado entre apps

!!! info "Ponto de partida"
    Esta página fecha o tutorial. Você tem o blog inteiro funcionando: modelos,
    admin, views de classe, templates, formulários e login. Agora vamos olhar
    para trás e reparar em uma coisa que passou batido enquanto você construía.

Você escreveu o mesmo código mais de uma vez. Não por descuido — foi assim que a
coisa cresceu. Este é o momento de recolher o que **não pertence ao blog** e pôr
num lugar onde qualquer app do projeto alcance.

!!! quote "Pensa como criança 🧒"
    Cada quarto da casa tem as suas coisas: o quarto da criança tem os
    brinquedos, a cozinha tem as panelas. Mas o **martelo** fica numa caixa de
    ferramentas no corredor, porque todo mundo precisa dele de vez em quando.
    Ninguém compra um martelo por quarto.

    E repare no outro lado da regra: o brinquedo **não** vai para a caixa de
    ferramentas. A caixa guarda o que serve para qualquer quarto — não o que é
    de um quarto só.

## O que foi repetido

Abra `apps/blog/models.py` e procure. Está tudo lá:

| Repetição | Onde | É código de blog? |
| --- | --- | --- |
| `created_at` + `updated_at` | `Post` e `Comment` | Não — qualquer tabela quer isso |
| `if not self.slug: self.slug = slugify(...)` | `Tag.save` e `Post.save` | Não — qualquer coisa com URL quer isso |
| `{% block title %}... — Blog{% endblock %}` | 4 templates | Não — é o `<title>` do site |

Nenhuma dessas linhas fala de *blog*. Elas falam de "linha de tabela", "URL
legível" e "título de página" — assuntos de qualquer app que você venha a
escrever depois: uma loja, um fórum, um painel.

!!! tip "A regra dos três"
    Escrever duas vezes é barato. Quando a **terceira** cópia aparece, ela já
    não vai voltar sozinha: extrair vira o caminho mais curto. É o momento em
    que estamos.

## Passo 1 — o app `core`

Mesmo procedimento dos outros apps, na raiz do projeto:

```bash
mkdir -p apps/core
uv run python manage.py startapp core apps/core
```

!!! warning "Windows"
    ```powershell
    mkdir apps\core
    uv run python manage.py startapp core apps\core
    ```

O `startapp` gera `views.py`, `admin.py` e `tests.py`. **Apague os três**: este
app não tem página nem tabela para registrar no admin. Depois ajuste o
`apps.py`, como você fez nos outros:

```python
# apps/core/apps.py
from django.apps import AppConfig


class CoreConfig(AppConfig):
    default_auto_field: str = "django.db.models.BigAutoField"
    name: str = "apps.core"
    label: str = "core"
```

E registre em `config/settings.py`:

```python
INSTALLED_APPS: list[str] = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "apps.core",  # (1)!
    "apps.accounts",
    "apps.blog",
]
```

1. Primeiro na lista por leitura: é o app do qual os outros dependem. Para o
   Django a ordem aqui só decide quem ganha na busca de templates e de
   comandos — nada disso muda no nosso caso.

??? info "Um app sem nenhuma tabela?"
    Sim. O `core` não vai ter modelo concreto nenhum, então nunca vai existir
    uma pasta `migrations/` nem uma tabela `core_*`.

    Então por que declarar em `INSTALLED_APPS`? Por causa do **passo 5**: o
    Django só procura bibliotecas de tags de template dentro de apps
    instalados. Sem essa linha, `{% load core_extras %}` não encontra nada.

## Passo 2 — bases abstratas de modelo

Escreva `apps/core/models.py`:

```python
# apps/core/models.py
from typing import Any

from django.db import models
from django.utils.text import slugify


class TimeStampedModel(models.Model):
    """Abstract base stamping when a row was created and last changed."""

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True  # (1)!


class SluggedModel(models.Model):
    """Abstract base deriving ``slug`` from another field on the first save."""

    slug_source: str = "name"  # (2)!

    slug = models.SlugField(max_length=220, unique=True, blank=True)

    class Meta:
        abstract = True

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Fill ``slug`` from ``slug_source`` when it is still empty."""
        if not self.slug:
            self.slug = slugify(getattr(self, self.slug_source))  # (3)!
        super().save(*args, **kwargs)
```

1. `abstract = True` é o que diz "isto não é tabela". Sem essa linha o Django
   criaria `core_timestampedmodel` no banco.
2. Um atributo de classe comum, não um field. Cada modelo filho aponta para o
   campo de onde o slug sai.
3. `getattr(self, self.slug_source)` lê o campo que o filho escolheu —
   `name` na tag, `title` no post.

Agora o blog **herda** em vez de repetir. Em `apps/blog/models.py`:

=== "Depois"

    ```python
    from apps.core.models import SluggedModel, TimeStampedModel


    class Tag(SluggedModel):
        """A free-form label used to group related posts."""

        name = models.CharField(max_length=40, unique=True)


    class Post(TimeStampedModel, SluggedModel):
        """A blog post authored by an Author and labelled with tags."""

        slug_source: str = "title"

        title = models.CharField(max_length=200)
    ```

=== "Antes"

    ```python
    class Tag(models.Model):
        """A free-form label used to group related posts."""

        name = models.CharField(max_length=40, unique=True)
        slug = models.SlugField(max_length=50, unique=True, blank=True)

        def save(self, *args: Any, **kwargs: Any) -> None:
            """Populate the slug from the name on first save when left blank."""
            if not self.slug:
                self.slug = slugify(self.name)
            super().save(*args, **kwargs)


    class Post(models.Model):
        """A blog post authored by an Author and labelled with tags."""

        title = models.CharField(max_length=200)
        slug = models.SlugField(max_length=220, unique=True, blank=True)
        created_at = models.DateTimeField(auto_now_add=True)
        updated_at = models.DateTimeField(auto_now=True)
    ```

`Comment` também passa a herdar `TimeStampedModel`, e o `Post.save` fica só com
o que é de blog:

```python
def save(self, *args: Any, **kwargs: Any) -> None:
    """Stamp ``published_at`` the first time the post is published."""
    if self.status == self.Status.PUBLISHED and self.published_at is None:
        self.published_at = timezone.now()
    super().save(*args, **kwargs)  # (1)!
```

1. Este `super()` continua para `SluggedModel.save`, que gera o slug, e de lá
   para `Model.save`, que grava. Cada classe da corrente cuida de um assunto.

!!! warning "O `Meta` do filho não herda o da base sozinho"
    Se o modelo filho declara o seu próprio `class Meta:` — e os nossos
    declaram, por causa do `db_table` — ele **não** puxa nada do `Meta` da base
    abstrata. Para herdar, é preciso dizer:

    ```python
    class Meta(TimeStampedModel.Meta):
        db_table = "blog_post"
    ```

    Uma coisa o Django faz sozinho: `abstract = True` **nunca** é herdado. O
    filho é concreto por padrão, sem você precisar escrever `abstract = False`.

### Herdar mexe no schema

Herdar base abstrata é o mesmo que ter digitado os campos: as colunas passam a
existir de verdade.

```bash
uv run python manage.py makemigrations blog
```

```console
Migrations for 'blog':
  apps/blog/migrations/0004_comment_updated_at_alter_tag_slug.py
    + Add field updated_at to comment
    ~ Alter field slug on tag
```

`Comment` ganhou o `updated_at` que só o `Post` tinha, e o `slug` da `Tag`
cresceu de 50 para os 220 da base. Rode `migrate` e siga.

!!! danger "Em produção, isso é uma migração normal — com todos os cuidados de uma"
    Numa tabela grande, `AddField` e `AlterField` travam escrita enquanto rodam.
    Extrair para bases abstratas é refatoração de código, mas o efeito chega ao
    banco. Planeje a janela como faria com qualquer outra migração.

## Passo 3 — um QuerySet base

Filtro compartilhado tem uma vantagem: ele **continua encadeável**. Escreva
`apps/core/querysets.py`:

```python
# apps/core/querysets.py
from datetime import datetime
from typing import TypeVar

from django.db import models

from apps.core.models import TimeStampedModel

ModelT = TypeVar("ModelT", bound=TimeStampedModel)  # (1)!


class TimeStampedQuerySet(models.QuerySet[ModelT]):
    """Chainable filters available to any :class:`TimeStampedModel`."""

    def created_since(self, moment: datetime) -> "TimeStampedQuerySet[ModelT]":
        """Return the rows created at or after ``moment``."""
        return self.filter(created_at__gte=moment)

    def newest_first(self) -> "TimeStampedQuerySet[ModelT]":
        """Return the rows ordered from newest to oldest."""
        return self.order_by("-created_at")
```

1. O `TypeVar` limitado a `TimeStampedModel` é o que garante, na hora da
   checagem de tipos, que só um modelo com `created_at` use estes filtros.

No blog, o queryset do post passa a herdar:

```python
from apps.core.querysets import TimeStampedQuerySet


class PostQuerySet(TimeStampedQuerySet["Post"]):
    """Custom queryset exposing reusable, chainable filters."""

    def published(self) -> "PostQuerySet":
        """Return only posts whose status is published."""
        return self.filter(status=Post.Status.PUBLISHED)
```

E os dois níveis se combinam sem saber um do outro:

```pycon
>>> Post.objects.published().newest_first()
<PostQuerySet [<Post: QuerySets are lazy — use it>, <Post: From templates to DRF>]>
```

`published()` é do blog, `newest_first()` é do core, e a consulta que sai é uma
só — o encadeamento monta o SQL, não faz duas idas ao banco.

## Passo 4 — um mixin de view

Os quatro templates repetiam o sufixo do `<title>`. A informação que falta em
`base.html` é só *o título desta página* — e quem sabe isso é a view.

```python
# apps/core/mixins.py
from typing import Any

from django.views.generic.base import ContextMixin


class PageTitleMixin(ContextMixin):
    """Publish a ``page_title`` variable to the template context."""

    page_title: str = ""

    def get_page_title(self) -> str:
        """Return the title of the current page."""
        return self.page_title

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        """Add ``page_title`` to the context built by the view."""
        context = super().get_context_data(**kwargs)
        context.setdefault("page_title", self.get_page_title())  # (1)!
        return context
```

1. `setdefault` e não `[...] =`: se a view (ou outro mixin) já pôs um
   `page_title` no contexto, ele ganha.

Nas views, título estático é atributo; título que depende do objeto é método:

```python
from apps.core.mixins import PageTitleMixin


class PostListView(PageTitleMixin, ListView):  # (1)!
    """Paginated list of published posts, optionally filtered by tag."""

    page_title = "Posts"


class PostDetailView(PageTitleMixin, DetailView):
    """Detail page for a single published post, plus its comment form."""

    def get_page_title(self) -> str:
        """Return the post title, so the tab shows which post is open."""
        return str(self.object)
```

1. O mixin vem **antes** da generic view. É essa ordem que faz o `super()` do
   mixin cair no `get_context_data` do `ListView` — invertida, o mixin nunca
   roda.

E `base.html` monta o título uma vez só:

```html
<title>{% block title %}{% if page_title %}{{ page_title }} — {% endif %}Django Survival Guide{% endblock %}</title>
```

Os `{% block title %}` dos templates de post podem ser apagados. O bloco
continua lá para quem precisar de um caso especial — a página de login, por
exemplo, que é servida por uma view do próprio Django.

## Passo 5 — um filtro de template

Template também compartilha código, através de um pacote `templatetags`:

```bash
mkdir -p apps/core/templatetags
touch apps/core/templatetags/__init__.py
```

```python
# apps/core/templatetags/core_extras.py
from django import template

register = template.Library()  # (1)!

WORDS_PER_MINUTE: int = 200


@register.filter
def reading_time(text: str) -> int:
    """Return how many minutes ``text`` takes to read."""
    words = len(text.split())
    return max(1, round(words / WORDS_PER_MINUTE))
```

1. A variável **precisa** se chamar `register`: é esse nome que o Django
   procura no módulo.

Qualquer template do projeto — de qualquer app — agora carrega o filtro pelo
**nome do arquivo**:

```html
{% extends "base.html" %}
{% load core_extras %}

{% block content %}
  <p class="muted">{{ post.body|reading_time }} min read</p>
{% endblock %}
```

!!! tip "O `__init__.py` não é decoração"
    Sem ele, `templatetags` não é um pacote Python e o Django não enxerga o
    módulo. É o esquecimento mais comum desse passo.

## O que **não** vai para o `core`

Esta é a metade da regra que decide se o app vai envelhecer bem:

| Não vai | Por quê |
| --- | --- |
| Regra de negócio ("post publicado é...") | É do blog. Amanhã a loja herda uma regra que não é dela |
| Qualquer `import` de `apps.blog` / `apps.accounts` | Fecha um ciclo: todo app importa o core |
| Código usado por **um** app só | Ainda não é compartilhado; deixe onde está até a segunda cópia aparecer |
| "Só um `utils.py` para o que sobrou" | Vira depósito. Cada tipo de coisa tem o seu módulo: `models`, `querysets`, `mixins`, `validators` |

!!! danger "O `core` nunca importa um app de domínio"
    A seta aponta para um lado só. Se o `core` importar `apps.blog`, e o
    `apps.blog` importa o `core` (importa), o Python entra em importação
    circular e o projeto quebra no start com um `ImportError` difícil de ler.

    ```mermaid
    flowchart LR
        BLOG["apps.blog"] --> CORE["apps.core"]
        ACCOUNTS["apps.accounts"] --> CORE
        SHOP["apps.shop (amanhã)"] --> CORE
        CORE -.->|nunca| BLOG
    ```

    Se você **precisa** que o core conheça um modelo de app, o que faltava não
    era um import: era o modelo receber um parâmetro, ou o código morar no app
    mesmo.

## Passo 6 — trave a fronteira com `import-linter`

A regra "o `core` não importa ninguém" está escrita aqui, mas nada impede um
colega de quebrá-la daqui a seis meses. O erro só aparece quando fecha um ciclo,
e às vezes nem isso: o import funciona, e a dependência errada fica lá,
crescendo. O **`import-linter`** transforma a regra em um teste que falha.

```bash
uv add --group dev import-linter
```

Os contratos ficam no `pyproject.toml`:

```toml
[tool.importlinter]
root_packages = ["apps"]

[[tool.importlinter.contracts]]
name = "core does not know the domain apps"
type = "forbidden"
source_modules = ["apps.core"]
forbidden_modules = ["apps.blog", "apps.accounts"]
ignore_imports = ["apps.core.tests.** -> apps.blog.**"]

[[tool.importlinter.contracts]]
name = "domain apps are independent"
type = "independence"
modules = ["apps.blog", "apps.accounts"]

[[tool.importlinter.contracts]]
name = "blog layers"
type = "layers"
containers = ["apps.blog"]
layers = ["api | views", "forms", "models"]
```

São três tipos de contrato, cada um para uma regra:

- **`forbidden`**: o `core` não pode importar os apps de domínio. O
  `ignore_imports` abre uma exceção só para os testes do `core`, que usam o
  `Post` como exemplo concreto de um model que herda as bases.
- **`independence`**: `blog` e `accounts` não se importam entre si. O que os dois
  precisam vai para o `core`.
- **`layers`**: dentro do `blog`, a camada de cima pode importar a de baixo,
  nunca o contrário. `models` não conhece `forms`; `forms` não conhece `views`.
  O `|` diz que `api` e `views` estão no mesmo nível e não se importam.

Rode da pasta onde o pacote `apps` é importável:

```bash
cd example
uv run lint-imports --config ../pyproject.toml
```

```text
core does not know the domain apps KEPT (2 ignored imports)
domain apps are independent KEPT
blog layers KEPT

Contracts: 3 kept, 0 broken.
```

Agora quebre a regra de propósito, com um `from apps.blog.models import Post`
no fim de `apps/core/mixins.py`, e rode de novo:

```text
core does not know the domain apps
----------------------------------

apps.core is not allowed to import apps.blog:

-   apps.core.mixins -> apps.blog.models (l.57)
```

O comando sai com código 1, então o CI e o `pre-commit` barram o merge. Apague a
linha antes de seguir.

!!! tip "A fachada `api.py`: quando um app precisa do outro"
    Em projetos maiores, um app às vezes **precisa** chamar outro (o pedido
    debita a carteira). Em vez de deixar qualquer módulo importar qualquer
    `services.py`, cada app expõe um `api.py` pequeno com as funções que os
    outros podem chamar, e um contrato `forbidden` proíbe importar o
    `services` ou o `selectors` de outro app diretamente. O app pode reorganizar
    o que está por dentro à vontade, contanto que o `api.py` continue igual.

!!! note "Por que não um teste com `ast`?"
    Dá para escrever um teste que lê os imports à mão, mas ele não vê import
    indireto (`a` importa `b`, que importa `c`). O `import-linter` monta o grafo
    completo do projeto e mostra a **cadeia** que quebrou a regra.

## Conferindo

```bash
uv run python manage.py makemigrations
uv run python manage.py migrate
uv run python manage.py check
uv run pytest
uv run lint-imports --config ../pyproject.toml
```

!!! failure "`'core_extras' is not a registered tag library`"
    Três suspeitos, nessa ordem: `"apps.core"` não está em `INSTALLED_APPS`,
    falta o `apps/core/templatetags/__init__.py`, ou o servidor não reiniciou
    depois de o pacote nascer.

!!! failure "`ImportError: cannot import name ... (most likely due to a circular import)`"
    O `core` importou um app de domínio. Vá pelo rastro do erro até o `import`
    que fecha o ciclo e mova o código: ou o trecho é do app, ou o core precisa
    receber o dado por parâmetro em vez de importar.

!!! failure "`Model class apps.core.models.TimeStampedModel doesn't declare an explicit app_label`"
    Alguém importou `apps.core.models` antes de o Django carregar os apps —
    quase sempre um import no topo do `settings.py` ou de um `manage.py`
    customizado. Modelos só podem ser importados depois de `django.setup()`.

## Recapitulando

- Código que **não fala do domínio** — carimbo de tempo, slug, título de
  página, contagem de palavras — não pertence ao app onde nasceu.
- Um app `core` guarda essas peças. Ele pode não ter tabela nenhuma, e ainda
  assim precisa estar em `INSTALLED_APPS` para as tags de template aparecerem.
- **Base abstrata** (`abstract = True`) compartilha campos e `save()`; herdar
  gera migração, porque as colunas passam a existir de verdade.
- **QuerySet base** compartilha filtros que continuam encadeáveis:
  `Post.objects.published().newest_first()`.
- **Mixin de view** compartilha um pedaço de contexto — sempre declarado
  **antes** da generic view.
- **`templatetags/`** compartilha filtros e tags com qualquer template, de
  qualquer app.
- A seta aponta para um lado só: os apps importam o `core`; o `core` não
  importa ninguém.
- O **`import-linter`** transforma essa seta em contrato: `forbidden`,
  `independence` e `layers` falham no CI quando alguém quebra a regra.

Você concluiu o **Tutorial**! O blog está completo, tipado, orientado a objetos
— e agora também sem repetição. O catálogo inteiro do que pode morar num app
compartilhado está em
**[Código compartilhado entre apps](../referencia/shared-code.md)**, na
referência. E o próximo passo é expor esses mesmos dados como uma
**[API REST com DRF](../advanced/drf.md)**.
