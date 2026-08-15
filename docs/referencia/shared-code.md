# Código compartilhado entre apps

!!! quote "Pensa como criança 🧒"
    Numa oficina, cada bancada tem as ferramentas do seu serviço. Mas existe uma
    prateleira no meio da sala com o que todo mundo pega: fita métrica, parafuso,
    cola. Ninguém compra uma fita métrica por bancada — e ninguém guarda o motor
    meio montado na prateleira comum, porque aquilo é o serviço de **uma**
    bancada.

    O app `core` é essa prateleira: o que serve para qualquer app fica lá; o que
    é de um app só fica no app.

!!! tip "Quer o passo a passo?"
    Esta página é o catálogo — todo tipo de coisa que pode ser compartilhada e as
    regras que mantêm isso saudável. O **passo a passo**, criando o app `core` e
    refatorando o blog, está no tutorial:
    **[Código compartilhado entre apps](../tutorial/shared-code.md)**.

## Caso de uso

Segundo app do projeto, e você percebe que vai copiar `created_at`/`updated_at`,
o mesmo mixin de view e o mesmo filtro de template. Em vez de copiar, nasce um
app sem tabela nenhuma:

```text
apps/
├── core/                      # ← a prateleira do meio
│   ├── __init__.py
│   ├── apps.py
│   ├── models.py              # bases abstratas
│   ├── querysets.py           # querysets/managers base
│   ├── mixins.py              # mixins de view
│   ├── forms.py               # mixins de formulário
│   ├── validators.py
│   ├── exceptions.py
│   ├── utils.py               # funções puras
│   └── templatetags/
│       ├── __init__.py
│       └── core_extras.py
├── accounts/
└── blog/
```

```python
INSTALLED_APPS: list[str] = [
    # ...
    "apps.core",
    "apps.accounts",
    "apps.blog",
]
```

O app não cria nenhuma tabela `core_*` — todo modelo dele é abstrato. Ele está
em `INSTALLED_APPS` porque o Django só descobre `templatetags` dentro de app
instalado.

!!! info "`core`, `common` ou `shared`?"
    Os três nomes são usados na comunidade e nenhum é oficial. `core` é o mais
    comum em projetos Django; `common` aparece bastante em projetos grandes que
    já têm um `core` com regra de negócio. Escolha um e não misture os dois no
    mesmo projeto — dois depósitos é pior que um.

## Possibilidades

O que cabe numa prateleira compartilhada, e por onde o app consome:

| Tipo | Mora em | O app consome com |
| --- | --- | --- |
| Campos + `save()` comuns | `core/models.py` | `class Post(TimeStampedModel)` |
| Filtros de consulta | `core/querysets.py` | `class PostQuerySet(TimeStampedQuerySet["Post"])` |
| Pedaço de view | `core/mixins.py` | `class PostListView(PageTitleMixin, ListView)` |
| Pedaço de formulário | `core/forms.py` | `class PostForm(StyledFormMixin, ModelForm)` |
| Filtro/tag de template | `core/templatetags/core_extras.py` | `{% load core_extras %}` |
| Regra de validação de campo | `core/validators.py` | `validators=[validate_no_links]` |
| Tipo de campo novo | `core/fields.py` | `price = MoneyField()` |
| Constantes e `choices` | `core/constants.py` | `status = models.CharField(choices=Status.choices)` |
| Exceções do projeto | `core/exceptions.py` | `raise DomainError(...)` |
| Funções puras | `core/utils.py` | `from apps.core.utils import mask_document` |
| Camada em volta da requisição | `core/middleware.py` | `MIDDLEWARE = [...]` |
| Fixtures de teste | `conftest.py` na raiz | qualquer teste do projeto |

### 1. Bases abstratas de modelo

O compartilhamento mais barato do Django: os campos são **copiados** para cada
filho na hora da migração, então não existe join, nem tabela extra, nem consulta
a mais.

```python
from django.db import models
from django.utils import timezone


class TimeStampedModel(models.Model):
    """Abstract base stamping when a row was created and last changed."""

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class SoftDeleteModel(models.Model):
    """Abstract base marking rows as deleted instead of removing them."""

    deleted_at = models.DateTimeField(null=True, blank=True, db_index=True)

    class Meta:
        abstract = True

    def soft_delete(self) -> None:
        """Mark the row as deleted without touching the database row count."""
        self.deleted_at = timezone.now()
        self.save(update_fields=["deleted_at"])
```

| Detalhe | Comportamento |
| --- | --- |
| `abstract = True` | Não vira tabela; some do `makemigrations` |
| Herança do `Meta` | Não é automática: `class Meta(TimeStampedModel.Meta)` para herdar |
| `abstract` no filho | **Nunca** é herdado — o filho é concreto por padrão |
| Múltiplas bases | Permitido: `class Post(TimeStampedModel, SluggedModel)` |
| Campo repetido nas bases | `FieldError` — duas bases não podem trazer o mesmo nome |
| Sobrescrever campo da base | Permitido (só em base **abstrata**): redeclare o field no filho |

!!! warning "Herdar base abstrata gera migração"
    Os campos passam a existir de verdade nas tabelas dos filhos. Num modelo já
    em produção, isso é `AddField` numa tabela grande — trate como qualquer
    migração de schema.

Aprofundamento: **[Herança de modelos e managers](model-inheritance.md)** compara
abstrata × multi-tabela × proxy.

### 2. QuerySets e managers base

Filtro compartilhado que continua encadeável, e tipado no modelo certo:

```python
from datetime import datetime
from typing import TypeVar

from django.db import models

from apps.core.models import TimeStampedModel

ModelT = TypeVar("ModelT", bound=TimeStampedModel)


class TimeStampedQuerySet(models.QuerySet[ModelT]):
    """Chainable filters available to any :class:`TimeStampedModel`."""

    def created_since(self, moment: datetime) -> "TimeStampedQuerySet[ModelT]":
        """Return the rows created at or after ``moment``."""
        return self.filter(created_at__gte=moment)
```

```python
class PostQuerySet(TimeStampedQuerySet["Post"]):
    """Custom queryset exposing reusable, chainable filters."""

    def published(self) -> "PostQuerySet":
        """Return only posts whose status is published."""
        return self.filter(status=Post.Status.PUBLISHED)
```

!!! tip "QuerySet, não Manager"
    Escreva os métodos no **QuerySet** e crie o manager com
    `objects = PostQuerySet.as_manager()`. Método de manager não encadeia:
    `Post.objects.published().newest_first()` só funciona porque os dois vivem
    no queryset.

    Quando você precisa mesmo de um manager próprio (por exemplo para
    `get_queryset()` já filtrado), use `PostQuerySet.as_manager()` como base e
    sobrescreva só o método necessário.

### 3. Mixins de view

Um mixin entrega **um assunto** e devolve o controle para a view por `super()`:

```python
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
        context.setdefault("page_title", self.get_page_title())
        return context
```

| Regra | Motivo |
| --- | --- |
| Mixin **antes** da generic view na herança | O `super()` do mixin precisa alcançar a implementação da view |
| Herde de `ContextMixin` (ou do mixin certo do Django) | Garante que `get_context_data` existe na cadeia mesmo isolado |
| Um assunto por mixin | Dois assuntos juntos não são reaproveitáveis separados |
| Sem estado em atributo mutável | A classe da view é compartilhada entre requisições |

Catálogo dos mixins que já vêm prontos: **[Generic views e mixins](generic-views.md)**.

### 4. Mixins de formulário

Mesma ideia na camada de formulário — o caso clássico é aplicar classe CSS em
todo widget sem repetir `attrs` campo a campo:

```python
from typing import Any

from django import forms


class StyledFormMixin:
    """Apply the project's CSS class to every widget of the form."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """Initialise the form and decorate its widgets.

        Args:
            *args: Positional arguments forwarded to the form.
            **kwargs: Keyword arguments forwarded to the form.
        """
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs.setdefault("class", "form-control")
```

```python
class PostForm(StyledFormMixin, forms.ModelForm):
    """Form used to create and edit posts."""
```

### 5. Template tags e filtros

O único jeito de compartilhar código **dentro** do template:

```python
from django import template

register = template.Library()


@register.filter
def reading_time(text: str) -> int:
    """Return how many minutes ``text`` takes to read."""
    return max(1, round(len(text.split()) / 200))


@register.simple_tag(takes_context=True)
def active_class(context: dict[str, object], url_name: str) -> str:
    """Return ``active`` when the current route matches ``url_name``."""
    match = context["request"].resolver_match
    return "active" if match and match.url_name == url_name else ""
```

| Requisito | Detalhe |
| --- | --- |
| Pacote `templatetags/` com `__init__.py` | Sem o arquivo, o módulo não é encontrado |
| App em `INSTALLED_APPS` | A descoberta só varre apps instalados |
| Nome no `{% load %}` | É o nome do **arquivo** (`core_extras.py` → `{% load core_extras %}`) |
| Reiniciar o servidor | Biblioteca nova só é registrada no start |

!!! tip "Carregue em todo template sem repetir o `{% load %}`"
    Em `settings.py`, `TEMPLATES[0]["OPTIONS"]["builtins"] = ["apps.core.templatetags.core_extras"]`
    deixa as tags disponíveis em qualquer template, sem `{% load %}`. Use com
    parcimônia: quem lê o template perde a pista de onde a tag vem.

Detalhes de sintaxe (`simple_tag`, `inclusion_tag`, filtros com argumento):
**[Templates](templates.md)**.

### 6. Validators

Validação de campo é código compartilhado por natureza — o mesmo CPF, o mesmo
"sem links", em qualquer app:

```python
from django.core.exceptions import ValidationError


def validate_no_links(value: str) -> None:
    """Reject text containing a URL, the usual shape of comment spam.

    Args:
        value: The submitted text.

    Raises:
        ValidationError: If the text contains ``http://`` or ``https://``.
    """
    if "http://" in value or "https://" in value:
        raise ValidationError("Links are not allowed here.")
```

!!! danger "Validator em field entra na migração"
    O Django serializa a **referência** ao validator dentro do arquivo de
    migração. Se você mover ou renomear a função depois, migrações antigas param
    de importar. Escolha o lugar definitivo antes de usar em `models.py` — e, se
    precisar mover, edite as migrações antigas junto.

Mais formas de validar: **[Validators e validação](validators.md)**.

### 7. Campos customizados

Quando o mesmo tipo de dado aparece em vários apps (dinheiro, documento,
telefone), o field vira uma classe do `core`. É o compartilhamento mais forte —
e o mais caro de mudar depois, porque ele também entra nas migrações. Guia
completo em **[Campos customizados](custom-fields.md)**.

### 8. Constantes e `choices`

`TextChoices` compartilhado evita a string mágica repetida em três apps:

```python
from django.db import models


class PublishStatus(models.TextChoices):
    """Publication state shared by every publishable model."""

    DRAFT = "draft", "Draft"
    PUBLISHED = "published", "Published"
    ARCHIVED = "archived", "Archived"
```

### 9. Exceções do projeto

Uma hierarquia pequena dá ao projeto um jeito único de falhar — e um ponto único
de tradução para HTTP:

```python
class DomainError(Exception):
    """Base class for every business-rule failure in the project."""


class NotAllowed(DomainError):
    """Raised when the actor may not perform the operation."""
```

Assim o middleware (ou o handler do DRF) mapeia `NotAllowed` → 403 uma vez, em
vez de cada view repetir o `try/except`.

### 10. Funções puras

O `utils.py` só é saudável enquanto guarda **função pura**: entra dado, sai dado,
sem tocar em `settings`, banco ou request. É o código mais fácil de testar do
projeto.

```python
def mask_document(document: str) -> str:
    """Return a CPF with only the last two digits visible.

    Args:
        document: The 11-digit document, with or without punctuation.

    Returns:
        The masked document, e.g. ``***.***.**9-10``.
    """
    digits = "".join(c for c in document if c.isdigit())
    return f"***.***.**{digits[-4:-2]}-{digits[-2:]}"
```

!!! danger "`utils.py` é o depósito favorito de todo projeto"
    No dia em que ele tiver função de data, de string, de e-mail e de PDF, ele
    virou um módulo que todo mundo importa e ninguém entende. Quebre por assunto
    (`utils/dates.py`, `utils/text.py`) assim que passar de umas poucas funções —
    e desconfie de qualquer função ali que importe `models`: ela provavelmente é
    do app.

### 11. Middleware

Camada que vale para o projeto inteiro (request id, log estruturado, tenant
atual) mora no `core` e é ligada uma vez no `settings.py`. Referência completa:
**[Middleware](middleware.md)**.

### 12. Fixtures de teste

Teste também repete código. Fixtures usadas por mais de um app sobem para um
`conftest.py` na raiz do projeto, e o pytest as enxerga em toda a árvore abaixo:

```python
import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AbstractUser


@pytest.fixture
def user(db: None) -> AbstractUser:
    """Create and return a demo authenticated user."""
    return get_user_model().objects.create_user("ana", password="secret123")
```

## Onde isso mora?

```mermaid
flowchart TD
    A["Preciso desse código em outro lugar"] --> B{"Fala do domínio<br/>de um app?"}
    B -->|Sim| C["Fica no app<br/>(mesmo que copiado uma vez)"]
    B -->|Não| D{"Já é usado por<br/>2+ apps?"}
    D -->|Não| E["Deixe no app.<br/>Extraia na segunda cópia"]
    D -->|Sim| F{"Serviria para<br/>outro projeto?"}
    F -->|Não| G["apps/core"]
    F -->|Sim| H["Pacote instalável<br/>(reusable app)"]
```

!!! info "Quando virar pacote instalável"
    Se o mesmo `core` já foi copiado para dois projetos, ele parou de ser código
    compartilhado *do projeto* e virou uma biblioteca. O Django tem um guia
    oficial para empacotar um app e distribuir no PyPI — a partir daí, versão,
    changelog e compatibilidade passam a ser sua responsabilidade.

## Regras que mantêm o `core` saudável

| Regra | O que acontece se quebrar |
| --- | --- |
| O `core` não importa app de domínio | Importação circular: o projeto nem sobe |
| Nada de regra de negócio | Um app herda regra de outro sem pedir |
| Um módulo por assunto, nunca um `utils` gigante | Vira depósito que ninguém mexe com confiança |
| Sem estado global (cache de módulo, singleton mutável) | Vaza dado de uma requisição para outra |
| Extraia na **segunda** cópia, não na primeira | Abstração cedo demais engessa antes de saber o formato |
| O `core` tem testes próprios | Um bug ali quebra todos os apps de uma vez |

!!! quote "Pensa como criança 🧒"
    A prateleira do meio é boa porque é **rasa**: dá para ver tudo de longe e
    pegar sem pensar. No dia em que ela vira um armário fundo, cheio de caixa
    sem etiqueta, cada um volta a comprar a sua própria fita métrica.

!!! quote "📖 Na documentação oficial"
    - [Abstract base classes](https://docs.djangoproject.com/en/stable/topics/db/models/#abstract-base-classes)
    - [Custom template tags and filters](https://docs.djangoproject.com/en/stable/howto/custom-template-tags/)
    - [Custom managers](https://docs.djangoproject.com/en/stable/topics/db/managers/)
    - [Advanced tutorial: How to write reusable apps](https://docs.djangoproject.com/en/stable/intro/reusable-apps/)

## Recap

- Código que **não fala do domínio** de nenhum app vai para um app
  compartilhado — normalmente `apps/core`, que pode não ter tabela nenhuma.
- Cada tipo de coisa tem o seu jeito de ser compartilhada: **base abstrata**
  (campos + `save`), **queryset base** (filtros encadeáveis), **mixin** (view e
  formulário), **templatetags** (dentro do template), **validators**, **fields**,
  **constantes**, **exceções**, **funções puras**, **middleware** e **fixtures**.
- Base abstrata copia os campos para o filho: sem join, sem tabela extra — mas
  com migração.
- Método compartilhado de consulta vai no **QuerySet**, não no Manager, para
  continuar encadeável.
- A seta aponta para um lado só: apps importam o `core`; o `core` não importa
  ninguém. Quebrar isso é importação circular na hora.
- Extraia na segunda cópia; quando o `core` for copiado para outro projeto, ele
  virou biblioteca.

O passo a passo criando tudo isso no blog de exemplo está no tutorial:
**[Código compartilhado entre apps](../tutorial/shared-code.md)**.
