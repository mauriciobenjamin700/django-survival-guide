# Usuário customizado

!!! info "Ponto de partida"
    Esta página continua de **[Configurando o projeto](project-setup.md)**: você
    já tem `config/`, `apps/blog/` e o `manage.py check` passando. E ainda
    **não** rodou `migrate` neste projeto.

Antes de modelar qualquer tabela, falta uma decisão — e ela tem prazo de
validade. É a decisão sobre **quem é o usuário do seu projeto**.

!!! quote "Pensa como criança 🧒"
    Toda escola dá um crachá padrão: nome e foto. A **sua** escola também quer a
    turma e o aniversário no crachá. Você não joga o modelo fora — pega o crachá
    padrão e **acrescenta** o que falta.

    O detalhe: o crachá é plastificado no primeiro dia de aula. Depois disso,
    acrescentar campo significa refazer o crachá de todo mundo.

## Por que agora, e não depois

O Django já vem com um modelo de usuário pronto (`django.contrib.auth.User`):
`username`, `email`, `password`, permissões, grupos. Ele funciona. O problema
não é ele — é o que acontece **na primeira migração**.

Quando você roda `migrate` pela primeira vez, o Django cria as tabelas e grava
as **chaves estrangeiras** apontando para o usuário que estava valendo naquele
momento. `admin`, `auth`, e qualquer tabela sua que se relacione com usuário
ficam amarradas nele.

!!! danger "Defina `AUTH_USER_MODEL` ANTES da primeira `migrate`"
    Este é o pega-ratão nº 1 do Django. Trocar o usuário depois que o banco já
    existe significa recriar tabelas na mão, escrever migração de dados e, na
    prática, **zerar o banco de desenvolvimento**. Em produção, com dado de gente
    real dentro, é uma operação de risco com janela de manutenção.

    Regra prática: em **todo** projeto novo, crie o app `accounts` com um `User`
    customizado — mesmo vazio — **antes** da primeira migração. "Eu customizo
    depois" é uma armadilha.

E o mais importante: fazer isso **não custa nada**. São três arquivos e uma linha
de settings, agora, contra uma cirurgia depois.

```mermaid
flowchart LR
    A["Projeto novo"] --> B["Cria accounts.User"]
    B --> C["AUTH_USER_MODEL"]
    C --> D["primeira migrate"]
    D --> E["Adicionar campo depois<br/>= migração comum ✅"]
    A --> F["migrate direto"]
    F --> G["Trocar o usuário depois<br/>= refazer tabelas ❌"]
```

## Passo 1 — o app `accounts`

Mesmo procedimento do `blog`, na raiz do seu projeto:

```bash
mkdir -p apps/accounts
uv run python manage.py startapp accounts apps/accounts
```

!!! warning "Windows"
    ```powershell
    mkdir apps\accounts
    uv run python manage.py startapp accounts apps\accounts
    ```

Como o app não está na raiz, o `apps.py` gerado vem com o `name` errado — mesmo
ajuste que você fez no blog. Edite `apps/accounts/apps.py`:

```python
# apps/accounts/apps.py
from django.apps import AppConfig


class AccountsConfig(AppConfig):
    default_auto_field: str = "django.db.models.BigAutoField"
    name: str = "apps.accounts"  # (1)!
    label: str = "accounts"      # (2)!
```

1. O caminho de importação real do app.
2. O apelido curto. É **este** nome que você escreve em
   `AUTH_USER_MODEL = "accounts.User"` — não o `name`.

## Passo 2 — o modelo `User`

Escreva `apps/accounts/models.py` inteiro:

```python
# apps/accounts/models.py
from django.contrib.auth.models import AbstractUser


class User(AbstractUser):
    """The application user, pointed at by ``settings.AUTH_USER_MODEL``."""

    class Meta:
        db_table = "users"
        ordering = ["username"]
        verbose_name = "User"
        verbose_name_plural = "Users"

    def __str__(self) -> str:
        """Return the username for admin and shell display."""
        return self.username
```

Duas coisas a notar.

**Nenhum campo novo.** Sim, de propósito. `AbstractUser` já traz tudo que o
usuário padrão tem (`username`, `email`, `password`, `is_staff`, `is_active`,
grupos, permissões) — a classe existe aqui só para o projeto ser **dono** dele.
No dia em que precisar de um campo, é uma migração comum.

**A `Meta` nomeia a tabela.** É a mesma regra que vale para todo modelo do guia:
sem `db_table`, o nome sai de `<label>_<modelo>` — aqui seria `accounts_user`,
efeito colateral de como o app se chama. Declarando `users` você escolhe o nome
que faz sentido no banco, e ele não muda se um dia o app for renomeado.

??? info "`AbstractUser` × `AbstractBaseUser`"
    `AbstractUser` é o usuário completo, aberto para você **adicionar campos** —
    é o que 90% dos projetos precisam, e o que usamos aqui.

    `AbstractBaseUser` é o esqueleto: só senha e "último login". Você monta o
    resto, inclusive um `Manager` próprio. É o caminho para **login por e-mail
    sem `username`**, e está detalhado na referência:
    **[Custom user model](../referencia/custom-user.md#abordagem-2-abstractbaseuser-baseusermanager-controle-total)**.

    A boa notícia: escolher `AbstractUser` agora não te prende. O caro é não ter
    `AUTH_USER_MODEL` nenhum.

## Passo 3 — ligando no `settings.py`

Duas edições em `config/settings.py`. Primeiro o app entra em `INSTALLED_APPS`:

```python
INSTALLED_APPS: list[str] = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "apps.accounts",  # (1)!
    "apps.blog",
]

AUTH_USER_MODEL: str = "accounts.User"  # (2)!
```

1. O caminho de importação, como todo app.
2. O `label` do app + o nome da classe. Note que **não** é `apps.accounts.User`
   nem `apps.accounts.models.User` — é `"<label>.<Modelo>"`.

!!! tip "Por que uma string, e não a classe?"
    `settings.py` é lido **antes** dos apps carregarem. Importar o modelo ali
    daria import circular. Por isso o Django usa uma string e resolve depois —
    o mesmo motivo de `ForeignKey("blog.Tag")` aceitar string.

## Passo 4 — o admin

O usuário aparece no `/admin/`, mas registrá-lo com um `ModelAdmin` comum
mostraria o campo de senha como texto e salvaria a senha **sem hash**. O Django
tem um admin próprio para usuários — reaproveite:

```python
# apps/accounts/admin.py
from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from apps.accounts.models import User


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    """Admin configuration for the project's user model."""

    list_display = ["username", "email", "first_name", "last_name", "is_staff"]
    search_fields = ["username", "email", "first_name", "last_name"]
```

`BaseUserAdmin` é quem traz o formulário de senha correto (com o "trocar senha"
separado) e a seção de permissões agrupada. Herdando dele, você só ajusta o que
quer mudar.

!!! danger "Nunca registre o usuário com `admin.ModelAdmin` puro"
    Com `ModelAdmin`, o campo `password` vira um input de texto: o que você
    digitar é gravado **literalmente** na coluna. O login para de funcionar (o
    Django compara hashes) e a senha fica em texto puro no banco.

## Como referenciar o usuário no resto do código

A partir daqui existe uma regra que vale para o projeto inteiro: **nunca importe
`django.contrib.auth.models.User`**. Duas formas substituem esse import:

| Onde | O que usar | Por quê |
| --- | --- | --- |
| `models.py` (FK, O2O, M2M) | `settings.AUTH_USER_MODEL` | Roda na importação do módulo, quando o modelo pode não estar carregado; a string evita import circular |
| Views, forms, testes, services | `get_user_model()` | Resolve em tempo de execução e devolve a classe real |

Nos modelos:

```python
# apps/blog/models.py
from django.conf import settings
from django.db import models


class Author(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="author_profile",
    )
```

No resto:

```python
from django.contrib.auth import get_user_model

User = get_user_model()
user = User.objects.create_user("ana", password="secret123")
```

!!! quote "Pensa como criança 🧒"
    É a diferença entre dizer *"o professor da turma"* e dizer *"a Dona Marta"*.
    Se a Dona Marta sair, a primeira frase continua certa. `AUTH_USER_MODEL` é o
    cargo; a classe é a pessoa.

## Conferindo

```bash
uv run python manage.py check
```

Deve responder `System check identified no issues (0 silenced).`

!!! failure "`AUTH_USER_MODEL refers to model 'accounts.User' that has not been installed`"
    O modelo existe mas o app não está em `INSTALLED_APPS`, ou o `label` não bate
    com a string. Confira se `AccountsConfig.label` é `accounts` e se
    `"apps.accounts"` está na lista.

!!! failure "`Migration admin.0001_initial is applied before its dependency accounts.0001_initial`"
    Você já tinha rodado `migrate` antes de criar o usuário — é exatamente o
    problema que esta página evita. Em desenvolvimento a saída é apagar o banco e
    começar de novo (a seção seguinte explica).

## Já rodei `migrate`. E agora?

Depende de onde o banco está.

=== "Desenvolvimento (SQLite, dados descartáveis)"

    Apague o banco e as migrações dos **seus** apps, e recomece:

    ```bash
    rm db.sqlite3
    rm apps/*/migrations/0*.py
    uv run python manage.py makemigrations
    uv run python manage.py migrate
    ```

    Trinta segundos. É por isso que a hora de fazer isso é agora.

=== "Produção (dados reais)"

    Não existe atalho seguro. As saídas são duas, ambas trabalhosas:

    1. **Migração manual**: criar a tabela nova, copiar as linhas de
       `auth_user`, reapontar todas as FKs, ajustar `django_content_type` e
       `django_admin_log` — com janela de manutenção e rollback testado.
    2. **Aceitar o usuário embutido** e colocar os campos extras num
       `OneToOneField` de perfil (exatamente o que o `Author` do blog faz).

    A opção 2 é a saída honesta quando já é tarde. Detalhes em
    **[Custom user model](../referencia/custom-user.md)**.

!!! quote "📖 Na documentação oficial"
    - [Customizing authentication](https://docs.djangoproject.com/en/stable/topics/auth/customizing/)
    - [Substituting a custom User model](https://docs.djangoproject.com/en/stable/topics/auth/customizing/#substituting-a-custom-user-model)

## Recapitulando

- O usuário do projeto se define **antes da primeira `migrate`** — depois disso
  as chaves estrangeiras já estão gravadas apontando para ele.
- Um app `accounts` com `class User(AbstractUser)` **vazio** já resolve: o custo
  é zero agora e altíssimo depois.
- `AUTH_USER_MODEL = "accounts.User"` usa o **`label` do app + a classe**, como
  string, porque `settings.py` carrega antes dos modelos.
- Declare `db_table` também aqui — o nome da tabela é decisão sua, não efeito
  colateral.
- No admin, herde de `UserAdmin`, nunca de `ModelAdmin` puro: é o que mantém a
  senha hasheada.
- Referencie o usuário por `settings.AUTH_USER_MODEL` (nos modelos) e
  `get_user_model()` (no resto do código). Nunca importe o `User` embutido.

Com o dono do projeto definido, podemos modelar as tabelas do blog em
**[Modelos e o ORM](models.md)**.
