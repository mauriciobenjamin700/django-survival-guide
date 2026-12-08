# Stack de produção: libs que andam juntas

As outras páginas desta seção apresentam **uma** biblioteca por vez. Esta faz o
caminho inverso: parte de um **monólito Django grande em produção** (cerca de
cem apps, API REST, tarefas em background, tempo real, crawlers, geração de
documentos) e separa, de tudo que ele instala, as bibliotecas que **valem a pena
repetir** num projeto novo — e as que ficaram de fora, com o motivo.

O foco não é cada lib isolada, é **quais combinam entre si**: escolher uma
geralmente puxa as outras do mesmo grupo.

!!! quote "Pensa como criança 🧒"
    Montar um projeto é como montar uma **mochila de acampamento**. Não adianta
    levar a barraca sem as estacas, nem a lanterna sem pilha. Esta página é a
    **lista de quem já acampou muitas vezes**: o que sempre vai junto na mochila,
    e o que pesou e nunca foi usado.

## Caso de uso

Você vai começar um sistema que, em poucos meses, terá:

- uma **API** consumida por um front React e por integrações;
- **login** que precisa resistir a ataque de senha e exigir 2FA de alguns perfis;
- **histórico** de quem mudou o quê, com desfazer pelo admin;
- **relatórios** em Excel e PDF, alguns com assinatura digital;
- **tarefas** agendadas e em background, e notificações em tempo real;
- dados **brasileiros** (CPF, CNPJ, CEP, telefone, feriados).

A pergunta é: o que instalar, e o que costuma andar em conjunto?

## Possibilidades

O mapa abaixo agrupa as libs por **camada**. Cada grupo é uma combinação que
funciona junta; as setas mostram quem depende de quem.

```mermaid
flowchart LR
    subgraph API
        DRF[djangorestframework] --> JWT[simplejwt]
        DRF --> FIL[django-filter]
        DRF --> SPEC[drf-spectacular]
        DRF --> NEST[drf-nested-routers]
    end
    subgraph Segurança
        AXES[django-axes]
        OTP[django-otp] --> TFA[django-two-factor-auth]
        CORS[django-cors-headers]
    end
    subgraph Background
        CEL[celery] --> BEAT[django-celery-beat]
        CEL --> FLOW[flower]
        CH[channels] --> CHR[channels-redis]
        CH --> DAPH[daphne]
    end
    subgraph Dados
        REV[django-reversion]
        DIRTY[django-dirtyfields]
        IE[django-import-export]
    end
    REDIS[(Redis)] --- CHR
    REDIS --- CEL
    REDIS --- DR[django-redis]
```

### 1. API: DRF e a sua turma

O [DRF](../advanced/drf.md) quase nunca vai sozinho. Estas libs são o
"kit padrão" que aparece em praticamente todo projeto com API:

| Lib | Papel no kit | Onde aprofundar |
| --- | --- | --- |
| `djangorestframework` | Serializers, viewsets, permissões | [API REST com DRF](../advanced/drf.md) |
| `djangorestframework-simplejwt` | Login por token para SPA/mobile | [Afins](afins.md) |
| `django-filter` | `?status=ativo&criado__gte=...` sem código | [django-filter](django-filter.md) |
| `drf-spectacular` | OpenAPI 3 + Swagger gerados do código | [Afins](afins.md) |
| `drf-nested-routers` | URLs como `/posts/1/comments/` | [DRF a fundo](../advanced/drf-advanced.md) |
| `rest-framework-generic-relations` | Serializar `GenericForeignKey` | [Content types](../referencia/contenttypes.md) |

O ponto de encontro é o `REST_FRAMEWORK` do settings — as libs se plugam ali:

```python
# config/settings.py
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": (
        "rest_framework_simplejwt.authentication.JWTAuthentication",
        "rest_framework.authentication.SessionAuthentication",
    ),
    "DEFAULT_PERMISSION_CLASSES": ("rest_framework.permissions.IsAuthenticated",),
    "DEFAULT_FILTER_BACKENDS": (
        "django_filters.rest_framework.DjangoFilterBackend",
        "rest_framework.filters.SearchFilter",
        "rest_framework.filters.OrderingFilter",
    ),
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 50,
}
```

!!! tip "Sessão **e** JWT ao mesmo tempo"
    Manter `SessionAuthentication` junto do JWT deixa o admin e a API navegável
    do DRF funcionando com o login normal, enquanto o front e as integrações usam
    token. As duas convivem sem conflito.

### 2. Segurança do login: axes + 2FA + CORS

Três libs que resolvem ameaças **diferentes** e por isso combinam bem:

- **`django-axes`** bloqueia quem erra a senha muitas vezes (força bruta).
- **`django-otp` + `django-two-factor-auth`** pedem um segundo fator (app TOTP,
  códigos de backup). O `django-otp` é o motor; o `two-factor-auth` entrega as
  telas prontas de cadastro e login.
- **`django-cors-headers`** libera só as origens do seu front (ver
  [Afins](afins.md)).

```bash
uv add "django-axes[ipware]" django-otp django-two-factor-auth django-cors-headers
```

```python
# config/settings.py
INSTALLED_APPS = [
    # ...
    "django_otp",
    "django_otp.plugins.otp_static",
    "django_otp.plugins.otp_totp",
    "two_factor",
    "corsheaders",
    "axes",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django_otp.middleware.OTPMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "axes.middleware.AxesMiddleware",
]

AUTHENTICATION_BACKENDS = [
    "axes.backends.AxesStandaloneBackend",
    "django.contrib.auth.backends.ModelBackend",
]

AXES_FAILURE_LIMIT = 5
AXES_COOLOFF_TIME = 1
LOGIN_URL = "two_factor:login"
```

!!! warning "A ordem importa"
    `OTPMiddleware` vem **depois** de `AuthenticationMiddleware` (ele precisa do
    `request.user`), e o `AxesMiddleware` fica **no fim** da lista. O backend do
    axes vem **primeiro** em `AUTHENTICATION_BACKENDS`, para barrar a tentativa
    antes de checar a senha.

!!! note "Login por link mágico: `django-sesame`"
    Quando um usuário externo precisa abrir **uma** página sem senha (aprovar um
    documento, ver um relatório), o `django-sesame` gera um link com token
    assinado e com validade. É um complemento ao 2FA, não um substituto: use
    em páginas de escopo pequeno.

### 3. Background e tempo real: Celery + Channels sobre Redis

Celery e Channels resolvem problemas diferentes (tarefa fora do request ×
conexão aberta com o navegador), mas costumam **dividir o mesmo Redis**:

| Lib | Papel | Onde aprofundar |
| --- | --- | --- |
| `celery` | Executa tarefas fora do request | [Celery](celery.md) |
| `django-celery-beat` | Agenda tarefas pelo admin (cron no banco) | [Celery](celery.md) |
| `flower` | Painel web das filas e workers | [Contêineres](containers.md) |
| `channels` + `channels-redis` | WebSocket e grupos via Redis | [Channels](channels.md) |
| `daphne` | Servidor ASGI do Channels | [Channels](channels.md) |
| `django-redis` | Backend de cache no mesmo Redis | [Cache](../referencia/cache.md) |

```python
# config/settings.py
REDIS_URL = "redis://localhost:6379"

CELERY_BROKER_URL = f"{REDIS_URL}/0"

CACHES = {
    "default": {
        "BACKEND": "django_redis.cache.RedisCache",
        "LOCATION": f"{REDIS_URL}/1",
    }
}

CHANNEL_LAYERS = {
    "default": {
        "BACKEND": "channels_redis.core.RedisChannelLayer",
        "CONFIG": {"hosts": [f"{REDIS_URL}/2"]},
    }
}
```

!!! tip "Um banco Redis por função"
    Usar `/0`, `/1`, `/2` separa fila, cache e channel layer. Assim um
    `cache.clear()` não apaga as tarefas pendentes do Celery.

### 4. Dados e auditoria: reversion + dirtyfields + import-export

| Lib | Papel | Onde aprofundar |
| --- | --- | --- |
| `django-reversion` | Versões do registro, com "recuperar" no admin | [Libs de dados](data-libs.md) |
| `django-dirtyfields` | Saber **quais campos** mudaram antes do `save()` | abaixo |
| `django-import-export` | Planilha ↔ model pelo admin | [Libs de dados](data-libs.md) |
| `django-taggit` | Tags livres | [Libs de dados](data-libs.md) |

O `django-dirtyfields` é a peça pequena que falta entre os outros: o reversion
guarda **a versão inteira**, mas muitas regras de negócio só querem saber se
**um campo específico** mudou.

```python
# apps/blog/models.py
from dirtyfields import DirtyFieldsMixin
from django.db import models


class Post(DirtyFieldsMixin, models.Model):
    """A blog post that notices when its status changes."""

    title = models.CharField(max_length=200)
    status = models.CharField(max_length=20, default="draft")

    def save(self, *args: object, **kwargs: object) -> None:
        """Save the post and react only to a real status change.

        Args:
            *args: Positional arguments forwarded to ``Model.save``.
            **kwargs: Keyword arguments forwarded to ``Model.save``.
        """
        status_changed = "status" in self.get_dirty_fields()
        super().save(*args, **kwargs)
        if status_changed and self.status == "published":
            print(f"Post {self.pk} publicado")
```

### 5. Admin turbinado: autocomplete e ordenação

Em projeto com dezenas de models, o admin vira a ferramenta de trabalho do time
interno. Três libs resolvem os incômodos mais comuns:

- **`django-autocomplete-light`** (`dal`): campo de busca com Select2 para
  `ForeignKey` com milhares de linhas, em forms do admin **e** do site.
- **`django-admin-autocomplete-filter`**: o mesmo autocomplete, mas no
  **filtro lateral** do admin (o `list_filter` padrão lista tudo e trava).
  A última versão é de 2021 e quebra no Django 6.1; a
  [receita](../receitas/admin.md#3-django-admin-autocomplete-filter-filtro-lateral-com-busca)
  traz o ajuste.
- **`django-admin-sortable2`**: arrastar e soltar para ordenar registros.

```python
# config/settings.py
INSTALLED_APPS = [
    "dal",
    "dal_select2",
    "django.contrib.admin",
    # ...
    "adminsortable2",
    "admin_auto_filters",
]
```

!!! warning "`dal` vem antes do admin"
    `dal` e `dal_select2` precisam ficar **antes** de `django.contrib.admin`,
    senão os templates do admin sobrescrevem os widgets dele.

!!! note "Precisa mesmo do `dal`?"
    O admin já tem `autocomplete_fields` nativo, que basta para a maioria dos
    casos dentro do admin. Instale o `dal` quando precisar de autocomplete
    **fora** do admin ou com filtros dependentes (o campo B filtra pelo valor do
    campo A).

### 6. Documentos: planilhas e PDFs

O erro clássico é instalar uma lib por tarefa e acabar com seis libs de PDF. Um
conjunto enxuto cobre quase tudo:

| Tarefa | Lib | Por quê |
| --- | --- | --- |
| Ler e transformar dados tabulares | `pandas` | Para análise, não para gerar o arquivo final |
| Ler **e** editar `.xlsx` | `openpyxl` | Abre arquivos existentes |
| Gerar `.xlsx` grande e formatado | `xlsxwriter` | Mais rápido, só escrita |
| HTML + CSS → PDF | `weasyprint` | Reaproveita templates Django ([guia](../referencia/file-generation.md)) |
| PDF desenhado em código | `reportlab` | Etiquetas, boletos, layout absoluto |
| Juntar, cortar, ler PDF | `pypdf` | Sucessor oficial do PyPDF2 |
| Extrair texto com posição | `pdfminer.six` | Quando o `pypdf` não basta |
| Assinar PDF digitalmente | `pyhanko` | Assinatura PAdES com certificado |
| Preencher modelo `.docx` | `docxtpl` | Jinja dentro do Word |

!!! tip "Gere em task, não no request"
    Planilha e PDF grandes vão para uma [task do Celery](celery.md), que salva o
    arquivo no [storage](../referencia/storages.md) e avisa o usuário. Assim o
    request não estoura o timeout.

### 7. Brasil: documentos, telefone e texto

- **`django-localflavor`**: campos e validadores de CPF, CNPJ, CEP e UF
  (`localflavor.br`).
- **`django-phonenumber-field`**: telefone validado e normalizado em E.164
  ([Libs de dados](data-libs.md)).
- **`python-dateutil`**: `relativedelta` para "daqui a 3 meses" e parse de
  datas soltas.

```python
# apps/customers/models.py
from django.db import models
from localflavor.br.models import BRCPFField, BRPostalCodeField, BRStateField


class Customer(models.Model):
    """A Brazilian customer with validated document and address fields."""

    name = models.CharField(max_length=200)
    cpf = BRCPFField(unique=True)
    postal_code = BRPostalCodeField()
    state = BRStateField()
```

### 8. Integrações externas

- **`requests`** (ou `httpx`, se precisar de async) e **`tenacity`** para
  repetir com backoff — ver [APIs externas](../referencia/external-apis.md).
- **`zeep`**: cliente SOAP. Muito órgão público e banco ainda expõe só WSDL.
- **`boto3`** + **`django-storages`**: arquivos no S3 ([Storages](../referencia/storages.md)).
- **`python-magic`**: descobre o tipo real do arquivo pelo **conteúdo**, não pela
  extensão. Essencial para validar upload ([Validators](../referencia/validators.md)).

### 9. Feature flags: `django-waffle`

Liga e desliga funcionalidades sem deploy, por usuário, grupo ou porcentagem.
Detalhado em [Padrões do mundo real](../referencia/real-world-patterns.md).

### 10. Desenvolvimento e testes

| Lib | Papel | Onde aprofundar |
| --- | --- | --- |
| `pytest` + `pytest-django` | Runner de testes | [Testes](../advanced/testing.md) |
| `pytest-xdist` | Roda a suíte em paralelo (`-n auto`) | [Testes avançados](../advanced/testing-advanced.md) |
| `pytest-mock` | Fixture `mocker` | [Testes avançados](../advanced/testing-advanced.md) |
| `model_bakery` + `faker` | Fábrica de objetos e dados falsos | [Testes avançados](../advanced/testing-advanced.md) |
| `time-machine` (ou `freezegun`) | Congela o relógio | [Testes avançados](../advanced/testing-advanced.md) |
| `responses` | Mock de HTTP do `requests` | [Testes avançados](../advanced/testing-advanced.md) |
| `django-debug-toolbar` | SQL por página | [Afins](afins.md) |
| `django-silk` | Profiling de request | [Observabilidade](../referencia/observability.md) |
| `pyinstrument` | Profiler de função, saída legível | [Performance](../referencia/performance.md) |
| `django-extensions` | `shell_plus`, `show_urls` | [Afins](afins.md) |
| `pipdeptree` | Mostra **quem puxou** cada dependência | abaixo |

```bash
uv add --group dev pytest pytest-django pytest-xdist pytest-mock \
    model-bakery faker freezegun responses django-debug-toolbar pipdeptree
uv run pipdeptree --reverse --packages chardet
```

O `pipdeptree --reverse` responde "por que esta lib está instalada?" — útil para
decidir se dá para remover algo.

### 11. IA

- **`openai`** e **`anthropic`**: SDKs oficiais dos modelos.
- **`mcp`**: SDK do Model Context Protocol, para expor dados e ações do sistema
  como ferramentas que um agente pode chamar.

Chamadas a modelo são I/O lento: rode em [task](celery.md) ou em view
[async](../advanced/sync-vs-async.md), nunca bloqueando um worker síncrono.

## Use o nativo primeiro

Cada versão do Django absorve o que antes exigia uma lib. Antes de instalar,
confira se o seu Django já faz:

| Antes (lib) | Hoje (nativo) | Desde |
| --- | --- | --- |
| `django-redis` | `django.core.cache.backends.redis.RedisCache` | Django 4.0 |
| `DEFAULT_FILE_STORAGE` + `STATICFILES_STORAGE` | `STORAGES` (um dicionário, vários backends) | Django 4.2 |
| `django-csp` | `ContentSecurityPolicyMiddleware` + `SECURE_CSP` | Django 6.0 |
| `pytz` | `zoneinfo` da stdlib | Django 4.0 |
| `dal` (dentro do admin) | `autocomplete_fields` | Django 2.0 |
| `django-celery-beat` (agenda fixa) | `CELERY_BEAT_SCHEDULE` no settings | Celery |

```python
# config/settings.py
from celery.schedules import crontab
from django.utils.csp import CSP

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": "redis://localhost:6379/1",
    }
}

STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"
    },
}

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "django.middleware.csp.ContentSecurityPolicyMiddleware",
]

SECURE_CSP = {
    "default-src": [CSP.SELF],
    "script-src": [CSP.SELF, CSP.NONCE],
    "img-src": [CSP.SELF, "data:"],
}

PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher",
]

CELERY_BEAT_SCHEDULE = {
    "archive-old-projects": {
        "task": "apps.projects.tasks.archive_old_projects",
        "schedule": crontab(hour=3, minute=0),
    }
}
```

O que cada bloco faz:

- **`RedisCache`** precisa só do pacote `redis`. O `django-redis` ainda faz
  mais (compressão, `delete_pattern`), mas você só precisa dele quando usa
  esses extras.
- **`STORAGES`** troca o storage de uploads e de estáticos no mesmo lugar. O
  [WhiteNoise](../referencia/static-media.md) serve os estáticos sem nginx.
- **`SECURE_CSP`** manda o header `Content-Security-Policy`, que bloqueia script
  injetado. Com `CSP.NONCE`, cada `<script>` seu leva `nonce="{{ csp_nonce }}"`
  (ative o context processor `django.template.context_processors.csp`). Comece
  com `SECURE_CSP_REPORT_ONLY` para ver o que quebraria antes de bloquear.
- **`Argon2PasswordHasher`** em primeiro: senhas novas usam Argon2 (instale com
  `uv add "django[argon2]"`). Os hashers seguintes continuam validando as senhas
  antigas, e o Django as regrava em Argon2 no próximo login.
- **`CELERY_BEAT_SCHEDULE`**: agenda fixa, versionada no git e revisada em PR.

!!! tip "Beat no código ou no banco?"
    `CELERY_BEAT_SCHEDULE` basta quando a agenda muda junto com o código. Use o
    `django-celery-beat` quando alguém **sem deploy** precisa mudar horário ou
    pausar uma tarefa pelo admin.

!!! note "Tarefas nativas no Django 6.0"
    O Django 6.0 trouxe o framework `django.tasks` (decorator `@task` e
    `enqueue()`). Os backends embutidos só servem para dev e teste; para rodar em
    produção ainda é preciso um backend externo. Para fila séria, o
    [Celery](celery.md) continua sendo a escolha.

## O que ficou de fora (e por quê)

O mesmo projeto também instala libs que **não** valem repetir. Cada linha é uma
lição de manutenção:

| Lib | Problema | Use no lugar |
| --- | --- | --- |
| `PyPDF2` | Descontinuada, virou `pypdf` | `pypdf` |
| `pdfkit` | Depende do `wkhtmltopdf`, projeto arquivado | `weasyprint` |
| `xhtml2pdf`, `fpdf` (1.x) | Redundantes com WeasyPrint/ReportLab; `fpdf` 1.x parado | `weasyprint` ou `reportlab` |
| `xlrd` 1.x | Versões novas só leem `.xls` antigo | `openpyxl` |
| `pyexcelerate` | Terceira lib de escrita de Excel | `xlsxwriter` |
| `bs4` (pacote `0.0.1`) | Pacote vazio que só puxa outro | `beautifulsoup4` direto |
| `bleach` | Descontinuada pela Mozilla em 2023 | `nh3` |
| `pytz` | Django 4+ usa `zoneinfo` da stdlib | `zoneinfo` |
| `django-mptt` | Sem manutenção ativa | `django-treebeard` ([Libs de dados](data-libs.md)) |
| `unicodecsv` | Feita para Python 2 | módulo `csv` da stdlib |
| `undetected-chromedriver`, `2captcha` | Contornar proteção de site: frágil e arriscado legalmente | API oficial ou acordo com o site |
| `plotly`, `seaborn`, `networkx`… | Instaladas e quase sem uso | remover |
| `react-bootstrap` **e** `reactstrap` | Duas libs de UI para o mesmo papel | escolher uma |

!!! danger "O custo escondido do pin velho"
    Libs paradas obrigam a travar **outras** em versões antigas. No projeto de
    origem, o `scrapy` antigo segurava `twisted` e `w3lib`, e o `requests` 2.31
    segurava o `chardet`. Cada pin desses é uma atualização de segurança que
    fica para depois.

!!! warning "Confira a licença"
    `unidecode` é **GPL**. Se o seu produto é fechado e distribuído, prefira
    `anyascii` ou `text-unidecode`, ou valide com o jurídico antes.

## Recap

- Libs **andam em grupo**: DRF puxa simplejwt, filter e spectacular; Celery e
  Channels dividem o Redis com o cache.
- Segurança do login é **em camadas**: axes (força bruta) + OTP/2FA + CORS, com
  atenção à ordem do middleware.
- `django-dirtyfields` completa o `reversion` quando a regra depende de **um**
  campo; `dal` e `admin-sortable2` deixam o admin usável em escala.
- Documentos: um conjunto enxuto (`openpyxl`, `xlsxwriter`, `weasyprint`,
  `reportlab`, `pypdf`, `pyhanko`) cobre quase tudo.
- **Use o nativo primeiro**: cache Redis, `STORAGES`, CSP, Argon2 e beat no
  settings dispensam lib.
- O que ficou de fora ensina tanto quanto o que entrou: lib parada vira pin
  velho, e pin velho vira dívida de segurança.

Para o passo a passo de cada lib, com exemplo completo e link para a
documentação oficial, veja as **[Receitas](../receitas/index.md)**.

Voltar ao [mapa do ecossistema](index.md).
