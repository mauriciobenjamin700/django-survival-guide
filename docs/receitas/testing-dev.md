# Testes e ferramentas de desenvolvimento

Esta página junta as receitas que deixam a suíte **rápida, determinística e
honesta**, e as ferramentas que você liga no dia a dia para descobrir por que
uma página está lenta ou de onde veio uma dependência.

O básico já está no guia: [Testes](../advanced/testing.md) instala o
pytest-django e testa model, view e API; [Testes a fundo](../advanced/testing-advanced.md)
apresenta `model_bakery`, `factory_boy`, `time-machine`, `responses`/`respx` e
cobertura. Aqui a gente parte de onde aquelas páginas param: settings de teste,
paralelismo, recipes, traits, fixtures que sobrevivem a teste transacional, e
os toggles de debug que não vazam para produção. 🧪

!!! quote "Pensa como criança 🧒"
    Pensa numa **cozinha de restaurante**. Antes de abrir, o chef monta a
    **bancada de teste** (settings de teste): fogão de mentira, cliente de
    mentira, nada que cobre dinheiro de verdade. Tem **forminhas** prontas
    (factories) para fazer o mesmo bolo sempre igual, um **relógio de
    brinquedo** (time-machine) para fingir que já é amanhã, e um **telefone de
    brinquedo** (responses) que atende sem ligar para ninguém. Na cozinha de
    verdade, o chef usa o **termômetro** (debug toolbar, silk, pyinstrument) para
    descobrir qual panela está demorando. E o **checklist da porta**
    (pre-commit, ruff, import-linter) não deixa ninguém sair com o avental sujo.

## Caso de uso

A suíte do blog (`example/apps/blog/tests/`) começou pequena. Com o tempo:

- Um teste passou a **mandar requisição de verdade** porque alguém tinha a URL
  do webhook no `.env`.
- A suíte leva **minutos**, e roda em série num computador de 16 núcleos.
- Cada teste monta `Author`, `User` e `Post` à mão, com dados diferentes.
- O teste "comentário editável por 15 minutos" **falha às vezes**.
- Depois de um teste com `transaction=True`, os seguintes **perdem dados**.
- A listagem de posts está lenta, e ninguém sabe se é SQL ou Python.
- Ninguém lembra **por que** uma lib está instalada.
- Code review vive apontando a mesma coisa: `null=True` em `CharField`,
  `fields = "__all__"`, model importando lib pesada.

Cada item tem uma receita abaixo.

## Receitas

### 1. pytest-django — settings de teste que não dependem do seu `.env`

!!! quote "📖 Documentação oficial"
    [pytest-django.readthedocs.io](https://pytest-django.readthedocs.io/en/latest/)

```bash
uv add --group dev pytest pytest-django
```

O primeiro passo de uma suíte confiável é um **settings só para teste**, que
**fixa** tudo o que o ambiente de cada pessoa poderia mudar:

```python
# config/settings_test.py
from config.settings import *  # noqa: F403
from config.settings import INSTALLED_APPS, MIDDLEWARE

DEBUG: bool = False
PASSWORD_HASHERS: list[str] = ["django.contrib.auth.hashers.MD5PasswordHasher"]
STORAGES: dict[str, dict[str, str]] = {
    "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}
CACHES: dict[str, dict[str, str]] = {
    "default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}
}
TASKS: dict[str, dict[str, str]] = {
    "default": {"BACKEND": "django.tasks.backends.immediate.ImmediateBackend"}
}
BLOG_WEBHOOK_URL: str = "https://hooks.invalid/blog"
DEV_ONLY_APPS: set[str] = {"debug_toolbar", "silk"}
INSTALLED_APPS = [app for app in INSTALLED_APPS if app not in DEV_ONLY_APPS]
MIDDLEWARE = [
    middleware
    for middleware in MIDDLEWARE
    if "whitenoise" not in middleware and middleware.split(".")[0] not in DEV_ONLY_APPS
]
```

```toml
# pyproject.toml
[tool.pytest.ini_options]
DJANGO_SETTINGS_MODULE = "config.settings_test"
pythonpath = ["example"]
testpaths = ["example"]
python_files = ["test_*.py"]
addopts = "-q --strict-markers"
```

O que cada linha compra:

| Setting | Por quê |
| --- | --- |
| `MD5PasswordHasher` | O hash padrão é lento de propósito; em teste, cada `create_user` paga isso à toa |
| `InMemoryStorage` | Upload e exportação não sujam o disco nem colidem em paralelo |
| `LocMemCache` | O cache de um teste não muda o resultado do próximo via Redis |
| `ImmediateBackend` | A task roda na hora, sem worker nem broker |
| `BLOG_WEBHOOK_URL` em `.invalid` | Se algum teste esquecer o mock, falha em vez de chamar o parceiro |
| `DEV_ONLY_APPS` | Debug toolbar e silk ficam de fora mesmo com a flag ligada no `.env` |

!!! danger "Fixe as integrações, não confie no `.env`"
    Se a URL de um serviço externo vem do ambiente, a máquina de quem tem o
    `.env` completo roda a suíte **batendo no serviço real**. O teste passa pelo
    motivo errado, ou cobra dinheiro de verdade num gateway. Sobrescreva no
    settings de teste com um endereço que não resolve (`.invalid` é reservado
    para isso) ou troque a classe do cliente por uma falsa.

#### Dados que um teste transacional apaga

Um teste com `@pytest.mark.django_db(transaction=True)` limpa **todas** as
tabelas no fim, inclusive as que uma data migration preencheu. O teste seguinte
encontra a tabela vazia, e o erro aparece num lugar que não tem defeito
nenhum. A cura é re-semear antes de cada teste que usa banco. Acrescente ao
`conftest.py` do blog, junto das fixtures que já estão lá:

```python
# apps/blog/tests/conftest.py
import pytest

from apps.blog.models import Tag

DEFAULT_TAGS: tuple[str, ...] = ("geral", "anuncios")


@pytest.fixture(autouse=True)
def _default_tags(request: pytest.FixtureRequest) -> None:
    """Re-create the default tags before every test that touches the database.

    A ``transaction=True`` test truncates every table when it ends, including
    rows a data migration created once. Re-seeding with ``get_or_create`` is
    idempotent, so it costs one query per tag when the rows already exist.

    Args:
        request: The pytest request, used to see whether the test uses the DB.
    """
    names = set(request.fixturenames)
    if request.node.get_closest_marker("django_db") is None:
        if not {"db", "transactional_db"} & names:
            return
        request.getfixturevalue(
            "transactional_db" if "transactional_db" in names else "db"
        )
    for name in DEFAULT_TAGS:
        Tag.objects.get_or_create(name=name)
```

!!! warning "`--reuse-db`: rápido, até deixar de ser"
    `pytest --reuse-db` mantém o banco de teste entre execuções e pula a
    criação. Ótimo num ciclo curto, mas o banco reaproveitado **não volta** se
    você trocou de branch, editou uma migration já aplicada ou mudou um dado
    semeado com `get_or_create` (ele já existe, então não é atualizado). O
    sintoma são falhas fantasma que somem com `--create-db`. Em projeto cujo
    schema muda a cada entrega, deixe `--reuse-db` **fora** do `addopts` e use
    só quando quiser, sabendo que `--create-db` é o botão de reset.

!!! tip "Um `conftest.py` por app, não um gigante"
    Fixtures globais (usuário, cliente autenticado) no `conftest.py` da raiz;
    fixtures do blog no `apps/blog/tests/conftest.py`. Um único arquivo com
    milhares de linhas vira o lugar onde ninguém acha nada e todo mundo copia.

**Combina com:** pytest-xdist, [Testes](../advanced/testing.md),
[Configuração por ambiente](../referencia/config-ambientes.md).

### 2. pytest-xdist — a suíte em todos os núcleos

!!! quote "📖 Documentação oficial"
    [pytest-xdist.readthedocs.io](https://pytest-xdist.readthedocs.io/en/stable/)

```bash
uv add --group dev pytest-xdist
uv run pytest -n auto
```

`-n auto` sobe um processo por núcleo. O pytest-django cuida do banco sozinho:
cada processo ganha o próprio banco de teste, com sufixo (`test_blog_gw0`,
`test_blog_gw1`...).

| Comando | Quando |
| --- | --- |
| `pytest -n auto` | Dia a dia e CI |
| `pytest -n auto --dist loadfile` | Testes do mesmo arquivo no mesmo processo (fixtures caras de módulo) |
| `pytest -n 0` | Desliga o paralelismo para usar `breakpoint()` |
| `pytest -n auto --maxprocesses 4` | Limita os processos quando o banco ou a máquina não aguentam |

O que quebra em paralelo é tudo que é **compartilhado fora do banco**: arquivo
gravado num caminho fixo, chave de Redis, porta fixa. O settings de teste da
receita 1 já resolve storage e cache. Para arquivos temporários, use a fixture
`tmp_path`, que é única por teste.

!!! warning "Duas suítes, um Postgres"
    O sufixo `_gw0` separa os processos de **uma** execução. Dois jobs de CI, ou
    duas pessoas, apontando para o **mesmo servidor** Postgres criam
    `test_blog_gw0` ao mesmo tempo e derrubam o banco um do outro. Dê um sufixo
    por execução:

    ```python
    # config/settings_test.py
    import os

    from config.settings import DATABASES

    if DATABASES["default"]["ENGINE"].endswith("postgresql"):
        suffix = os.environ.get("TEST_DB_SUFFIX", "")
        DATABASES["default"]["TEST"] = {"NAME": f"test_blog{suffix}"}
    ```

    No CI: `TEST_DB_SUFFIX=_$CI_JOB_ID uv run pytest -n auto`.

**Combina com:** pytest-django (settings de teste), pre-commit (rodar no
`pre-push`).

### 3. pytest-mock — trocar uma peça sem desmontar a máquina

!!! quote "📖 Documentação oficial"
    [pytest-mock.readthedocs.io](https://pytest-mock.readthedocs.io/en/latest/)

```bash
uv add --group dev pytest-mock
```

A fixture `mocker` é o `unittest.mock` com limpeza automática no fim do teste.
O código a testar publica um post e enfileira a exportação da [receita de
xlsxwriter](documents.md#3-xlsxwriter-exportacao-grande-e-formatada):

```python
# apps/blog/services.py
from apps.blog.models import Post
from apps.blog.tasks import export_published_posts


def publish(post: Post) -> Post:
    """Publish a post and refresh the published-posts spreadsheet.

    Args:
        post: The draft to publish.

    Returns:
        The same post, now published and saved.
    """
    post.status = Post.Status.PUBLISHED
    post.save()
    export_published_posts.enqueue()
    return post
```

```python
# apps/blog/tests/test_services.py
from pytest_mock import MockerFixture

from apps.blog.models import Author, Post
from apps.blog.services import publish


def test_publish_enqueues_the_export(mocker: MockerFixture, author: Author) -> None:
    """Publishing stamps the date and enqueues exactly one export."""
    task = mocker.patch("apps.blog.services.export_published_posts")
    post = Post.objects.create(title="Rascunho", body="Texto", author=author)

    publish(post)

    task.enqueue.assert_called_once_with()
    assert post.published_at is not None


def test_publish_saves_once(mocker: MockerFixture, author: Author) -> None:
    """``spy`` runs the real ``save`` and still counts the calls."""
    mocker.patch("apps.blog.services.export_published_posts")
    post = Post.objects.create(title="Rascunho", body="Texto", author=author)
    save = mocker.spy(Post, "save")

    publish(post)

    assert save.call_count == 1
```

!!! warning "Faça o patch onde o nome é **usado**"
    `services.py` fez `from apps.blog.tasks import export_published_posts`, então
    o nome que o código chama mora em `apps.blog.services`. Patch em
    `apps.blog.tasks.export_published_posts` não pega nada: o `services` já
    guardou a referência antiga.

!!! warning "Task do Django é imutável"
    `mocker.patch.object(export_published_posts, "enqueue")` falha com
    `TypeError`: a `Task` do Django é um dataclass congelado. Troque a task
    inteira pelo caminho do módulo, como acima.

!!! tip "Não mocke o que o Django já finge"
    E-mail enviado em teste já cai em `django.core.mail.outbox` (o ambiente de
    teste troca o backend sozinho), arquivo tem `InMemoryStorage`, cache tem
    `LocMemCache`. Eles testam mais do que um mock e quebram menos quando o
    código muda.

**Combina com:** responses/respx (HTTP), time-machine (relógio).

### 4. model_bakery — recipes e campos próprios

!!! quote "📖 Documentação oficial"
    [model-bakery.readthedocs.io](https://model-bakery.readthedocs.io/en/latest/)

```bash
uv add --group dev model-bakery
```

`baker.make(Post)` está em [Testes a fundo](../advanced/testing-advanced.md).
O passo seguinte são **recipes**: "post publicado" e "post com dois comentários
aprovados" viram peças com nome.

```python
# apps/blog/baker_recipes.py
from django.utils import timezone
from model_bakery.recipe import Recipe, foreign_key, related, seq

from apps.blog.models import Author, Comment, Post

author = Recipe(Author, display_name=seq("Autor "))

published_post = Recipe(
    Post,
    title=seq("Post publicado "),
    author=foreign_key(author),
    status=Post.Status.PUBLISHED,
    published_at=timezone.now,
)

approved_comment = Recipe(Comment, is_approved=True, author_name="Leitor")

discussed_post = published_post.extend(
    comments=related(approved_comment, approved_comment),
)
```

```python
# apps/blog/tests/test_recipes.py
import pytest
from model_bakery import baker

from apps.blog.models import Post


@pytest.mark.django_db
def test_discussed_post_has_two_approved_comments() -> None:
    """The recipe builds the post, its author and both comments."""
    post: Post = baker.make_recipe("blog.discussed_post")

    assert post.is_published
    assert post.comments.filter(is_approved=True).count() == 2


@pytest.mark.django_db
def test_sequence_gives_unique_titles() -> None:
    """``seq`` appends a counter, so batches never collide on unique fields."""
    posts: list[Post] = baker.make_recipe("blog.published_post", _quantity=3)

    assert len({post.title for post in posts}) == 3
```

O arquivo precisa se chamar `baker_recipes.py` e ficar na raiz do app: é lá que
`make_recipe("blog.<nome>")` procura.

!!! warning "Campo próprio precisa de gerador"
    O bakery escolhe o valor pelo **tipo exato** do campo. Um campo customizado
    (um `CPFField` que herda de `CharField`, um `MoneyField`) não é reconhecido e
    o `make` falha. Registre um gerador no settings de teste:

    ```python
    # config/settings_test.py
    BAKER_CUSTOM_FIELDS_GEN: dict[str, str] = {
        "apps.core.fields.CPFField": "apps.core.testing.fake_cpf",
    }
    ```

    O valor é o caminho de uma função sem argumentos que devolve um valor
    **válido** (CPF com dígito verificador certo, não 11 dígitos aleatórios).

!!! tip "`prepare` quando não precisa do banco"
    `baker.prepare_recipe(...)` monta o objeto sem salvar. Teste de método puro
    (`__str__`, uma property) fica mais rápido e nem precisa de `django_db`.

**Combina com:** factory_boy (para os models centrais), pytest-django.

### 5. factory_boy + Faker — traits e relações muitos-para-muitos

!!! quote "📖 Documentação oficial"
    [factoryboy.readthedocs.io](https://factoryboy.readthedocs.io/en/stable/) ·
    [faker.readthedocs.io](https://faker.readthedocs.io/en/master/)

```bash
uv add --group dev factory-boy
```

O Faker já vem como dependência. Além de `SubFactory`, o factory_boy tem duas
peças que o bakery não tem: **traits** (um "modo" que liga vários campos de
uma vez) e **post_generation** (mexer em M2M depois de salvar).

```python
# apps/blog/tests/factories.py
from typing import Any

import factory
from django.contrib.auth import get_user_model
from django.utils import timezone

from apps.blog.models import Author, Post, Tag


class UserFactory(factory.django.DjangoModelFactory):
    """Build a user whose username can never collide."""

    class Meta:
        model = get_user_model()
        skip_postgeneration_save = True

    username = factory.Sequence(lambda n: f"user{n:04d}")
    email = factory.LazyAttribute(lambda user: f"{user.username}@example.com")


class AuthorFactory(factory.django.DjangoModelFactory):
    """Build an author with a realistic Brazilian name."""

    class Meta:
        model = Author

    user = factory.SubFactory(UserFactory)
    display_name = factory.Faker("name", locale="pt_BR")


class TagFactory(factory.django.DjangoModelFactory):
    """Build a tag, reusing the row when the name already exists."""

    class Meta:
        model = Tag
        django_get_or_create = ("name",)

    name = factory.Sequence(lambda n: f"tag-{n}")


class PostFactory(factory.django.DjangoModelFactory):
    """Build a draft post; ``published=True`` switches on the publish trait."""

    class Meta:
        model = Post
        skip_postgeneration_save = True

    title = factory.Faker("sentence", nb_words=5, locale="pt_BR")
    body = factory.Faker("paragraph", locale="pt_BR")
    author = factory.SubFactory(AuthorFactory)

    class Params:
        published = factory.Trait(
            status=Post.Status.PUBLISHED,
            published_at=factory.LazyFunction(timezone.now),
        )

    @factory.post_generation
    def tags(self, create: bool, extracted: list[str] | None, **kwargs: Any) -> None:
        """Attach tags by name: ``PostFactory(tags=["django", "orm"])``.

        Args:
            create: ``False`` for ``build()``, which cannot touch an M2M.
            extracted: The tag names passed to the factory, if any.
            **kwargs: Unused ``tags__*`` overrides, required by factory_boy.
        """
        if create and extracted:
            self.tags.set([TagFactory(name=name) for name in extracted])
```

```python
# apps/blog/tests/test_factories.py
import pytest

from apps.blog.models import Tag
from apps.blog.tests.factories import PostFactory


@pytest.mark.django_db
def test_trait_and_tags() -> None:
    """One keyword publishes the post; tags are shared by name."""
    live = PostFactory(published=True, tags=["django", "orm"])
    draft = PostFactory(tags=["django"])

    assert live.is_published
    assert not draft.is_published
    assert set(live.tags.values_list("name", flat=True)) == {"django", "orm"}
    assert Tag.objects.filter(name="django").count() == 1


def test_build_does_not_touch_the_database() -> None:
    """``build`` returns an unsaved instance, no ``django_db`` needed."""
    assert PostFactory.build().pk is None
```

!!! warning "Faker em campo único: use `Sequence`"
    `factory.Faker("user_name")` num campo `unique=True` funciona até o dia em
    que o Faker sorteia o mesmo nome duas vezes e a suíte falha com
    `IntegrityError` **de vez em quando**. Campo único usa `Sequence`; o Faker
    fica para o que pode repetir (nome de exibição, texto).

!!! tip "bakery **e** factory_boy no mesmo projeto?"
    Acontece, e funciona, desde que cada model tenha **um** dono. Regra prática:
    factory_boy para as entidades centrais, que têm "modos" (post publicado,
    rascunho, com tags); bakery para o resto, onde qualquer valor válido serve.
    Duas fábricas para o mesmo model divergem em semanas.

!!! note "`skip_postgeneration_save`"
    Sem ele, o factory_boy salva o objeto de novo depois do `post_generation` e
    avisa que esse comportamento vai mudar. Como `tags.set()` já grava a relação,
    o segundo `save()` é desperdício.

**Combina com:** model_bakery, pytest-django.

### 6. time-machine — o relógio de brinquedo

!!! quote "📖 Documentação oficial"
    [time-machine.readthedocs.io](https://time-machine.readthedocs.io/en/latest/)

```bash
uv add --group dev time-machine
```

A regra: o leitor pode editar o comentário por 15 minutos.

```python
# apps/blog/moderation.py
from datetime import timedelta

from django.utils import timezone

from apps.blog.models import Comment

EDIT_WINDOW: timedelta = timedelta(minutes=15)


def can_edit(comment: Comment) -> bool:
    """Tell whether a reader may still edit their comment.

    Args:
        comment: The comment being edited.

    Returns:
        ``True`` during the first 15 minutes after the comment was created.
    """
    return timezone.now() - comment.created_at <= EDIT_WINDOW
```

O teste viaja **a partir de agora**, nos dois lados da fronteira:

```python
# apps/blog/tests/test_moderation.py
from datetime import timedelta

import time_machine
from django.utils import timezone

from apps.blog.models import Comment, Post
from apps.blog.moderation import can_edit


def test_edit_window_closes_after_fifteen_minutes(published_post: Post) -> None:
    """Editable at minute 14, locked at minute 16."""
    comment = Comment.objects.create(
        post=published_post, author_name="Bia", email="bia@example.com", body="Oi"
    )
    with time_machine.travel(timezone.now() + timedelta(minutes=14), tick=False):
        assert can_edit(comment)
    with time_machine.travel(timezone.now() + timedelta(minutes=16), tick=False):
        assert not can_edit(comment)
```

!!! danger "O relógio do banco não viaja"
    O time-machine troca o relógio do **Python**. Tudo o que o **banco** calcula
    continua na hora real: a função `Now()`, `db_default=Now()`, `CURRENT_TIMESTAMP`
    num SQL cru. Um filtro `created_at__gte=Now() - EDIT_WINDOW` não enxerga a
    viagem. Se a regra precisa ser testada com o tempo congelado, calcule o
    instante no Python (`timezone.now() - EDIT_WINDOW`) e passe para a query.

!!! tip "Migrando do freezegun"
    | freezegun | time-machine |
    | --- | --- |
    | `@freeze_time("2026-01-01")` | `@time_machine.travel(dt.datetime(2026, 1, 1, tzinfo=dt.UTC), tick=False)` |
    | `frozen.tick(delta)` | `traveller.shift(delta)` |
    | `freeze_time(..., tick=True)` | `time_machine.travel(...)` (o padrão já anda) |

    Detalhes e a fixture `time_machine` em
    [Testes a fundo](../advanced/testing-advanced.md#alternativa-time-machine).

**Combina com:** pytest-mock, factory_boy (`LazyFunction(timezone.now)` respeita
a viagem).

### 7. responses / respx — HTTP sem rede

!!! quote "📖 Documentação oficial"
    [responses (PyPI)](https://pypi.org/project/responses/) ·
    [lundberg.github.io/respx](https://lundberg.github.io/respx/)

```bash
uv add --group dev responses respx
```

`responses` intercepta o `requests`; `respx`, o `httpx`. O código avisa um site
parceiro quando um post vai ao ar:

```python
# apps/blog/webhooks.py
import requests
from django.conf import settings

from apps.blog.models import Post

TIMEOUT_SECONDS: float = 5.0


def announce(post: Post) -> bool:
    """Tell the partner site that a post went live.

    Args:
        post: The post just published.

    Returns:
        ``True`` when the partner accepted the announcement.
    """
    response = requests.post(
        settings.BLOG_WEBHOOK_URL,
        json={"slug": post.slug, "title": post.title},
        timeout=TIMEOUT_SECONDS,
    )
    return response.status_code == 202
```

Uma fixture estrita e um **matcher** que confere o corpo enviado, não só a URL:

```python
# apps/blog/tests/test_webhooks.py
from collections.abc import Iterator

import httpx
import pytest
import responses
import respx
from django.conf import settings
from responses import matchers

from apps.blog.models import Post
from apps.blog.webhooks import announce


@pytest.fixture
def mocked_http() -> Iterator[responses.RequestsMock]:
    """Fail the test if a mocked URL is never called, or an unknown one is.

    Yields:
        The active ``RequestsMock`` registry.
    """
    with responses.RequestsMock(assert_all_requests_are_fired=True) as mock:
        yield mock


def test_announce_sends_slug_and_title(
    mocked_http: responses.RequestsMock, published_post: Post
) -> None:
    """The partner receives exactly the slug and the title."""
    mocked_http.post(
        settings.BLOG_WEBHOOK_URL,
        status=202,
        match=[
            matchers.json_params_matcher(
                {"slug": published_post.slug, "title": published_post.title}
            )
        ],
    )

    assert announce(published_post)


def test_httpx_with_respx(respx_mock: respx.MockRouter) -> None:
    """``respx_mock`` is the pytest fixture respx installs for ``httpx``."""
    respx_mock.get("https://api.invalid/ping").respond(200, json={"ok": True})

    assert httpx.get("https://api.invalid/ping").json() == {"ok": True}
```

!!! tip "Matcher pega o bug que a URL não pega"
    Um mock que só confere a URL passa mesmo se o código mandar o JSON errado.
    `json_params_matcher` (ou `matchers.query_param_matcher` para GET) faz o
    teste falhar quando o **conteúdo** muda.

!!! warning "A rede de segurança é o settings"
    O mock protege o teste que lembrou de mockar. O `BLOG_WEBHOOK_URL` em
    `.invalid` da receita 1 protege **todos os outros**: uma chamada esquecida
    falha com erro de DNS em vez de chegar ao parceiro.

**Combina com:** pytest-django (settings de teste),
[APIs externas](../referencia/external-apis.md).

### 8. django-debug-toolbar — só quando você pede

!!! quote "📖 Documentação oficial"
    [django-debug-toolbar.readthedocs.io](https://django-debug-toolbar.readthedocs.io/en/latest/)

```bash
uv add --group dev django-debug-toolbar
```

A toolbar mostra as queries, o tempo e os templates de cada página
([Afins](../libs/afins.md) apresenta). O cuidado é **como ligar**: com
`DEBUG` **e** uma flag explícita, para não pesar todo request de todo dev nem,
por acidente, entrar em produção. No fim do `config/settings.py`:

```python
# config/settings.py
def _flag(name: str) -> bool:
    """Read an on/off environment variable that only works with DEBUG on.

    Args:
        name: The environment variable name.

    Returns:
        ``True`` only when the variable is ``"true"`` and ``DEBUG`` is on.
    """
    return DEBUG and os.environ.get(name, "false").lower() == "true"


if _flag("DJANGO_DEBUG_TOOLBAR"):
    INSTALLED_APPS += ["debug_toolbar"]
    MIDDLEWARE.insert(0, "debug_toolbar.middleware.DebugToolbarMiddleware")
    INTERNAL_IPS: list[str] = ["127.0.0.1"]
```

E as URLs entram só quando o app está instalado:

```python
# config/urls.py
from django.conf import settings
from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import URLPattern, URLResolver, include, path

urlpatterns: list[URLPattern | URLResolver] = [
    path("admin/", admin.site.urls),
    path("login/", auth_views.LoginView.as_view(), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("api/", include("apps.blog.api.urls", namespace="blog-api")),
    path("", include("apps.blog.urls", namespace="blog")),
]

if "debug_toolbar" in settings.INSTALLED_APPS:
    from debug_toolbar.toolbar import debug_toolbar_urls

    urlpatterns += debug_toolbar_urls()
```

Ligue com `DJANGO_DEBUG_TOOLBAR=true make run`.

!!! danger "Nunca em produção"
    A toolbar mostra SQL, settings e headers para quem passar no
    `INTERNAL_IPS`. O duplo portão (`DEBUG` **e** flag) e o pacote no grupo
    `dev` (que a imagem de produção não instala) garantem que ela não existe lá.

!!! warning "Não aparece no Docker?"
    Dentro do container, o request chega do IP do gateway da rede Docker, não de
    `127.0.0.1`, e a toolbar se esconde. A própria toolbar traz um critério que
    entende Docker; ligue dentro do mesmo `if`:
    `DEBUG_TOOLBAR_CONFIG = {"SHOW_TOOLBAR_CALLBACK":
    "debug_toolbar.middleware.show_toolbar_with_docker"}`.

!!! note "E nos testes?"
    A toolbar detecta que está rodando sob pytest e fica desligada. Mesmo assim,
    o settings de teste da receita 1 a remove de `INSTALLED_APPS`: a suíte não
    deve depender de qual flag está no `.env` de quem roda.

**Combina com:** django-silk, [Performance](../referencia/performance.md).

### 9. django-silk — o histórico de requests

!!! quote "📖 Documentação oficial"
    [github.com/jazzband/django-silk](https://github.com/jazzband/django-silk)

```bash
uv add --group dev django-silk
```

A toolbar mostra **a página que você está vendo**. O silk **grava** todo
request (inclusive os de API, que não têm HTML para a toolbar) e deixa você
comparar depois em `/silk/`. Mesmo padrão de flag, logo abaixo da toolbar:

```python
# config/settings.py
if _flag("DJANGO_SILK"):
    INSTALLED_APPS += ["silk"]
    MIDDLEWARE.append("silk.middleware.SilkyMiddleware")
    SILKY_PYTHON_PROFILER: bool = False
    SILKY_MAX_RECORDED_REQUESTS: int = 2_000
    SILKY_MAX_RECORDED_REQUESTS_CHECK_PERCENT: int = 10
    SILKY_AUTHENTICATION: bool = True
    SILKY_AUTHORISATION: bool = True
```

```python
# config/urls.py
if "silk" in settings.INSTALLED_APPS:
    urlpatterns += [path("silk/", include("silk.urls", namespace="silk"))]
```

```bash
DJANGO_SILK=true uv run python example/manage.py migrate
DJANGO_SILK=true make run
```

!!! warning "Cuidado com `@silk_profile` no código do app"
    O silk oferece um decorador, `@silk_profile(name=...)`, para medir uma função
    dentro do request. Só que o `import silk` no `exports.py` faz o silk virar
    dependência de **produção**: a imagem que não instala o grupo `dev` quebra no
    import. Para medir uma função, use o pyinstrument (receita 10), que roda de
    fora do código.

!!! warning "O silk tem custo, e ele cresce"
    Cada request vira linhas no banco (SQL, headers, corpo). Por isso:
    `SILKY_MAX_RECORDED_REQUESTS` limita o histórico (a limpeza roda em 10% dos
    requests, pelo `..._CHECK_PERCENT`) e `SILKY_PYTHON_PROFILER` fica
    **desligado** por padrão: ligado, ele perfila cada request e deixa tudo
    visivelmente mais lento. Ligue só enquanto investiga.
    `python manage.py silk_clear_request_log` zera o histórico.

!!! danger "Silk grava corpo de request"
    Senha de formulário de login, token no header: tudo vai para a tabela do
    silk. Mais um motivo para ele existir só em dev, com
    `SILKY_AUTHENTICATION`/`SILKY_AUTHORISATION` ligados.

**Combina com:** django-debug-toolbar, pyinstrument,
[Observabilidade](../referencia/observability.md).

### 10. pyinstrument — onde o Python gasta o tempo

!!! quote "📖 Documentação oficial"
    [pyinstrument.readthedocs.io](https://pyinstrument.readthedocs.io/en/latest/)

```bash
uv add --group dev pyinstrument
```

Toolbar e silk respondem "quantas queries". Quando o problema é **Python**
(montar planilha, renderizar PDF, serializar), o pyinstrument mostra a árvore de
chamadas sem o ruído de um profiler tradicional. Um comando que perfila a
exportação da [receita de xlsxwriter](documents.md#3-xlsxwriter-exportacao-grande-e-formatada):

```python
# apps/blog/management/commands/profile_export.py
from typing import Any

from django.core.management.base import BaseCommand
from pyinstrument import Profiler

from apps.blog.exports import export_posts_xlsx
from apps.blog.models import Post


class Command(BaseCommand):
    """Profile the published-posts export and print where the time goes."""

    help = "Profile the xlsx export of published posts."

    def handle(self, *args: Any, **options: Any) -> None:
        """Run the export under pyinstrument and print the call tree.

        Args:
            *args: Unused positional arguments.
            **options: Unused command options.
        """
        with Profiler(interval=0.001) as profiler:
            export_posts_xlsx(Post.objects.published())
        self.stdout.write(profiler.output_text(unicode=True, color=False))
```

```text
0.008 Command.handle  apps/blog/management/commands/profile_export.py:16
└─ 0.008 export_posts_xlsx  apps/blog/exports.py:38
   ├─ 0.004 Workbook.close  xlsxwriter/workbook.py:516
   │     [17 frames hidden]  xlsxwriter, <built-in>, zipfile
   ├─ 0.002 PostQuerySet._iterator  django/db/models/query.py:58
```

Para perfilar um request, o middleware do pyinstrument responde com o
relatório em HTML quando a URL tem `?profile`:

```python
# config/settings.py
if _flag("DJANGO_PYINSTRUMENT"):
    MIDDLEWARE.append("pyinstrument.middleware.ProfilerMiddleware")
```

!!! tip "Perfile com dados de verdade"
    Com 3 posts, tudo é rápido. Rode `make seed` (ou um script com
    `baker.make(..., _quantity=50_000)`) antes: o gargalo só aparece no volume.

**Combina com:** django-silk, [Performance](../referencia/performance.md).

### 11. django-extensions — o canivete de comandos

!!! quote "📖 Documentação oficial"
    [django-extensions.readthedocs.io](https://django-extensions.readthedocs.io/en/latest/)

```bash
uv add --group dev django-extensions
```

Mesmo padrão: `if _flag("DJANGO_EXTENSIONS"): INSTALLED_APPS += ["django_extensions"]`.
Os comandos que mais pagam o aluguel:

| Comando | O que faz |
| --- | --- |
| `manage.py shell_plus` | Shell com todos os models já importados |
| `manage.py shell_plus --print-sql` | Mostra o SQL de cada queryset avaliado no shell |
| `manage.py show_urls --format aligned` | Lista toda URL, view e nome, alinhados |
| `manage.py graph_models blog -o blog.png` | Diagrama dos models (precisa de `pydot`) |
| `manage.py runserver_plus` | Runserver com debugger no navegador (precisa de `Werkzeug`) |

!!! warning "Use os comandos, não os campos"
    O django-extensions também traz campos e models (`AutoSlugField`,
    `TimeStampedModel`). Usou um deles, e **cada migration** passa a importar
    `django_extensions`: a lib vira dependência de produção para sempre, mesmo
    que você só quisesse o `shell_plus`. Para timestamp e slug, uma base
    abstrata própria resolve (veja [Código
    compartilhado](../tutorial/shared-code.md)).

**Combina com:** pyinstrument, [Management commands](../referencia/management-commands.md).

### 12. pipdeptree — quem puxou essa dependência?

!!! quote "📖 Documentação oficial"
    [pipdeptree (PyPI)](https://pypi.org/project/pipdeptree/)

```bash
uv add --group dev pipdeptree
uv run pipdeptree --reverse --packages pillow
```

```text
pillow==13.0.0
├── reportlab==5.1.3 [requires: pillow>=13.0.0]
└── weasyprint==70.0 [requires: pillow>=9.1.0]
```

`--reverse` inverte a árvore: em vez de "o que o WeasyPrint usa", mostra "quem
depende do Pillow". É a pergunta certa antes de remover ou atualizar algo.

| Comando | Quando |
| --- | --- |
| `pipdeptree --reverse --packages X` | "Posso remover X?" |
| `pipdeptree --warn fail` | No CI: falha se houver dependência conflitante |
| `pipdeptree --depth 1` | Só as dependências diretas de cada pacote |

!!! tip "Com uv, já vem embutido"
    `uv tree --invert --package pillow` responde a mesma pergunta sem instalar
    nada. O pipdeptree continua útil em ambientes que não usam uv (imagem
    antiga, `pip` puro).

**Combina com:** [Lint e boas práticas](../sobre/lint.md).

### 13. ruff — as regras `DJ` do Django

!!! quote "📖 Documentação oficial"
    [docs.astral.sh/ruff — flake8-django (DJ)](https://docs.astral.sh/ruff/rules/#flake8-django-dj)

A configuração do ruff está em [Lint e boas práticas](../sobre/lint.md). Falta
ligar o grupo que conhece o Django:

```toml
# pyproject.toml
[tool.ruff.lint]
select = ["E", "W", "F", "I", "B", "C4", "UP", "N", "SIM", "RUF", "ANN", "DJ"]
```

Num arquivo com os erros clássicos de review:

```python
# apps/blog/newsletter.py
from django import forms
from django.db import models


class Newsletter(models.Model):
    """A newsletter issue sent to the blog subscribers."""

    subject = models.CharField(max_length=200, null=True)

    def send(self) -> None:
        """Send the issue."""

    class Meta:
        ordering = ["-id"]


class NewsletterForm(forms.ModelForm):
    """Form for a newsletter issue."""

    class Meta:
        model = Newsletter
        fields = "__all__"
```

```text
apps/blog/newsletter.py:5:7: DJ008 Model does not define `__str__` method
apps/blog/newsletter.py:8:15: DJ001 Avoid using `null=True` on string-based fields such as `CharField`
apps/blog/newsletter.py:13:5: DJ012 Order of model's inner classes, methods, and fields does not follow the Django Style Guide: `Meta` class should come before custom method
apps/blog/newsletter.py:22:9: DJ007 Do not use `__all__` with `ModelForm`, use `fields` instead
```

| Regra | Por quê |
| --- | --- |
| `DJ001` | `CharField` com `null=True` tem **dois** "vazios" (`None` e `""`) |
| `DJ007` | `fields = "__all__"` expõe no form todo campo novo que alguém criar |
| `DJ008` | Sem `__str__`, o admin e os logs mostram `Newsletter object (1)` |
| `DJ012` | Ordem padrão do model: campos, `Meta`, `__str__`, métodos |

!!! tip "Um ruff no lugar de três"
    Projetos mais antigos rodam isort + black + flake8, cada um com sua versão e
    sua config. O ruff faz os três (`I`, `ruff format`, `E`/`F`/`W`) muito mais
    rápido, num só bloco do `pyproject.toml`.

**Combina com:** pre-commit, import-linter.

### 14. import-linter — fronteiras que o ruff não vê

!!! quote "📖 Documentação oficial"
    [import-linter.readthedocs.io](https://import-linter.readthedocs.io/en/stable/)

O tutorial já trava as fronteiras entre apps em
[Código compartilhado, passo 6](../tutorial/shared-code.md#passo-6-trave-a-fronteira-com-import-linter).
Uma receita a mais, que junta esta página com a de
[Documentos](documents.md): **models e forms não importam lib pesada**. Gerar
planilha e PDF é trabalho de módulo próprio (`exports.py`, `pdf.py`); se um
`models.py` importa pandas, todo processo que carrega os models paga o
import.

```toml
# pyproject.toml
[tool.importlinter]
root_packages = ["apps"]
include_external_packages = true

[[tool.importlinter.contracts]]
name = "models and forms stay light"
type = "forbidden"
source_modules = ["apps.blog.models", "apps.blog.forms"]
forbidden_modules = ["pandas", "openpyxl", "xlsxwriter", "weasyprint", "reportlab", "pyhanko"]
```

```bash
make imports
```

```text
models and forms stay light
---------------------------

apps.blog.forms is not allowed to import pandas:

-   apps.blog.forms -> pandas (l.37)
```

!!! warning "Proibir pacote de fora pede `include_external_packages`"
    Sem `include_external_packages = true`, o import-linter só enxerga os
    pacotes do `root_packages` e recusa o contrato com erro de configuração. E
    só vale o **pacote raiz** (`pandas`, não `pandas.io`).

**Combina com:** pre-commit, [Código compartilhado](../tutorial/shared-code.md).

### 15. pre-commit — o checklist da porta

!!! quote "📖 Documentação oficial"
    [pre-commit.com](https://pre-commit.com/)

O básico (instalar, `rev:` fixo, `--no-verify`) está em
[CI/CD](../sobre/ci-cd.md). A receita aqui junta tudo desta página: ruff a cada
commit, import-linter a cada commit, e a suíte paralela só no **push**, que
acontece menos.

```bash
uv add --group dev pre-commit
uv run pre-commit install
```

```yaml
# .pre-commit-config.yaml
default_install_hook_types: [pre-commit, pre-push]
repos:
  - repo: https://github.com/astral-sh/ruff-pre-commit
    rev: v0.15.0
    hooks:
      - id: ruff-check
        args: [--fix]
      - id: ruff-format

  - repo: local
    hooks:
      - id: import-linter
        name: import-linter
        entry: uv run lint-imports
        language: system
        pass_filenames: false
        types: [python]
      - id: pytest
        name: pytest (rápido)
        entry: uv run pytest -q -x -n auto
        language: system
        pass_filenames: false
        stages: [pre-push]
```

!!! tip "`repo: local` usa o seu ambiente"
    Hooks `language: system` rodam com o que o `uv` já instalou, na mesma versão
    que o CI. `pass_filenames: false` porque import-linter e pytest olham o
    projeto inteiro, não os arquivos do commit.

!!! warning "`default_install_hook_types`"
    Sem essa linha, `pre-commit install` só instala o hook de `pre-commit`, e o
    estágio `pre-push` nunca roda. Com ela, um `install` cobre os dois.

**Combina com:** ruff, import-linter, pytest-xdist, [CI/CD](../sobre/ci-cd.md).

## Recap

- **Settings de teste** fixam tudo o que o `.env` poderia mudar: hasher rápido,
  storage e cache em memória, tasks imediatas, integrações apontando para
  `.invalid`, ferramentas de debug fora.
- Teste `transaction=True` apaga dados semeados: re-semeie numa fixture
  `autouse`. `--reuse-db` é opt-in, com `--create-db` como botão de reset.
- **xdist** separa os bancos por processo; o que quebra é o que é compartilhado
  fora dele.
- **pytest-mock**: patch onde o nome é usado; a `Task` do Django é imutável.
- **bakery** com recipes e gerador para campo próprio; **factory_boy** com
  traits, `post_generation` e `Sequence` em campo único.
- **time-machine** não mexe no relógio do banco.
- **responses/respx** com modo estrito e matcher de conteúdo.
- **toolbar, silk, pyinstrument, extensions**: só com `DEBUG` **e** flag, no
  grupo `dev`. Silk tem custo; extensions só pelos comandos.
- **pipdeptree --reverse** (ou `uv tree --invert`), **ruff `DJ`**,
  **import-linter** com pacotes externos e **pre-commit** com hook de push.

Voltar para [Receitas](index.md).
