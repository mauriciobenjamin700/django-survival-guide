# Renomeando sem perder dados

!!! quote "Pensa como criança 🧒"
    Trocar o nome de uma gaveta é diferente de jogar a gaveta fora e comprar
    outra. No primeiro caso as meias continuam lá dentro; no segundo, você fica
    com uma gaveta nova, bonita e **vazia**. Renomear modelos e campos no Django
    é a mesma coisa: se você não mandar com todas as letras "é só o nome que
    mudou", o Django pode entender "joga fora e cria outra" — e as meias (os
    dados) vão junto.

Você já sabe gerar e aplicar [migrações](../tutorial/migrations.md). Esta página
é sobre um tipo específico, e o mais traiçoeiro: **renomear** modelos, campos e
valores de choices num projeto que **já está em produção**, com dados reais,
permissões atribuídas a grupos e um frontend que consome a API.

As lições vêm de uma migração real e grande: um monólito modular em Django 6
(~16 apps, PostgreSQL, DRF e um cliente React gerado a partir do schema OpenAPI)
que teve **todos** os identificadores renomeados de português para inglês.
Nenhuma linha foi perdida — mas só porque cada armadilha abaixo foi encontrada a
tempo.

## Caso de uso

Uma loja online nasceu com o código em português:

```python
from django.db import models


class EstadoPedido(models.TextChoices):
    PENDENTE = "pendente", "Pendente"
    PAGO = "pago", "Pago"
    CANCELADO = "cancelado", "Cancelado"


class Loja(models.Model):
    nome = models.CharField("nome", max_length=120)


class Pedido(models.Model):
    loja = models.ForeignKey(
        Loja, on_delete=models.PROTECT, related_name="pedidos", verbose_name="loja"
    )
    estado = models.CharField(
        "estado", max_length=20, choices=EstadoPedido, default=EstadoPedido.PENDENTE
    )
    total = models.PositiveIntegerField("total (centavos)")

    class Meta:
        ordering = ("-id",)
        indexes = [models.Index(fields=["loja", "estado"])]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(total__gte=0), name="pedido_total_nao_negativo"
            ),
        ]


class TransicaoPedido(models.Model):
    pedido = models.ForeignKey(Pedido, on_delete=models.CASCADE, related_name="transicoes")
    de = models.CharField("de", max_length=20, choices=EstadoPedido)
    para = models.CharField("para", max_length=20, choices=EstadoPedido)
```

O time decidiu que o código passa a ser escrito em inglês: `Pedido` → `Order`,
`Loja` → `Store`, `TransicaoPedido` → `OrderTransition`, `EstadoPedido` →
`OrderStatus`, `estado` → `status`, `total` → `total_cents`, `de`/`para` →
`from_status`/`to_status`, e o valor guardado `"pendente"` vira `"pending"`. O que aparece
na tela (`verbose_name`, rótulos das choices) **continua em português** — o
usuário não pode notar nada.

O caminho ingênuo é: renomear tudo no editor, rodar `makemigrations`, rodar
`migrate`. Vamos ver por que isso pode apagar uma tabela inteira, deixar grupos
sem acesso ao admin e quebrar o frontend — e como fazer certo.

## Possibilidades

### 1. Nunca confie no `makemigrations` para renomear

O autodetector compara o estado antigo com o novo e **tenta adivinhar** se algo
foi renomeado. Quando você muda só o nome de um campo e nada mais, ele pergunta:

```text
Was pedido.estado renamed to pedido.status (a CharField)? [y/N]
```

Mas basta mudar o nome **e** outra coisa no mesmo passo (o `max_length`, o
`related_name`, o modelo inteiro) para ele não reconhecer o rename e gerar:

```text
- Remove field estado from pedido
+ Add field status to pedido
- Delete model Pedido
+ Create model Order
```

E com `--noinput` (no CI, num script) ninguém responde a pergunta: a resposta
padrão é **não**, e sai o mesmo `Remove` + `Add`.

`RemoveField` + `AddField` é `DROP COLUMN` + `ADD COLUMN`. `DeleteModel` +
`CreateModel` é `DROP TABLE` + `CREATE TABLE`. Em dev, com o banco vazio,
funciona. Em produção, **apaga os dados**.

!!! danger "Regra: migração de rename se escreve à mão"
    Crie um arquivo vazio e escreva as operações você mesmo, nesta ordem:

    1. `RenameModel` — a tabela troca de nome, as linhas ficam;
    2. `RenameField` — a coluna troca de nome, os valores ficam;
    3. `AlterField` — ajusta `choices`, `related_name`, `verbose_name` do campo já
       renomeado;
    4. `AlterModelOptions` — `ordering` e outras opções que citam campos.

    Use o `makemigrations` só no fim, para **conferir** que não sobrou nada.

```bash
uv run python manage.py makemigrations shop --empty --name english_names
# ... escreve as operações à mão ...
uv run python manage.py makemigrations --check --dry-run
```

`--check --dry-run` sai com código diferente de zero se os modelos ainda
divergem do estado das migrações — e mostra o que ele geraria. Se aparecer
qualquer `Remove`/`Delete`, sua migração esqueceu alguma coisa.

O esqueleto da migração da loja:

```python
# apps/shop/migrations/0005_english_names.py
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    """Rename the shop models and fields to English without touching any row.

    Constraints and indexes are added to this same migration in the next sections.
    """

    dependencies = [("shop", "0004_pedido_total")]

    operations = [
        migrations.RenameModel(old_name="Loja", new_name="Store"),
        migrations.RenameModel(old_name="Pedido", new_name="Order"),
        migrations.RenameModel(old_name="TransicaoPedido", new_name="OrderTransition"),
        migrations.RenameField(model_name="store", old_name="nome", new_name="name"),
        migrations.RenameField(model_name="order", old_name="loja", new_name="store"),
        migrations.RenameField(model_name="order", old_name="estado", new_name="status"),
        migrations.RenameField(model_name="order", old_name="total", new_name="total_cents"),
        migrations.RenameField(
            model_name="ordertransition", old_name="pedido", new_name="order"
        ),
        migrations.RenameField(
            model_name="ordertransition", old_name="de", new_name="from_status"
        ),
        migrations.RenameField(
            model_name="ordertransition", old_name="para", new_name="to_status"
        ),
        migrations.AlterField(
            model_name="order",
            name="store",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="orders",
                to="shop.store",
                verbose_name="loja",
            ),
        ),
        migrations.AlterField(
            model_name="order",
            name="status",
            field=models.CharField(
                choices=[
                    ("pending", "Pendente"),
                    ("paid", "Pago"),
                    ("canceled", "Cancelado"),
                ],
                default="pending",
                max_length=20,
                verbose_name="estado",
            ),
        ),
        # ... the same AlterField for ordertransition.order/from_status/to_status ...
        migrations.AlterModelOptions(name="order", options={"ordering": ("-id",)}),
    ]
```

!!! tip "`choices` e `related_name` não tocam no banco"
    O `AlterField` acima não gera SQL nenhum — `choices`, `related_name` e
    `verbose_name` só existem no Python. Ele existe para o **estado** das
    migrações bater com o modelo; sem ele, o próximo `makemigrations` gera esse
    `AlterField` sozinho, num arquivo solto que ninguém pediu. Confira com
    `sqlmigrate shop 0005`.

### 2. Constraints: derrube antes, recrie depois

Não existe `RenameConstraint`. A `CheckConstraint` da loja tem um nome em
português e uma condição que cita `total`, que deixou de existir. A ordem segura
é: **remover** as constraints com os nomes antigos no começo da migração,
renomear tudo e **recriar** com os nomes e campos novos no fim.

```python
from django.db import migrations, models


class Migration(migrations.Migration):
    """Constraint steps of 0005_english_names; the other operations are omitted."""

    dependencies = [("shop", "0004_pedido_total")]

    operations = [
        migrations.RemoveConstraint(model_name="pedido", name="pedido_total_nao_negativo"),
        migrations.RenameModel(old_name="Pedido", new_name="Order"),
        migrations.RenameField(model_name="order", old_name="total", new_name="total_cents"),
        migrations.AddConstraint(
            model_name="order",
            constraint=models.CheckConstraint(
                condition=models.Q(total_cents__gte=0), name="order_total_cents_gte_0"
            ),
        ),
    ]
```

!!! warning "Recriar valida a tabela inteira"
    No PostgreSQL, `ADD CONSTRAINT ... CHECK` lê todas as linhas para validar.
    Numa tabela de milhões de linhas, isso segura um lock enquanto roda. Para
    tabelas grandes, planeje a janela — ou mantenha o nome antigo da constraint
    se ele não incomodar ninguém.

### 3. `Meta.indexes`: renomeie o índice, não reconstrua

Índices sem `name` explícito ganham um nome gerado a partir da **tabela e das
colunas**: `shop_pedido_loja_id_9c1e2a_idx`. Depois do `RenameModel` e do
`RenameField`, o modelo passa a gerar outro nome (`shop_order_store_i_5b7d03_idx`),
mas o `RenameField` **não reescreve** os campos de dentro do índice no estado da
migração. Resultado: o autodetector propõe `RemoveIndex` + `AddIndex` — ou seja,
apagar e **reconstruir** o índice, o que numa tabela grande custa minutos de
lock.

A saída é separar o que acontece no banco do que acontece no estado:

```python
from django.db import migrations, models

OLD_INDEX = "shop_pedido_loja_id_9c1e2a_idx"
NEW_INDEX = "shop_order_store_i_5b7d03_idx"


class Migration(migrations.Migration):
    """Index steps of 0005_english_names; the other operations are omitted."""

    dependencies = [("shop", "0004_pedido_total")]

    operations = [
        migrations.RenameModel(old_name="Loja", new_name="Store"),
        migrations.RenameModel(old_name="Pedido", new_name="Order"),
        migrations.RenameField(model_name="order", old_name="loja", new_name="store"),
        migrations.RenameField(model_name="order", old_name="estado", new_name="status"),
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RenameIndex(
                    model_name="order", old_name=OLD_INDEX, new_name=NEW_INDEX
                ),
            ],
            state_operations=[
                migrations.RemoveIndex(model_name="order", name=OLD_INDEX),
                migrations.AddIndex(
                    model_name="order",
                    index=models.Index(fields=["store", "status"], name=NEW_INDEX),
                ),
            ],
        ),
    ]
```

- **No banco**: `ALTER INDEX ... RENAME TO ...` — instantâneo, nada é recriado.
- **No estado**: o Django passa a "saber" que o índice tem os campos novos e o
  nome novo.

!!! tip "De onde vem o nome novo?"
    Escreva os `RenameField`, rode `makemigrations --dry-run -v 3` e copie o
    nome que aparece no `AddIndex` proposto. É o nome que o modelo gera — use
    exatamente ele, senão o próximo `makemigrations` volta a propor o rebuild.
    O bloco fica **dentro** da mesma migração do rename, logo depois dos
    `RenameField`.

!!! info "E os índices que o Django cria sozinho?"
    O índice automático de cada `ForeignKey` e os nomes das constraints de FK
    também carregam o nome velho da tabela (`shop_pedido_loja_id_...`), e
    `RenameModel`/`RenameField` não mexem neles. Tudo bem: eles não estão no
    estado das migrações, e o Django os encontra por introspecção quando
    precisa alterá-los. Só os de `Meta.indexes` e `Meta.constraints` precisam
    do cuidado acima.

### 4. Permissões: o `RenameModel` esquece delas

Quando você roda `RenameModel`, o Django renomeia o `ContentType` sozinho
(`shop.pedido` → `shop.order`). Mas os **codenames** das
[permissões](../referencia/permissions.md) ficam como estavam:
`change_pedido` continua lá, agora apontando para o `ContentType` de `order`.

Aí o `post_migrate` roda, não encontra `change_order` e **cria uma nova** — sem
nenhum grupo. O código passa a checar `shop.change_order`, que ninguém tem. O
time de suporte perde o acesso ao admin em silêncio, e ninguém percebe até
alguém reclamar.

A correção é um `RunPython` que renomeia os codenames, **com a inversa**. Se o
codename novo já existir (um `post_migrate` de uma tentativa anterior), funde:
passa os grupos e usuários para a permissão nova e apaga a velha.

```python
from django.apps.registry import Apps
from django.db import migrations
from django.db.backends.base.schema import BaseDatabaseSchemaEditor

APP_LABEL = "shop"
ACTIONS = ("add", "change", "delete", "view")
MODEL_NAMES = {"pedido": "order", "loja": "store", "transicaopedido": "ordertransition"}


def _move_permissions(apps: Apps, renames: dict[str, str]) -> None:
    """Rename permission codenames, merging into the new one if it already exists.

    Groups and users holding the old permission keep their access either way.
    """
    Permission = apps.get_model("auth", "Permission")
    for source, target in renames.items():
        for action in ACTIONS:
            old = Permission.objects.filter(
                content_type__app_label=APP_LABEL, codename=f"{action}_{source}"
            ).first()
            if old is None:
                continue
            new = Permission.objects.filter(
                content_type__app_label=APP_LABEL, codename=f"{action}_{target}"
            ).first()
            if new is None:
                old.codename = f"{action}_{target}"
                old.save(update_fields=["codename"])
                continue
            for group in old.group_set.all():
                group.permissions.add(new)
            for user in old.user_set.all():
                user.user_permissions.add(new)
            old.delete()


def permissions_forward(apps: Apps, schema_editor: BaseDatabaseSchemaEditor) -> None:
    """Rename the Portuguese codenames to the English model names."""
    _move_permissions(apps, MODEL_NAMES)


def permissions_backward(apps: Apps, schema_editor: BaseDatabaseSchemaEditor) -> None:
    """Rename the English codenames back to the Portuguese model names."""
    _move_permissions(apps, {new: old for old, new in MODEL_NAMES.items()})


class Migration(migrations.Migration):
    """Permission steps of 0005_english_names; the other operations are omitted."""

    dependencies = [
        ("shop", "0004_pedido_total"),
        ("auth", "0012_alter_user_first_name_max_length"),
        ("contenttypes", "0002_remove_content_type_name"),
    ]

    operations = [
        migrations.RenameModel(old_name="Loja", new_name="Store"),
        migrations.RenameModel(old_name="Pedido", new_name="Order"),
        # ... RenameField, indexes, AlterField, constraints ...
        migrations.RunPython(permissions_forward, permissions_backward),
    ]
```

!!! info "O `name` da permissão também fica velho"
    O campo `Permission.name` ("Can change pedido") não é usado em nenhuma
    checagem — só aparece no admin. Atualizá-lo é opcional; o que importa para
    o acesso é o `codename`.

Permissões **customizadas** em `Meta.permissions` (`("approve_pedido", ...)`)
não seguem o padrão `ação_modelo`: renomeie essas pelo nome exato, no mesmo
`RunPython`.

### 5. Valores guardados das choices: migração de dados reversível

Renomear o membro do enum (`PENDENTE` → `PENDING`) é só código. Mudar o
**valor guardado** (`"pendente"` → `"pending"`) é mudar dados — cada linha
existente precisa ser reescrita. Use um dicionário antigo → novo e derive a
inversa dele:

```python
# apps/shop/migrations/0006_translate_order_status.py
from django.apps.registry import Apps
from django.db import migrations
from django.db.backends.base.schema import BaseDatabaseSchemaEditor

STATUS_VALUES = {"pendente": "pending", "pago": "paid", "cancelado": "canceled"}

# Every (model, field) that stores an OrderStatus value, copies included.
STATUS_FIELDS = (
    ("Order", "status"),
    ("OrderTransition", "from_status"),
    ("OrderTransition", "to_status"),
)


def _translate(
    apps: Apps, schema_editor: BaseDatabaseSchemaEditor, values: dict[str, str]
) -> None:
    """Rewrite stored status values, then flush deferred constraint checks."""
    for model_name, field in STATUS_FIELDS:
        manager = apps.get_model("shop", model_name).objects
        for old, new in values.items():
            manager.filter(**{field: old}).update(**{field: new})
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute("SET CONSTRAINTS ALL IMMEDIATE")


def values_forward(apps: Apps, schema_editor: BaseDatabaseSchemaEditor) -> None:
    """Translate stored statuses from Portuguese to English."""
    _translate(apps, schema_editor, STATUS_VALUES)


def values_backward(apps: Apps, schema_editor: BaseDatabaseSchemaEditor) -> None:
    """Translate stored statuses back from English to Portuguese."""
    _translate(apps, schema_editor, {new: old for old, new in STATUS_VALUES.items()})


class Migration(migrations.Migration):
    """Translate the stored order statuses, in both directions."""

    dependencies = [("shop", "0005_english_names")]

    operations = [
        migrations.RunPython(values_forward, values_backward),
    ]
```

Três regras escondidas nesse bloco:

- **Sempre `apps.get_model()`**, nunca `from apps.shop.models import Order`. O
  código da app vai continuar mudando; a migração tem que descrever **aquele**
  ponto da história. Importar o modelo atual numa migração antiga é bomba-relógio
  para quem rodar `migrate` do zero daqui a um ano. O mesmo vale para o enum:
  copie os valores para dentro da migração, não importe `OrderStatus`.
- **Procure as cópias do valor.** O estado do pedido não mora só em
  `Order.status`: tabelas de transição/auditoria guardam `from_status` e
  `to_status`, logs de eventos guardam o estado num JSON, relatórios guardam
  snapshots. Se você traduz só a coluna principal, o histórico fica com metade
  dos valores em cada língua. Faça um `grep` pelo nome do enum em todo o
  projeto antes de escrever o dicionário.
- **A inversa é obrigatória.** Sem `reverse_code`, `migrate shop 0005` falha com
  `IrreversibleError` — e você descobre isso justamente no dia em que precisa
  voltar.

!!! danger "`SET CONSTRAINTS ALL IMMEDIATE`: por que essa linha existe"
    No PostgreSQL, cada migração roda numa transação, e as foreign keys do
    Django são criadas como `DEFERRABLE INITIALLY DEFERRED`. Um `UPDATE` numa
    tabela com FK pode enfileirar um evento de trigger para checar no `COMMIT`. Se,
    **na mesma transação**, vier depois um `ALTER TABLE` nessa tabela, o
    Postgres recusa:

    ```text
    cannot ALTER TABLE "shop_order" because it has pending trigger events
    ```

    Você pode pensar "mas eu coloquei o `RunPython` no fim". Na ida, sim. Na
    **volta** a ordem se inverte: o `values_backward` roda **primeiro** e os
    `RenameField` revertidos vêm depois. `SET CONSTRAINTS ALL IMMEDIATE` dispara
    as checagens pendentes na hora, e a migração roda nos dois sentidos.

    A alternativa é colocar a migração de dados num **arquivo separado** (como
    a `0006` acima): cada migração tem sua própria transação, então os eventos
    pendentes nunca encontram um `ALTER TABLE`. Com os dois juntos (linha
    `SET CONSTRAINTS` **e** arquivo separado), você está coberto mesmo se alguém
    mover o `RunPython` para dentro da `0005` no futuro.

Para mais sobre `RunPython` e `RunSQL`, veja
[ORM avançado II](../referencia/advanced-db.md).

### 6. Rótulo, valor guardado e membro do enum são três coisas

Uma choice tem três camadas, e cada uma pode mudar (ou não) por um motivo
diferente:

| Camada | Exemplo | Quem lê | Muda para inglês? |
| --- | --- | --- | --- |
| Membro | `OrderStatus.PENDING` | o código | Sim, sempre |
| Valor guardado | `"pending"` | o banco, o JSON da API | Sim, com migração de dados |
| Rótulo | `"Pendente"` | o usuário, na tela | Não — é copy do produto |

```python
from django.db import models


class OrderStatus(models.TextChoices):
    PENDING = "pending", "Pendente"
    PAID = "paid", "Pago"
    CANCELED = "canceled", "Cancelado"
```

Às vezes o **valor** precisa ficar em português, mesmo com o membro em inglês:
quando uma tela mostra o valor cru, sem rótulo, ou quando o valor já saiu do
sistema (uma chave enviada a um parceiro, um relatório que alguém arquiva). Aí
o membro muda e o valor fica:

```python
from enum import StrEnum


class DiscrepancyType(StrEnum):
    """Discrepancy kinds; values stay in Portuguese because the screen shows them raw."""

    STATUS_MISMATCH = "estado_diferente"
    AMOUNT_MISMATCH = "valor_diferente"
    MISSING_AT_GATEWAY = "ausente_no_gateway"
```

O código fica legível (`DiscrepancyType.STATUS_MISMATCH`) e nada muda para quem
usa a tela. Escreva o **porquê** na docstring — senão a próxima pessoa "corrige"
o valor para inglês.

!!! warning "Fica de fora também"
    Nem tudo que está em português deve mudar. Mantenha como está: valores que
    **saíram** do sistema (chaves de idempotência, referências enviadas a
    gateways de pagamento), corpos brutos de webhooks recebidos, pastas de
    `upload_to` com arquivos já gravados, chaves de sessão já abertas nos
    navegadores e URLs públicas de páginas (link salvo, SEO).

### 7. Prove que a migração volta

"Rodou em dev" não prova nada: o banco de dev quase nunca tem todos os valores
de choice nem grupos com permissão. Prove a reversibilidade num banco
**descartável**, semeado com o pior caso:

1. Volte o banco para a migração **anterior** ao rename.
2. Semeie: uma linha com **cada** valor de choice (incluindo as tabelas de
   transição) e um grupo + um usuário com as permissões do modelo.
3. Vá para frente, para trás e para frente de novo, comparando valores e
   permissões a cada passo.

```bash
uv run python manage.py migrate shop 0004_pedido_total    # antes do rename
uv run python manage.py shell < scripts/seed_rename_check.py
uv run python manage.py migrate shop                      # ida
uv run python manage.py migrate shop 0004_pedido_total    # volta
uv run python manage.py migrate shop                      # ida de novo
uv run python manage.py makemigrations --check --dry-run  # nada pendente
```

Melhor ainda: transforme isso num teste, que roda no CI para sempre.

```python
import pytest
from django.apps import apps as global_apps
from django.contrib.auth.management import create_permissions
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

BEFORE = [("shop", "0004_pedido_total")]
AFTER = [("shop", "0006_translate_order_status")]
OLD_VALUES = {"pendente", "pago", "cancelado"}
NEW_VALUES = {"pending", "paid", "canceled"}


def _migrate(target: list[tuple[str, str]]) -> MigrationExecutor:
    """Move the test database to ``target`` and return a fresh executor."""
    MigrationExecutor(connection).migrate(target)
    return MigrationExecutor(connection)


@pytest.mark.django_db(transaction=True)
def test_rename_keeps_values_and_permissions_both_ways() -> None:
    """Every status and every group permission survives forward, back, forward."""
    executor = _migrate(BEFORE)
    old_apps = executor.loader.project_state(BEFORE).apps
    Loja = old_apps.get_model("shop", "Loja")
    Pedido = old_apps.get_model("shop", "Pedido")
    Group = old_apps.get_model("auth", "Group")
    Permission = old_apps.get_model("auth", "Permission")

    loja = Loja.objects.create(nome="Loja Centro")
    for estado in OLD_VALUES:
        Pedido.objects.create(loja=loja, estado=estado, total=1000)
    create_permissions(global_apps.get_app_config("shop"), verbosity=0, apps=old_apps)
    support = Group.objects.create(name="support")
    support.permissions.add(Permission.objects.get(codename="change_pedido"))

    executor = _migrate(AFTER)
    Order = executor.loader.project_state(AFTER).apps.get_model("shop", "Order")
    assert set(Order.objects.values_list("status", flat=True)) == NEW_VALUES
    assert support.permissions.filter(codename="change_order").exists()

    executor = _migrate(BEFORE)
    assert set(Pedido.objects.values_list("estado", flat=True)) == OLD_VALUES
    assert support.permissions.filter(codename="change_pedido").exists()

    _migrate(executor.loader.graph.leaf_nodes())
```

!!! warning "Testes de migração são lentos — e valem cada segundo"
    `transaction=True` e migrar para trás e para frente deixam o teste na casa
    dos segundos. Marque-os (`@pytest.mark.migrations`) e rode no CI, não a cada
    `Ctrl+S`. Sempre termine migrando para as folhas do grafo, senão o próximo
    teste encontra o banco no passado.

Por fim, confira que os **nomes** no banco batem com o modelo. Um índice com
nome velho funciona, mas o próximo `makemigrations` vai querer recriá-lo:

```python
import pytest
from django.db import connection

from apps.shop.models import Order


@pytest.mark.django_db
def test_index_and_constraint_names_match_the_model() -> None:
    """The database holds exactly the names the model declares."""
    with connection.cursor() as cursor:
        in_database = connection.introspection.get_constraints(
            cursor, Order._meta.db_table
        )
    for index in Order._meta.indexes:
        assert index.name in in_database
    for constraint in Order._meta.constraints:
        assert constraint.name in in_database
```

### 8. Em escala: dezenas de modelos, várias apps

Renomear um modelo é uma tarde. Renomear um projeto inteiro é um programa de
trabalho. O que fez a diferença:

#### Um glossário antes da primeira linha

Um arquivo (`docs/glossario.md`) com **uma palavra inglesa por conceito, sem
sinônimos** — a [linguagem ubíqua](https://martinfowler.com/bliki/UbiquitousLanguage.html)
do projeto. Termo que não está lá entra no mesmo PR, antes de ser usado. Sem
isso, uma app vira `Order`, outra `Purchase`, e a terceira `Request`.

Junto das palavras, **padrões de nome** que carregam significado:

| Padrão | Exemplo | Por quê |
| --- | --- | --- |
| Dinheiro termina em `_cents` | `total` → `total_cents` | A unidade fica visível no call site e no JSON |
| Data/hora em `_at`, data sem hora em `_on` | `criado_em` → `created_at`, `vence_em` → `due_on` | Você sabe o tipo sem abrir o modelo |
| Durações dizem a unidade | `prazo` → `deadline_days` | `deadline=7` é 7 o quê? |
| Quem fez termina em `_by` | `aprovado_por` → `approved_by` | FK para usuário, sempre |
| Booleanos começam com `is_`/`has_`/`can_` | `pago` → `is_paid` | Lê como pergunta |
| `estado` é sempre `status` | `EstadoPedido` → `OrderStatus` | Um conceito, uma palavra |
| Services são `verbo_substantivo` | `cancelar_pedido` → `cancel_order` | Ação explícita |
| Selectors começam com `get_` (um ou `None`) ou `list_` (coleção) | `pedidos_da_loja` → `list_store_orders` | O retorno está no nome |
| Validações que levantam erro começam com `require_` | `exigir_gerente` → `require_manager` | Avisa que pode explodir |
| Nome que colide com Python/Django leva o domínio | `Devolucao` → `ReturnRequest`, não `Return` | `return` é palavra reservada |

#### Um PR por app, na ordem do grafo de imports

Conte quem importa quem (`from apps.X` fora de `apps/X/`). Comece pelas apps
que **ninguém importa** — renomear nelas não toca em mais nada — e termine nas
que **todo mundo importa**. O núcleo compartilhado (`core`) fica por último.

```mermaid
flowchart LR
    A["Folhas<br/>(ninguém importa)"] --> B["created_at/updated_at<br/>do modelo base"]
    B --> C["Apps intermediárias<br/>(poucos consumidores)"]
    C --> D["Apps centrais<br/>(orders, catalog, stores)"]
    D --> E["core<br/>(todos importam)"]
```

Cada PR renomeia a app e os **call sites** das outras apps que usam a fachada
dela — mas não migra as outras apps. Os contratos do
[import-linter](../tutorial/shared-code.md#passo-6-trave-a-fronteira-com-import-linter)
mudam junto quando um módulo troca de nome.

!!! tip "O campo do modelo base vai sozinho e cedo"
    `criado_em`/`atualizado_em` de um `BaseModel` abstrato aparecem em **todas**
    as apps: é um `RenameField` em cada uma. É mecânico, mas toca tudo. Faça
    num PR próprio, logo depois da primeira app piloto — assim as apps
    seguintes já nascem com os nomes finais e as migrações delas citam
    `created_at` no `Meta.indexes`, não o nome velho.

#### PRs empilhados

Cada app depende da anterior estar renomeada. Em vez de esperar o merge de uma
para começar a próxima, **empilhe**: o PR da app 3 sai do branch da app 2, que
sai do branch da app 1. Revisões andam em paralelo; quando a base entra, o
próximo é rebaseado.

#### API e frontend no mesmo PR

Os caminhos da API (`/api/pedidos/` → `/api/orders/`) e os nomes de campo do
JSON mudam com a app. O [cliente TypeScript gerado do schema](drf-advanced.md#cliente-typescript-tipado-a-partir-do-schema)
é regenerado **no mesmo PR**, e o `typecheck` do frontend aponta cada tela que
ainda usa o nome velho. Se backend e frontend vão em PRs separados, existe um
intervalo em que `main` está quebrada.

!!! warning "Nomes de componentes OpenAPI colidem"
    Dois serializers chamados `ImportPreview` em apps diferentes viram **um**
    componente no schema, e o cliente gerado fica errado. Ao renomear, ponha o
    domínio na frente quando houver risco: `StoreImportPreview`.

#### A receita de cada app

1. Renomear no código: modelos, enums, services, selectors, views,
   serializers, admin, tasks, testes, comandos — e os call sites das outras apps.
2. Escrever a migração **à mão**: constraints removidas → `RenameModel` →
   `RenameField` → índices com `SeparateDatabaseAndState` → `AlterField` →
   `AlterModelOptions` → constraints recriadas → `RunPython` de valores e de
   permissões.
3. Nunca editar migrações antigas. Nunca importar código da app numa migração.
4. Verificar: `makemigrations --check --dry-run`, `migrate` num banco limpo, ida
   e volta num banco semeado, suíte completa, lint, `lint-imports`, e o
   `typecheck` + testes do frontend com o cliente regenerado.

!!! quote "📖 Na documentação oficial"
    - [Migration operations](https://docs.djangoproject.com/en/stable/ref/migration-operations/)
      — `RenameModel`, `RenameField`, `RenameIndex`, `SeparateDatabaseAndState`, `RunPython`
    - [Writing migrations](https://docs.djangoproject.com/en/stable/howto/writing-migrations/)
    - [Permissions and authorization](https://docs.djangoproject.com/en/stable/topics/auth/default/#permissions-and-authorization)

Renomear o banco é metade do trabalho: URLs de webhook, tasks do Celery, chaves de cache e variáveis de ambiente também são nomes, e quebram de outro jeito. Veja [Nomes que são contratos](naming-contracts.md).

## Recapitulando

- **`makemigrations` adivinha renames** e às vezes adivinha errado: `Remove` +
  `Add` ou `Delete` + `Create` apagam dados. Migração de rename se escreve à
  mão; o `--check --dry-run` só confere.
- **Constraints**: remova com o nome velho no começo, recrie com o nome novo no
  fim.
- **Índices**: `SeparateDatabaseAndState` com `RenameIndex` no banco e
  `RemoveIndex` + `AddIndex` no estado — renomeia em vez de reconstruir.
- **Permissões**: o `RenameModel` renomeia o `ContentType`, não os codenames.
  Um `RunPython` reversível move os codenames e preserva grupos e usuários.
- **Valores de choices**: `RunPython` com dicionário e inversa, sempre
  `apps.get_model()`, incluindo as cópias do valor (transições, auditoria). No
  Postgres, `SET CONSTRAINTS ALL IMMEDIATE` depois dos `UPDATE`.
- **Membro, valor e rótulo** são independentes: o membro vai para inglês, o
  rótulo fica na língua do produto, e o valor muda só quando ninguém de fora
  depende dele.
- **Prove a volta**: ida, volta e ida num banco descartável com cada valor e
  cada permissão — de preferência como teste.
- **Em escala**: glossário primeiro, um PR por app na ordem do grafo de
  imports, o modelo base sozinho e cedo, PRs empilhados, API e cliente gerado
  no mesmo PR.
