# Libs de UI: unfold, tables2, WYSIWYG, vite e componentes

O Django já vem com um admin funcional e um sistema de templates que renderiza
HTML. Mas em 2026 quase todo projeto acaba querendo um pouco mais: um admin
**bonito** e moderno, tabelas **ordenáveis e paginadas** sem escrever HTML na
mão, um editor de texto **rico** (negrito, imagens, links) para quem escreve
conteúdo, uma ponte para o **frontend moderno** (Vite/React/Vue) e **componentes**
de template reutilizáveis. Esta página é o catálogo dessas peças.

!!! quote "Pensa como criança 🧒"
    Você já tem uma casa (o Django) com paredes e portas que funcionam. Estas
    libs são a **decoração e os móveis**: uma tinta bonita nas paredes (unfold),
    prateleiras que se organizam sozinhas (tables2), uma máquina de escrever
    chique (WYSIWYG), um encanamento que liga a cozinha nova ao resto da casa
    (vite) e peças de encaixe que você monta uma vez e usa em todo cômodo
    (componentes). A casa funciona sem elas — mas fica muito mais gostosa de morar.

## Caso de uso

Você tem o blog de exemplo (`apps.blog` com `Post`, `Author`, `Tag`, `Comment`).
Hoje:

- O admin funciona, mas é cinza e datado — o cliente reclama que "parece de
  2010".
- A página pública de posts é uma tabela HTML que você escreveu à mão; ordenar
  por data exige mexer no código.
- O campo `content` do `Post` é um `<textarea>` cru — o autor não consegue pôr
  negrito nem imagem.
- Você quer usar React/Vite em uma parte do site, mas não sabe como o Django
  serve o bundle com o hash certo.
- O mesmo card de post está copiado em três templates — mudar um detalhe exige
  editar os três.

Cada uma dessas cinco dores tem uma lib pronta. Vamos por partes.

## Possibilidades

| Lib | Resolve | Instalação |
| --- | --- | --- |
| **django-unfold** | Admin moderno com tema Tailwind | `uv add django-unfold` |
| **django-tables2** | Tabelas HTML declarativas, ordenáveis e paginadas | `uv add django-tables2` |
| **django-tinymce** / **django-ckeditor-5** / **django-summernote** | Editor de texto rico (WYSIWYG) | `uv add django-tinymce` |
| **django-vite** / **django-webpack-loader** | Servir bundles JS/CSS de Vite/webpack no template | `uv add django-vite` |
| **django-cotton** / **django-components** | Componentes de template com slots | `uv add django-cotton` |

### 1. django-unfold — um admin bonito por padrão

O admin do Django é ótimo funcionalmente, mas visualmente é o mesmo desde
sempre. O **django-unfold** é um tema moderno baseado em Tailwind CSS: dark mode,
sidebar organizada, filtros mais agradáveis — tudo sem você reescrever seus
`ModelAdmin`. Em 2026 virou praticamente o default de quem quer entregar um admin
apresentável.

O truque de instalação: o unfold **substitui** o app `django.contrib.admin`, então
ele precisa vir **antes** dele em `INSTALLED_APPS`.

```python
# config/settings.py
INSTALLED_APPS = [
    "unfold",                    # (1)!
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "apps.blog",
]
```

1. `"unfold"` vem **antes** de `"django.contrib.admin"`. Ele sobrescreve os
    templates do admin; se vier depois, o Django acha os templates originais
    primeiro e nada muda.

Agora, em vez de herdar de `admin.ModelAdmin`, você herda de
`unfold.admin.ModelAdmin` — a API é a mesma, só o visual muda:

```python
# apps/blog/admin.py
from django.contrib import admin
from unfold.admin import ModelAdmin

from apps.blog.models import Post


@admin.register(Post)
class PostAdmin(ModelAdmin):
    """Blog post admin, styled with django-unfold."""

    list_display = ("title", "author", "status", "published_at")
    list_filter = ("status", "tags")
    search_fields = ("title", "content")
```

!!! tip "Configuração fica em `UNFOLD` no settings"
    Cores, logo, título do site e itens da sidebar são definidos num dicionário
    `UNFOLD = {...}` no `settings.py`. Você pode trocar a paleta, esconder apps e
    montar um menu lateral próprio sem tocar em template. Veja a
    [referência do admin](../referencia/admin.md) para o básico de `ModelAdmin`.

!!! note "Não é o único"
    Existem `django-jazzmin`, `django-grappelli` e o clássico
    `django-suit`. O unfold é o mais ativo e "Tailwind-nativo" em 2026, mas todos
    seguem a mesma ideia: trocar os templates do admin por outros mais bonitos.

### 2. django-tables2 — tabelas que se organizam sozinhas

Escrever `<table><thead>...<tbody>{% for %}...` na mão é chato e, pior, ordenar
por coluna vira um festival de `if request.GET`. O **django-tables2** deixa você
**declarar** a tabela numa classe (igual a um form ou um serializer) e cuida de
ordenação por clique no cabeçalho, paginação e renderização.

```python
# apps/blog/tables.py
import django_tables2 as tables

from apps.blog.models import Post


class PostTable(tables.Table):
    """Declarative table for listing blog posts."""

    class Meta:
        model = Post
        fields = ("title", "author", "status", "published_at")   # (1)!
        order_by = "-published_at"                                # (2)!
```

1. As colunas que aparecem — na ordem em que você listar.
2. Ordenação inicial (mais recentes primeiro); o usuário pode reordenar clicando
    no cabeçalho.

Na view, você monta a tabela com o queryset e a entrega ao template:

```python
# apps/blog/views.py
from django.views.generic import ListView
from django_tables2 import SingleTableMixin

from apps.blog.models import Post
from apps.blog.tables import PostTable


class PostTableView(SingleTableMixin, ListView):
    """List posts using a django-tables2 table."""

    model = Post
    table_class = PostTable
    template_name = "blog/post_table.html"
    paginate_by = 10        # (1)!
```

1. Paginação de graça — o tables2 respeita o `paginate_by` e desenha os controles
    de página.

```django
{# templates/blog/post_table.html #}
{% load render_table from django_tables2 %}
{% render_table table %}        {# desenha a tabela inteira, com ordenação e paginação #}
```

!!! tip "Combina com o django-filter"
    tables2 mostra e ordena; o [django-filter](django-filter.md) filtra. Juntos
    (`django_tables2.SingleTableMixin` + `django_filters.views.FilterView`, via a
    lib `django-tables2` + `django-filter`) você tem uma listagem completa:
    filtrar, ordenar e paginar, tudo pela URL.

!!! note "Colunas customizadas"
    Você pode declarar colunas explícitas em vez de usar `Meta.fields`:
    `title = tables.Column(verbose_name="Título")`,
    `tags = tables.ManyToManyColumn()`, ou uma
    `tables.TemplateColumn("{{ record.title|upper }}")` para HTML sob medida.

### 3. Editores WYSIWYG — texto rico para quem escreve

WYSIWYG = *What You See Is What You Get*. Em vez de um `<textarea>` onde o autor
digita HTML na mão, ele ganha uma barra de ferramentas (negrito, listas, links,
imagens) e vê o resultado enquanto escreve. Existem três opções populares — todas
funcionam trocando o widget de um campo `TextField`.

| Lib | Editor por trás | Nota |
| --- | --- | --- |
| **django-tinymce** | TinyMCE | Maduro, muitos plugins |
| **django-ckeditor-5** | CKEditor 5 | Moderno; o antigo `django-ckeditor` (CKEditor 4) está descontinuado — use o `-5` |
| **django-summernote** | Summernote | Leve, baseado em Bootstrap |

Exemplo com `django-tinymce`, que troca o campo por um editor rico:

```python
# config/settings.py
INSTALLED_APPS = ["tinymce", ...]
```

```python
# apps/blog/models.py
from django.db import models
from tinymce.models import HTMLField


class Post(models.Model):
    """A blog post whose body is edited with a rich-text editor."""

    title = models.CharField(max_length=200)
    content = HTMLField()       # (1)!

    def __str__(self) -> str:
        """Return the post title."""
        return self.title
```

1. `HTMLField` é um `TextField` que, no admin e em forms, aparece como o editor
    TinyMCE em vez de um `<textarea>` cru.

Se quiser o editor só no admin sem trocar o campo do modelo, use um widget no
form do admin:

```python
# apps/blog/admin.py
from django import forms
from django.contrib import admin
from tinymce.widgets import TinyMCE

from apps.blog.models import Post


class PostAdminForm(forms.ModelForm):
    """Admin form that renders the content field with TinyMCE."""

    class Meta:
        model = Post
        fields = "__all__"
        widgets = {"content": TinyMCE()}


@admin.register(Post)
class PostAdmin(admin.ModelAdmin):
    """Post admin using a rich-text editor for the body."""

    form = PostAdminForm
```

!!! danger "HTML de usuário é perigoso — sanitize na saída"
    Um editor rico grava **HTML** no banco. Se você renderizar esse HTML com
    `{{ post.content|safe }}` sem limpar, abre a porta para XSS (um autor
    malicioso injeta `<script>`). Sanitize com uma lib como `nh3` (binding do
    `ammonia`) ou `bleach` antes de salvar/exibir, e restrinja as tags permitidas
    na configuração do editor. Nunca confie no que veio do editor.

!!! warning "Uploads de imagem precisam de config"
    Colar/enviar imagens pelo editor grava arquivos no seu `MEDIA_ROOT` — só
    funciona com `MEDIA_URL`/`MEDIA_ROOT` configurados e um handler de upload
    (o `django-ckeditor-5` e o `django-tinymce` têm views prontas para isso).
    Veja [organizando assets](../referencia/organizando-assets.md).

### 4. django-vite / django-webpack-loader — ponte para o frontend moderno

Quando parte do site usa **React, Vue ou Svelte** compilados por **Vite** (ou
webpack), o navegador não carrega seu `.jsx` — ele carrega um **bundle** com nome
tipo `main.a3f9c2.js` (o hash muda a cada build, para furar cache). O problema: no
template Django você não sabe qual é o hash atual. Essas libs leem o
**manifest** gerado pelo bundler e resolvem o nome certo para você.

```python
# config/settings.py
INSTALLED_APPS = ["django_vite", ...]

DJANGO_VITE = {
    "default": {
        "dev_mode": DEBUG,          # (1)!
        "manifest_path": BASE_DIR / "assets" / "dist" / ".vite" / "manifest.json",
    }
}
```

1. Em desenvolvimento (`dev_mode=True`), o Django aponta para o dev server do
    Vite com hot-reload. Em produção, ele lê o `manifest.json` e serve os
    arquivos já compilados com hash.

```django
{# templates/base.html #}
{% load django_vite %}
<!doctype html>
<html>
  <head>
    {% vite_hmr_client %}                       {# só faz algo em dev_mode #}
    {% vite_asset "src/main.tsx" %}             {# resolve para o bundle com hash #}
  </head>
  <body>
    <div id="app"></div>
  </body>
</html>
```

!!! info "Vite ou webpack?"
    `django-vite` é para projetos com **Vite** (o padrão moderno de 2026).
    `django-webpack-loader` é o equivalente clássico para **webpack** e continua
    válido em bases antigas. A ideia é idêntica: casar o nome com hash do bundle
    com a tag do template. Para o panorama de assets estáticos no Django, veja
    [organizando assets](../referencia/organizando-assets.md).

### 5. django-cotton / django-components — componentes de template

O card de post aparece na listagem, na busca e na página do autor. Com
`{% include %}` você reaproveita o HTML, mas não consegue passar **conteúdo**
para dentro dele (um rodapé diferente em cada lugar, por exemplo). É aí que
entram os **componentes**: pedaços de HTML com **entradas** (atributos) e
**buracos** (*slots*) que quem usa preenche — a mesma ideia do React e do Vue, só
que renderizada no servidor.

!!! tip "Comece pelo que o Django já tem"
    Para um fragmento usado em **um** template, use
    [template partials](../referencia/template-partials.md). Para HTML repetido
    sem conteúdo variável, `{% include "x.html" with a=b only %}` basta. Instale
    uma lib quando sentir falta de slots.

#### django-cotton — componentes com cara de HTML

```bash
uv add django-cotton
```

```python
# config/settings.py
INSTALLED_APPS = [
    "django_cotton",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "apps.blog",
]
```

É só isso: ao iniciar, o app configura sozinho o *loader* e as tags em
`TEMPLATES`, mesmo com `"APP_DIRS": True`.

Um componente é um arquivo dentro de `templates/cotton/`:

```django
{# templates/cotton/post_card.html #}
<c-vars post :compact="False" />
<article {{ attrs }}>
  <h2><a href="{{ post.get_absolute_url }}">{{ post.title }}</a></h2>
  <p class="muted">by {{ post.author }} · {{ post.published_at|date:"d M Y" }}</p>
  {% if not compact %}<p>{{ post.body|truncatewords:30 }}</p>{% endif %}
  {{ slot }}
  {% if footer %}<footer>{{ footer }}</footer>{% endif %}
</article>
```

- **`<c-vars>`** declara as entradas do componente e seus valores padrão. O que
  está ali **não** vai para `{{ attrs }}`.
- **`{{ attrs }}`** recebe todos os outros atributos (`class`, `id`, `hx-get`...).
- **`{{ slot }}`** é o conteúdo entre as tags; **`{{ footer }}`** é um slot
  **nomeado**.

Para usar, o arquivo `post_card.html` vira a tag `<c-post-card>`:

```django
{# apps/blog/templates/blog/post_list.html #}
{% for post in posts %}
  <c-post-card :post="post" class="card" id="post-{{ post.pk }}">
    <c-slot name="footer">
      <a href="{{ post.get_absolute_url }}">Read more</a>
    </c-slot>
  </c-post-card>
{% endfor %}
```

!!! warning "Sem os dois-pontos, tudo é texto"
    `:post="post"` passa o **objeto**; `post="post"` passa a palavra `"post"`. A
    pegadinha clássica é `compact="False"`: vira a string `"False"`, que é
    **verdadeira** no `{% if %}`. Para booleanos, escreva `:compact="False"`, ou só
    `compact` quando quiser `True`.

#### django-components — componentes com classe Python

Aqui o componente é uma **pasta** com Python, HTML, CSS e JS juntos. Vale a pena
quando ele precisa de lógica própria e de entradas tipadas.

!!! danger "Projeto novo? Leia isto antes"
    O README do django-components (1.0.0, dezembro de 2026) avisa que o
    desenvolvimento **mudou para o [Citry](https://citry.dev/)**: recursos novos
    vão para lá, e o django-components segue recebendo **correções de segurança**
    e compatibilidade com as versões suportadas do Django. Em base que já o usa,
    siga tranquilo; em projeto novo, prefira o django-cotton ou avalie o Citry.

```bash
uv add django-components
```

A configuração é manual. Repare que `"APP_DIRS": True` **sai**: o Django não
aceita `APP_DIRS` junto com `loaders`.

```python
# config/settings.py
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

INSTALLED_APPS = [
    "django_components",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "apps.blog",
]

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "OPTIONS": {
            "builtins": ["django_components.templatetags.component_tags"],
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
            "loaders": [
                (
                    "django.template.loaders.cached.Loader",
                    [
                        "django.template.loaders.filesystem.Loader",
                        "django.template.loaders.app_directories.Loader",
                        "django_components.template_loader.Loader",
                    ],
                ),
            ],
        },
    },
]

STATICFILES_FINDERS = [
    "django.contrib.staticfiles.finders.FileSystemFinder",
    "django.contrib.staticfiles.finders.AppDirectoriesFinder",
    "django_components.finders.ComponentsFileSystemFinder",
]
```

```python
# config/urls.py
from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", include("django_components.urls")),
    path("", include("apps.blog.urls", namespace="blog")),
]
```

O componente mora em `components/`, na raiz do projeto, e é descoberto sozinho:

```python
# components/post_card/post_card.py
from typing import Any

from django_components import Component, register

from apps.blog.models import Post


@register("post_card")
class PostCard(Component):
    """Card that summarises one blog post."""

    template_file = "post_card.html"
    css_file = "post_card.css"

    class Kwargs:
        """Inputs accepted by the component."""

        post: Post
        compact: bool = False

    def get_template_data(
        self, args: Any, kwargs: Kwargs, slots: Any, context: Any
    ) -> dict[str, Any]:
        """Return the variables visible inside ``post_card.html``."""
        return {"post": kwargs.post, "show_body": not kwargs.compact}
```

```django
{# components/post_card/post_card.html #}
<article class="post-card">
  <h2><a href="{{ post.get_absolute_url }}">{{ post.title }}</a></h2>
  <p class="muted">by {{ post.author }} · {{ post.published_at|date:"d M Y" }}</p>
  {% if show_body %}<p>{{ post.body|truncatewords:30 }}</p>{% endif %}
  {% slot "footer" / %}
</article>
```

```css
/* components/post_card/post_card.css */
.post-card { border-left: 4px solid teal; padding-left: 1rem; }
```

E o uso no template:

```django
{# apps/blog/templates/blog/post_list.html #}
{% for post in posts %}
  {% component "post_card" post=post %}
    {% fill "footer" %}<a href="{{ post.get_absolute_url }}">Read more</a>{% endfill %}
  {% endcomponent %}
{% endfor %}
```

O CSS do componente entra na página automaticamente, e só quando o componente
aparece nela.

#### Qual escolher?

| | `{% include %}` / partials | django-cotton | django-components |
| --- | --- | --- | --- |
| Instalação | Nenhuma | Uma linha | `TEMPLATES`, finders e URLs |
| Sintaxe | Tags do Django | HTML (`<c-post-card>`) | Tags do Django |
| Slots | Não | Sim | Sim |
| Lógica em Python | Não | Não | Sim, com entradas declaradas |
| CSS/JS por componente | Não | Não | Sim |
| Situação em 2026 | Nativo | Ativo | Só manutenção (sucessor: Citry) |

```mermaid
flowchart LR
    A[Você tem...] --> B{O que dói?}
    B -->|Admin feio| C[django-unfold]
    B -->|Tabela na mão| D[django-tables2]
    B -->|Textarea cru| E[WYSIWYG:<br/>tinymce / ckeditor-5 / summernote]
    B -->|Bundle JS/CSS| F[django-vite /<br/>django-webpack-loader]
    B -->|HTML repetido| G[django-cotton]
```

!!! quote "📖 Na documentação oficial"
    - [django-unfold](https://github.com/unfoldadmin/django-unfold)
    - [django-tables2](https://django-tables2.readthedocs.io/)
    - [django-cotton](https://django-cotton.com/)
    - [django-components](https://github.com/django-components/django-components)

## Recap

- **django-unfold**: tema Tailwind moderno para o admin. Ponha `"unfold"` **antes**
  de `"django.contrib.admin"` e herde de `unfold.admin.ModelAdmin` — a API do
  `ModelAdmin` é a mesma, só o visual muda.
- **django-tables2**: você **declara** a tabela numa classe (`Meta.model` +
  `fields`) e ganha ordenação por cabeçalho e paginação de graça; combina com o
  django-filter para listagens completas.
- **WYSIWYG**: `django-tinymce`, `django-ckeditor-5` (use o `-5`, não o antigo
  CKEditor 4) ou `django-summernote` trocam o `<textarea>` por um editor rico.
  **Sanitize** o HTML gerado antes de renderizar com `|safe` — senão é XSS.
- **django-vite / django-webpack-loader**: fazem a ponte entre o Django e um
  frontend Vite/webpack, resolvendo o nome do bundle com hash via `manifest.json`.
- **django-cotton**: um arquivo em `templates/cotton/` vira uma tag `<c-...>` com
  atributos e slots. Lembre dos dois-pontos (`:post="post"`) para passar objetos e
  booleanos.
- **django-components**: componente com classe Python, CSS e JS próprios, mas em
  modo manutenção — o desenvolvimento seguiu no Citry.
