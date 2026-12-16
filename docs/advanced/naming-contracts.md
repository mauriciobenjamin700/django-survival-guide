# Nomes que são contratos

!!! quote "Pensa como criança 🧒"
    Você trocou o nome do seu cachorro de "Rex" para "Thor". Dentro de casa,
    todo mundo aprende em um dia. Mas a plaquinha na coleira ainda diz "Rex", o
    veterinário tem a ficha como "Rex" e o vizinho que cuida dele nas férias vai
    gritar "Rex!" no parque. Renomear não é só trocar a palavra na sua cabeça:
    é avisar **todo mundo que já chama o cachorro pelo nome antigo** — ou
    ensinar o cachorro a atender pelos dois por um tempo.

Renomear código parece seguro: o editor troca tudo, os testes passam, o
`import-linter` fica verde. O problema é que alguns nomes **não são lidos só
pelo seu código**. Eles são lidos pela fila do Celery, pelo Redis, pelo `.env`
do servidor, pelo painel do parceiro de pagamentos, pelo cron de alguém, pelo
frontend que foi publicado ontem. Esses nomes são **contratos**, e um contrato
não se muda com localizar-e-substituir.

Esta página nasceu de uma tradução grande — um projeto Django + DRF + Celery +
Redis + Postgres, com um cliente React gerado do OpenAPI, renomeado inteiro do
português para o inglês. Ela mostra **o que não renomear às cegas** e **como
renomear com segurança** quando você precisa.

!!! info "E as migrações?"
    Renomear modelo, campo, valor de `choices` ou permissão mexe no banco e tem
    uma receita própria: veja [Renomeações seguras](safe-renames.md). Aqui o
    assunto é tudo o que **não** é migração.

## Caso de uso

Sua loja está no ar. O app de pagamentos tem um gateway configurado por
`.env`, uma task do Celery que consulta pagamentos pendentes a cada minuto, um
comando `importar_produtos` que roda no cron toda madrugada e um endpoint de
callback cadastrado no painel do agregador de pagamentos. Você decide que todo
o código passa a ser em inglês.

O PR fica lindo. Você faz o deploy e, nos minutos seguintes:

- o worker loga `Received unregistered task of type 'apps.payments.tasks.consultar_pendentes'`
  e descarta as mensagens que já estavam na fila;
- o `.env` de produção ainda diz `PAYMENTS_GATEWAY=apps.payments.gateways.cartao.GatewayCartao`
  e o processo não sobe;
- o Redis devolve um `AttributeError` em vez de "não encontrado", porque o
  objeto guardado ali era um pickle de uma classe que não existe mais;
- o cron das 3h falha com `Unknown command: 'importar_produtos'` e ninguém vê;
- o agregador chama `/pagamentos/retorno/`, que agora é 404, e os pagamentos
  ficam pendentes para sempre.

Nada disso aparece nos testes, porque todos eles rodam com o código novo dos
dois lados. A regra para não cair nisso cabe numa frase:

> **Se um nome é lido por algo que não sobe no mesmo deploy que você, ele é um
> contrato.** Ou ele fica, ou ganha um período de transição em que os dois
> nomes funcionam.

```mermaid
flowchart TD
    A["Quero renomear X"] --> B{"Quem lê X?"}
    B -->|"Só código que sobe<br/>no mesmo deploy"| C["Renomeie à vontade"]
    B -->|"Fila, cache, banco,<br/>.env, cron, parceiro, humano"| D{"Dá para mudar<br/>o leitor junto?"}
    D -->|"Sim (ex.: frontend<br/>no mesmo PR)"| E["Mude os dois no mesmo PR"]
    D -->|"Não"| F["Mantenha o nome<br/>ou aceite os dois por um tempo"]
    F --> G["Registre nas notas de deploy"]
    E --> G
```

## Possibilidades

### 1. O inventário: o que é contrato

Antes de renomear qualquer coisa, faça a lista. Tudo o que está aqui é lido
por alguém que **não** é o seu código recém-publicado:

| Nome | Quem lê | O que acontece se você renomear |
| --- | --- | --- |
| URL de webhook/callback | O parceiro (cadastrada no painel dele) | 404 silencioso; eventos perdidos |
| Nome de cabeçalho HTTP (`X-Signature`) | O parceiro que assina, o nginx | Assinatura nunca confere |
| String de derivação de chave/HMAC | Toda assinatura já emitida | Todo segredo derivado muda |
| Chave de idempotência enviada ao parceiro | O parceiro (deduplica por ela) | Uma retentativa vira **cobrança nova** |
| Prefixo de referência (`PAG-123`) | O parceiro, a conciliação, o extrato | Conciliação não acha nada |
| Nome de variável de ambiente / setting | `.env`, Terraform, CI, painel do PaaS | Valor ignorado ou processo não sobe |
| Caminho pontilhado no `.env` | `import_string` em produção | `ImportError` no boot |
| Nome de task do Celery | Mensagens já na fila | Task não registrada; mensagem perdida |
| Classe guardada como pickle no cache | Entradas já gravadas no Redis | Exceção ao ler, não "miss" |
| Nome de management command | Cron, scripts, README, dedos da equipe | Job noturno falha calado |
| Chave de sessão (`request.session["carrinho"]`) | Sessões já abertas | Todo carrinho esvazia |
| Nome de cookie | Navegadores dos usuários | Preferências/logins somem |
| Caminho do backend de autenticação | Cada sessão aberta (`_auth_user_backend`) | Todo mundo deslogado no deploy |
| `key_salt` de gerador de token | Links de senha/confirmação já enviados | Todo link já enviado deixa de valer |
| Caminho de página citado em e-mail | Caixas de entrada dos usuários | Link de redefinição de senha dá 404 |
| Chave de contador de tentativas | Contadores em curso no cache | Todo bloqueio zera; janela nova para ataque |
| Pasta de `upload_to` já gravada | Regras do nginx, do bucket, backup | Arquivos novos em outro lugar |
| Nome de grupo do Django | O admin (é um dado, não código) | Permissões param de bater |
| Valor gravado que sistema externo lê | BI, relatórios, parceiro | Relatório quebra; veja [migrações](safe-renames.md) |
| Caminho de página pública (`/catalogo`) | Google, favoritos, links em e-mails | 404 para quem já tinha o link |

Alguns desses têm um conserto de uma linha. Uma URL de callback, por exemplo,
pode atender pelos dois caminhos enquanto você troca o cadastro no parceiro:

```python
# apps/payments/urls.py
from django.urls import path

from apps.payments.views import PaymentCallbackView

app_name = "payments"

urlpatterns = [
    path("callback/", PaymentCallbackView.as_view(), name="callback"),
    # Path registered on the aggregator's panel before the rename. It stays until
    # the panel points to the new one; the aggregator keeps calling it meanwhile.
    path("retorno/", PaymentCallbackView.as_view(), name="callback-legacy"),
]
```

Outros **nunca** mudam, porque não existe transição possível. A string que
deriva um segredo é o caso clássico:

```python
# apps/payments/conf.py
import hashlib

from django.conf import settings


def get_callback_secret() -> str:
    """Return the secret that signs payment callbacks.

    Without an explicit setting it is derived from ``SECRET_KEY``. The derivation
    prefix is part of the secret: changing its text changes every signature, so
    it is not translated together with the rest of the code.
    """
    configured: str = getattr(settings, "PAYMENTS_CALLBACK_SECRET", "")
    if configured:
        return configured
    seed: str = f"callback-de-pagamento:{settings.SECRET_KEY}"
    return hashlib.sha256(seed.encode()).hexdigest()
```

!!! danger "Chave de idempotência é dinheiro"
    Se você manda `idempotency_key=f"reembolso-{refund.pk}"` ao parceiro e
    traduz para `f"refund-{refund.pk}"`, a próxima retentativa de um reembolso
    que já passou chega ao parceiro como **um reembolso novo**. Mantenha o
    formato antigo, ou mude só para objetos criados depois do deploy.

!!! tip "Setting renomeado? Leia os dois nomes por um tempo"
    Se o nome da variável de ambiente precisa mudar, leia o novo e caia no
    antigo: `env("PAYMENTS_TIMEOUT", default=env("PAGAMENTOS_TIMEOUT", default=15))`.
    Troque o `.env` de cada ambiente com calma e só então apague o fallback.
    Mais sobre settings por ambiente em [Configuração por ambiente](../referencia/config-ambientes.md).

### 2. Caminhos pontilhados em settings e `.env`

Um padrão comum é escolher a implementação por configuração:

```bash
# .env de produção, escrito antes da tradução
PAYMENTS_GATEWAY=apps.payments.gateways.cartao.GatewayCartao
```

Depois do rename, o módulo `cartao.py` virou `card.py` e a classe virou
`CardGateway`. O `.env` de cada servidor é um contrato que você **não** atualiza
no mesmo instante do deploy. A saída é um mapa de caminhos antigos, resolvido
antes do `import_string`:

```python
# apps/payments/conf.py
from django.conf import settings
from django.utils.module_loading import import_string

from apps.payments.gateways.base import Gateway

DEFAULT_GATEWAY: str = "apps.payments.gateways.fake.FakeGateway"

# Dotted paths written in .env files before the modules got English names. They
# keep working so a deploy does not break a server that still names them.
LEGACY_GATEWAY_PATHS: dict[str, str] = {
    "apps.payments.gateways.falso.GatewayFalso": DEFAULT_GATEWAY,
    "apps.payments.gateways.cartao.GatewayCartao": (
        "apps.payments.gateways.card.CardGateway"
    ),
}


def get_gateway_path() -> str:
    """Return the configured gateway path, translating a legacy one."""
    path: str = getattr(settings, "PAYMENTS_GATEWAY", DEFAULT_GATEWAY)
    return LEGACY_GATEWAY_PATHS.get(path, path)


def get_gateway() -> Gateway:
    """Instantiate the configured gateway."""
    gateway_class: type[Gateway] = import_string(get_gateway_path())
    return gateway_class()
```

Tem uma segunda armadilha, mais perigosa: as **travas de segurança** que
olham para esse nome. Se o settings de produção recusa gateways falsos
checando o sufixo, a checagem precisa conhecer **os dois** nomes — senão um
`.env` antigo com `GatewayFalso` passa pela trava e o site "cobra" com o
gateway falso em produção.

```python
# config/settings/prod.py
import os

from django.core.exceptions import ImproperlyConfigured

# Both the current and the pre-rename class names: a .env that still names the
# old fake is still a fake, and production must refuse it.
FAKE_GATEWAY_SUFFIXES: tuple[str, ...] = (".FakeGateway", ".GatewayFalso")

PAYMENTS_GATEWAY: str = os.environ.get("PAYMENTS_GATEWAY", "")
if not PAYMENTS_GATEWAY or PAYMENTS_GATEWAY.endswith(FAKE_GATEWAY_SUFFIXES):
    raise ImproperlyConfigured("PAYMENTS_GATEWAY ausente ou falso em produção.")
```

Um teste garante que mapa e trava não se desencontram no próximo rename:

```python
# apps/payments/tests/test_conf.py
from apps.payments.conf import DEFAULT_GATEWAY, LEGACY_GATEWAY_PATHS
from config.settings.prod import FAKE_GATEWAY_SUFFIXES


def test_every_legacy_fake_is_refused_in_production() -> None:
    """A legacy path that resolves to the fake must also match the guard."""
    for legacy, current in LEGACY_GATEWAY_PATHS.items():
        if current == DEFAULT_GATEWAY:
            assert legacy.endswith(FAKE_GATEWAY_SUFFIXES)
```

!!! note "Importar `config.settings.prod` num teste"
    Se o seu `prod.py` exige variáveis de ambiente no import, mova a tupla para
    um módulo sem efeitos colaterais (por exemplo `config/settings/guards.py`)
    e importe dali nos dois lugares.

### 3. Pickles no cache

O backend de cache do Django guarda os valores com `pickle`. Um pickle não
guarda os dados "soltos": guarda **o caminho da classe** (`apps.payments.gateways.registro.Cobranca`).
Quando você renomeia a classe ou o módulo, ler a entrada antiga não volta
`None` — **levanta** `AttributeError` ou `ModuleNotFoundError` dentro do
`cache.get()`. O código que esperava um "miss" agora derruba a requisição.

Duas saídas, que combinam bem:

**Troque o prefixo da chave junto com o rename.** As entradas antigas viram
lixo invisível que expira (ou fica lá, inofensivo):

```python
# apps/payments/gateways/shared.py
# Not the prefix used before the rename ("pagamentos:registro"): entries under it
# are pickles of classes that no longer exist, and reading them would raise
# instead of answering "no such charge".
CACHE_PREFIX: str = "payments:charges:v2"
```

**Para estado compartilhado, guarde JSON, não objetos.** Um dicionário
simples não carrega nome de classe, então sobrevive a qualquer rename de
código:

```python
# apps/payments/gateways/shared.py
import dataclasses
import json

from django.core.cache import cache

CACHE_PREFIX: str = "payments:charges:v2"


@dataclasses.dataclass(frozen=True)
class Charge:
    """A charge as the shared fake gateway remembers it."""

    reference: str
    amount_cents: int
    status: str


def save_charge(charge: Charge) -> None:
    """Store the charge as JSON, so the stored value carries no class path."""
    key: str = f"{CACHE_PREFIX}:{charge.reference}"
    cache.set(key, json.dumps(dataclasses.asdict(charge)), timeout=None)


def load_charge(reference: str) -> Charge | None:
    """Load a charge, or ``None`` when there is none."""
    raw: str | None = cache.get(f"{CACHE_PREFIX}:{reference}")
    return Charge(**json.loads(raw)) if raw else None
```

!!! warning "`CACHES['default']['VERSION']` é a bomba atômica"
    Subir o `VERSION` do cache invalida **todas** as chaves do projeto de uma
    vez — sessões em cache, rate limit, tudo. Funciona, mas mude o prefixo só
    do que foi renomeado. E escreva nas notas de deploy que aquele prefixo
    mudou: alguém vai olhar o Redis e estranhar as chaves antigas. Mais sobre
    a API de cache em [Cache](../referencia/cache.md).

### 4. Nomes de tasks do Celery

Uma task do Celery é chamada **pelo nome**, não pela função. O nome padrão é o
caminho do módulo + o nome da função: `apps.payments.tasks.consultar_pendentes`.
Quando você chama `.delay()`, é essa string que vai para o Redis/RabbitMQ.

Renomeie a função para `poll_pending_payments` e faça deploy: as mensagens que
já estavam na fila — e as agendadas com `countdown`/`eta` para daqui a horas —
chegam a um worker que não conhece mais aquele nome. O worker loga
`unregistered task` e **descarta** a mensagem.

Você tem três opções, por tipo de task:

**a) Fixe o nome antigo na task nova.** O código muda, a string da fila não:

```python
# apps/payments/tasks.py
from celery import shared_task

from apps.payments import services


@shared_task(name="apps.payments.tasks.emitir_reembolso")
def issue_refund(refund_id: int) -> None:
    """Send a refund to the aggregator.

    The task name is the pre-rename one on purpose: refunds are queued with a
    retry countdown, so messages under the old name may still be waiting.
    """
    services.issue_refund(refund_id=refund_id)
```

Use isso para tasks disparadas por evento (um reembolso, um e-mail): perder
uma mensagem dessas é perder o trabalho.

**b) Aceite a perda, para tasks periódicas curtas.** Uma task que o Beat
dispara a cada minuto perde, no máximo, uma execução — o próximo tique manda
de novo com o nome novo. Aqui basta atualizar o `CELERY_BEAT_SCHEDULE`
inteiro, chave e caminho:

```python
# config/settings/base.py
CELERY_BEAT_SCHEDULE = {
    "poll-pending-payments": {
        "task": "apps.payments.tasks.poll_pending_payments",
        "schedule": 60.0,
    },
}
```

**c) Para tasks periódicas longas (diárias), pense duas vezes.** Se a única
mensagem do dia estava na fila no momento do deploy, ela se perde e só roda
amanhã. Ou fixe o nome (opção *a*), ou rode a task na mão depois do deploy.

!!! warning "`django-celery-beat` guarda o agendamento no banco"
    Com o `DatabaseScheduler`, as entradas do `CELERY_BEAT_SCHEDULE` viram
    linhas de `PeriodicTask`. Renomear a chave pode deixar a linha antiga lá,
    apontando para uma task que não existe mais. Confira no admin depois do
    deploy e apague a entrada velha.

Lembre também de `task_routes`, `CELERY_TASK_ANNOTATIONS` e qualquer
`send_task("...")` com o nome em string: todos citam o nome, não a função.
O básico de Celery está em [Celery](../libs/celery.md).

### 5. Management commands

O nome de um comando é a interface de quem não lê o seu código: o cron, o
script de deploy, o README de um checkout antigo, a memória muscular da equipe.
Mantenha o nome antigo como um **comando de compatibilidade** que traduz os
argumentos e delega ao novo:

```python
# apps/shop/management/commands/importar_produtos.py
"""Pre-rename name of ``import_products``, kept for a transition period.

Cron jobs and scripts on the servers still call it with the Portuguese
arguments. They are translated here and handed to ``import_products``.
Delete this file once nothing calls it.
"""

from typing import Any

from django.core.management.base import CommandParser

from apps.shop.management.commands.import_products import (
    Command as ImportProductsCommand,
)


class Command(ImportProductsCommand):
    """``manage.py importar_produtos <arquivo> [--loja SLUG]``."""

    help = "Nome antigo de `import_products`. Use `import_products`."

    def add_arguments(self, parser: CommandParser) -> None:
        """Accept the old argument names."""
        parser.add_argument("arquivo")
        parser.add_argument("--loja", default=None)

    def handle(self, *args: Any, **options: Any) -> None:
        """Translate the old arguments and run ``import_products``."""
        self.stderr.write(
            self.style.WARNING("`importar_produtos` vai sair; use `import_products`.")
        )
        options["path"] = options.pop("arquivo")
        options["store"] = options.pop("loja")
        super().handle(*args, **options)
```

O aviso no `stderr` é o que faz o alias morrer: quem ainda chama o nome antigo
vê a mensagem no log do cron e atualiza. Quando o log ficar limpo, apague o
arquivo. Como montar comandos em geral: [Management commands](../referencia/management-commands.md).

### 6. Autenticação: sessões, links e contadores

A app de contas é onde mais nomes moram **fora** do código, porque tudo nela
sobrevive ao deploy: o usuário logado ontem, o link de redefinição de senha
que saiu por e-mail há uma hora, o contador de tentativas de quem está
tentando adivinhar uma senha agora. Quatro armadilhas, todas silenciosas nos
testes:

**a) O caminho do backend de autenticação fica gravado em cada sessão.** No
`login()`, o Django guarda na sessão o caminho pontilhado do backend que
autenticou (`_auth_user_backend`). A cada requisição, `get_user()` só aceita a
sessão se esse caminho **ainda estiver** em `AUTHENTICATION_BACKENDS`. Renomeou
`EmailOuTelemovelBackend` para `EmailOrPhoneBackend`? Todo mundo é deslogado no
deploy — sem erro, sem log. Se o nome precisa mudar, deixe o antigo como
subclasse vazia e liste os dois até as sessões antigas expirarem
(`SESSION_COOKIE_AGE`, duas semanas por padrão):

```python
# core/auth_backends.py
from django.contrib.auth.backends import ModelBackend


class EmailOrPhoneBackend(ModelBackend):
    """Sign in by e-mail or by mobile number."""


class EmailOuTelemovelBackend(EmailOrPhoneBackend):
    """Pre-rename name, still written in open sessions as the backend path.

    Delete it, and its entry in AUTHENTICATION_BACKENDS, once SESSION_COOKIE_AGE
    has passed since the deploy.
    """
```

```python
# config/settings/base.py
AUTHENTICATION_BACKENDS = [
    "core.auth_backends.EmailOrPhoneBackend",
    # Open sessions name this path; without it they are silently signed out.
    "core.auth_backends.EmailOuTelemovelBackend",
]
```

**b) O `key_salt` de um gerador de token é parte do token.** Os links de
redefinição de senha e de confirmação de e-mail são assinados com um
`key_salt`. O do Django é uma string fixa, herdada por qualquer subclasse — e
por isso sobrevive a renomear a sua classe. Mas se alguém escreveu
`key_salt = f"{__module__}.{__qualname__}"`, renomear a classe ou o módulo
invalida **todo link já enviado**. Fixe a string antiga:

```python
# apps/accounts/tokens.py
from django.contrib.auth.tokens import PasswordResetTokenGenerator


class EmailVerificationTokenGenerator(PasswordResetTokenGenerator):
    """Token for the e-mail confirmation link; it works only once."""

    # The pre-rename value, written out: the salt signs every link already in
    # someone's inbox, so it does not follow the class name.
    key_salt = "apps.contas.tokens.GeradorTokenVerificacao"
```

**c) O caminho dentro do link também é contrato.** O token sobrevive, mas o
link aponta para `/minha-conta/redefinir-senha/<uidb64>/<token>/`. Se o
caminho mudou, quem abre o e-mail recebe 404. Mantenha o caminho, ou atenda os
dois por pelo menos `PASSWORD_RESET_TIMEOUT` (três dias por padrão) — o mesmo
truque da URL de callback no [inventário](#1-o-inventario-o-que-e-contrato).

**d) Contadores de tentativa no cache são uma trava de segurança.** Um limite
de "5 tentativas de login em 15 minutos" costuma morar no cache, numa chave
como `contas:tentativas:entrada:<hash>`. Traduzir o prefixo ou o nome da ação
**zera todos os contadores no deploy**: quem estava bloqueado ganha uma janela
nova. Não é o fim do mundo — o pior caso é uma janela extra —, mas é uma trava
de segurança afrouxada sem ninguém decidir isso. Deixe o prefixo e os nomes de
ação como estão, com um comentário dizendo por quê:

```python
# apps/accounts/services.py
import hashlib


def get_attempts_cache_key(action: str, target: str) -> str:
    """Return the cache key of the attempt counter.

    The prefix and the action names ("entrada", "registo") stay as they were
    before the rename: they are keys already in the cache, and renaming them
    would reset every running counter on deploy.
    """
    digest: str = hashlib.sha256(target.encode()).hexdigest()[:32]
    return f"contas:tentativas:{action}:{digest}"
```

Mesmo raciocínio para a chave de sessão que marca um fluxo em andamento (por
exemplo, "esta sessão acabou de criar esta conta"): o valor está gravado em
sessões abertas. O que **pode** mudar livremente na app de contas: nomes de
templates, de views, de formulários e dos arquivos de e-mail — ninguém fora do
deploy os lê. Mais sobre o fluxo em [E-mail e senhas](../referencia/email-senhas.md).

### 7. Caminhos da API e campos do JSON

A API é o único contrato em que **o leitor pode ir junto**: o frontend é seu.
Então a regra é o contrário das anteriores — não mantenha dois nomes, mude os
dois lados **no mesmo PR**:

- o caminho (`/api/pagamentos/` → `/api/payments/`) e os campos dos
  serializers (`valor` → `amount_cents`);
- o schema OpenAPI e o **cliente TypeScript regenerado** a partir dele
  (veja [Cliente TypeScript tipado](drf-advanced.md));
- as telas que consomem o cliente.

Se o PR do backend entra sozinho, o frontend publicado quebra; se o cliente
não for regenerado, o `tsc` não acusa nada e o erro só aparece em runtime.
Com o cliente gerado no mesmo PR, o compilador aponta cada tela que usava o
nome antigo.

Duas camadas pedem cuidado extra, porque têm donos diferentes:

| O quê | Quem é o dono | Quando muda |
| --- | --- | --- |
| **Formato** do corpo de erro (`{"code": ..., "detail": ...}`) | O núcleo compartilhado (`core`) | Só no PR do próprio `core`, com o tratador de erro do frontend junto |
| **Valores** de `code` (`"estoque_insuficiente"` → `"insufficient_stock"`) | O app que levanta o erro | No PR daquele app, com os `if (err.code === ...)` do frontend junto |

Se cada PR de app mexesse no formato do erro, durante a migração você teria
apps respondendo em dois formatos e um tratador de erro no frontend que não
entende metade deles. O formato de erro padrão está em
[Receitas de API](../receitas/api.md).

!!! tip "Fora de `/api/`, as URLs são públicas"
    Caminhos de página (`/catalogo`, `/lojas/<slug>`) estão no Google, em
    favoritos e em e-mails já enviados. Ou ficam como estão, ou ganham um
    redirect 301 permanente do caminho antigo para o novo. Texto de interface
    também não é identificador: ele segue o idioma do produto, não o do código.

### 8. O que fica, o que muda, e o checklist

Juntando tudo, num rename grande de idioma:

| Muda (com o leitor no mesmo PR) | Fica (ou ganha transição) |
| --- | --- |
| Módulos, classes, funções, variáveis | URLs de webhook cadastradas no parceiro |
| Modelos e campos ([com migração](safe-renames.md)) | Strings de derivação de segredo/HMAC |
| Campos do JSON e caminhos de `/api/` + cliente gerado | Chaves de idempotência e prefixos de referência já enviados |
| Códigos de erro, junto com o app que os levanta | Nomes de settings/variáveis de ambiente (ou lê os dois) |
| Nomes internos de rotas (`name=`), views, serializers | Caminhos pontilhados no `.env` (mapa de legado) |
| Docstrings e comentários | Nomes de tasks enfileiradas por evento (`name=` fixo) |
| Chave e `task` do `CELERY_BEAT_SCHEDULE` (tasks curtas) | Comandos usados por cron/scripts (alias) |
| Prefixo de cache de objetos renomeados | Chaves de sessão, nomes de cookie |
| Templates, views e formulários da app de contas | Caminho do backend de auth (ou os dois listados), `key_salt` de token |
| Tipos e componentes do frontend | Pastas de `upload_to` já gravadas, nomes de grupos |
| | Caminhos citados em e-mails, chaves de contador de tentativas |
| | Caminhos de páginas públicas (ou redirect 301) |
| | Texto da interface (segue o idioma do produto) |

E antes do merge:

- [ ] `grep -rn` de cada nome antigo **fora** do código Python: `.env.example`,
      `docker-compose*.yml`, `Dockerfile`, workflows do CI, Terraform/infra,
      `nginx.conf`, crontabs, `README` e a própria documentação.
- [ ] Toda task renomeada está numa destas: `name=` fixo, ou listada como
      "perda aceita" nas notas de deploy.
- [ ] Todo prefixo de cache de objeto renomeado mudou.
- [ ] Todo comando renomeado tem alias com aviso de depreciação.
- [ ] Settings lidos de `.env` têm o mesmo nome ou leem os dois.
- [ ] `AUTHENTICATION_BACKENDS` ainda lista o caminho antigo do backend, se
      ele mudou; o `key_salt` dos geradores de token não mudou.
- [ ] Caminhos que saem em e-mails (senha, confirmação) e chaves de contador
      de tentativas continuam iguais.
- [ ] Nenhuma trava de segurança (`endswith`, `in`, `==`) compara só com o
      nome novo.
- [ ] Caminhos da API, serializers, cliente gerado e telas no mesmo PR.
- [ ] Nada que o parceiro guarda (URL, cabeçalho, prefixo, chave) mudou.
- [ ] As **notas de deploy** listam cada task, prefixo de cache, comando e
      setting renomeado, e quando cada alias/fallback pode ser apagado.

!!! example "Notas de deploy — um modelo"
    ```text
    Tasks: consultar_pendentes -> poll_pending_payments (periódica, 1 min; perda aceita)
           emitir_reembolso: name= fixo, sem mudança na fila
    Cache: "pagamentos:registro" -> "payments:charges:v2" (entradas antigas ficam órfãs)
    Comandos: importar_produtos continua como alias; remover quando o cron for atualizado
    .env: PAYMENTS_GATEWAY aceita os caminhos antigos (LEGACY_GATEWAY_PATHS)
    Beat (DatabaseScheduler): apagar a PeriodicTask "consultar-pendentes" no admin
    ```

!!! quote "📖 Na documentação oficial"
    - [Celery — Task names](https://docs.celeryq.dev/en/stable/userguide/tasks.html#names)
    - [Django — Cache key versioning](https://docs.djangoproject.com/en/6.0/topics/cache/#cache-versioning)
    - [Python — What can be pickled](https://docs.python.org/3/library/pickle.html#what-can-be-pickled-and-unpickled)

## Recapitulando

- **Contrato é todo nome lido por algo que não sobe no mesmo deploy**: fila,
  cache, banco, `.env`, cron, parceiro, navegador, humano.
- **URLs de webhook, strings de derivação de segredo, chaves de idempotência e
  prefixos de referência** não mudam — ou ganham um período em que os dois
  nomes funcionam.
- **Caminhos pontilhados no `.env`** passam por um mapa de legado; **travas de
  segurança** comparam com o nome novo **e** o antigo, com um teste amarrando
  os dois.
- **Pickles no cache** guardam o caminho da classe: renomeou a classe, mude o
  prefixo da chave; para estado compartilhado, prefira JSON.
- **Tasks do Celery** são roteadas pelo nome: fixe `name=` nas tasks por
  evento; nas periódicas curtas, aceite a perda e atualize o
  `CELERY_BEAT_SCHEDULE`.
- **Comandos** renomeados deixam um alias que traduz argumentos e avisa.
- **Autenticação**: o caminho do backend está em cada sessão, o `key_salt` em
  cada link enviado, o caminho no próprio e-mail e o contador de tentativas no
  cache — renomear qualquer um desloga, quebra links ou afrouxa uma trava.
- **API**: caminho, campos, cliente gerado e telas no mesmo PR; o formato do
  erro muda só no PR do núcleo, os códigos mudam com o app que os levanta.
- **Notas de deploy** listam cada rename que toca algo fora do código.

Vai renomear modelo, campo ou `choices`? Siga para
[Renomeações seguras](safe-renames.md).
