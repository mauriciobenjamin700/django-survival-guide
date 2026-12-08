# Brasil: CPF, CNPJ, telefone, datas, reais e acentos

Todo sistema brasileiro esbarra nas mesmas coisas: CPF com e sem ponto, CNPJ
que agora pode ter **letra**, telefone com e sem DDD, data em `dd/mm/aaaa`,
`R$ 1.234,56` com vírgula, e nome com acento que precisa virar busca ou nome
de arquivo. O [Stack de produção](../libs/production-stack.md#7-brasil-documentos-telefone-e-texto)
lista as libs; esta página mostra como usá-las sem cair nas armadilhas que
aparecem em produção.

São seis receitas, todas no blog do `example/`: o blog passou a **pagar
autores convidados**, e com isso ganhou CPF, CNPJ, CEP, telefone, valores em
reais e relatórios mensais.

!!! quote "Pensa como criança 🧒"
    Pensa numa **caixa de correio**. A carta chega com o endereço escrito de
    mil jeitos: com ponto, sem ponto, letra de forma, letra cursiva. O
    carteiro primeiro **passa a limpo** (normaliza), guarda tudo no mesmo
    formato, e só na hora de entregar escreve bonito de novo (formata). E
    dinheiro ele conta em **moedinhas de um centavo**, nunca em pedaço de
    moeda, para no fim do dia a conta fechar certinho.

## Caso de uso

Os autores convidados do blog agora recebem por post publicado. O financeiro
pede:

- **CPF** (pessoa física) ou **CNPJ** (empresa), **CEP** e **UF** de cada
  autor, validados;
- um **telefone** para contato por WhatsApp;
- o relatório dos posts publicados **no mês passado**;
- valores mostrados como `R$ 1.234,50` e digitados do mesmo jeito;
- o nome do PDF do recibo sem acento;
- o cachê de um post com três coautores dividido **sem sumir centavo**.

## Receitas

### 1. django-localflavor — CPF, CNPJ, CEP e UF

!!! quote "📖 Documentação oficial"
    <https://django-localflavor.readthedocs.io/en/latest/localflavor/br.html>

O `localflavor.br` traz campos de model e de formulário com validação de
dígito verificador. O que ele **não** faz é decidir em que formato o valor é
guardado: isso é seu.

```bash
uv add django-localflavor
```

```python
# config/settings.py
INSTALLED_APPS += ["localflavor"]
```

Primeiro, uma forma canônica para os documentos:

```python
# apps/core/documents.py
import re

NOT_DOCUMENT_CHAR: re.Pattern[str] = re.compile(r"[^0-9A-Z]")


def canonical_document(value: str) -> str:
    """Reduce a CPF or CNPJ to the single form stored in the database.

    Uppercase, without dots, slashes, dashes or spaces. Letters are kept on
    purpose: new CNPJs may be alphanumeric in their first twelve positions.

    Args:
        value: The document as typed, formatted or not.

    Returns:
        Only the digits and uppercase letters, e.g. ``"12345678909"``.
    """
    return NOT_DOCUMENT_CHAR.sub("", value.upper())


def format_cpf(cpf: str) -> str:
    """Format a canonical CPF for display.

    Args:
        cpf: Eleven digits, as returned by :func:`canonical_document`.

    Returns:
        The CPF as ``"123.456.789-09"``.
    """
    return f"{cpf[:3]}.{cpf[3:6]}.{cpf[6:9]}-{cpf[9:]}"


def format_cnpj(cnpj: str) -> str:
    """Format a canonical CNPJ, numeric or alphanumeric, for display.

    Args:
        cnpj: Fourteen characters, as returned by :func:`canonical_document`.

    Returns:
        The CNPJ as ``"12.ABC.345/01DE-35"``.
    """
    return f"{cnpj[:2]}.{cnpj[2:5]}.{cnpj[5:8]}/{cnpj[8:12]}-{cnpj[12:]}"
```

Depois, o model que usa os campos e normaliza antes de gravar:

```python
# apps/blog/models.py
from typing import Any

from django.db import models
from django.db.models import Q
from localflavor.br.models import (
    BRCNPJField,
    BRCPFField,
    BRPostalCodeField,
    BRStateField,
)

from apps.core.documents import canonical_document


class PayoutProfile(models.Model):
    """Who receives a guest author's fee, and where they live.

    Attributes:
        author (Author): The author being paid.
        cpf (str): The person's CPF, stored with digits only.
        cnpj (str): The company's CNPJ, stored uppercase without punctuation.
        postal_code (str): The CEP, always as ``00000-000``.
        state (str): The two-letter state code, e.g. ``"SP"``.
    """

    author = models.OneToOneField(
        "blog.Author", on_delete=models.CASCADE, related_name="payout_profile"
    )
    cpf = BRCPFField(blank=True)
    cnpj = BRCNPJField(blank=True)
    postal_code = BRPostalCodeField(blank=True)
    state = BRStateField(blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["cpf"], condition=~Q(cpf=""), name="unique_payout_cpf"
            ),
        ]

    def clean(self) -> None:
        """Canonicalize the documents before uniqueness is validated.

        ``full_clean()`` runs the field validators on the typed value first,
        then this method, then the unique checks, so the checks compare the
        canonical form.
        """
        super().clean()
        self.cpf = canonical_document(self.cpf)
        self.cnpj = canonical_document(self.cnpj)

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Canonicalize again for code paths that never call ``full_clean()``.

        Args:
            *args: Positional arguments forwarded to ``Model.save``.
            **kwargs: Keyword arguments forwarded to ``Model.save``.
        """
        self.cpf = canonical_document(self.cpf)
        self.cnpj = canonical_document(self.cnpj)
        super().save(*args, **kwargs)
```

No shell, o resultado:

```text
>>> profile = PayoutProfile(author=author, cpf="123.456.789-09",
...                         cnpj="12.abc.345/01de-35", postal_code="01310-100", state="SP")
>>> profile.full_clean(); profile.save()
>>> profile.cpf, profile.cnpj
('12345678909', '12ABC34501DE35')
>>> format_cnpj(profile.cnpj)
'12.ABC.345/01DE-35'
```

!!! danger "O campo aceita os dois formatos, e guarda os dois"
    `BRCPFField` valida tanto `123.456.789-09` quanto `12345678909`, e grava
    **o que foi digitado**. Sem normalizar, o mesmo CPF entra duas vezes, a
    `UniqueConstraint` não pega, e o `filter(cpf=...)` acha um e não acha o
    outro. Escolha **uma** forma canônica (só dígitos) e formate só na tela.
    O CEP é o contrário: `BRPostalCodeField` **exige** `00000-000`, então ali
    a forma canônica já vem com hífen.

!!! warning "CNPJ alfanumérico: guarde como texto, nunca como número"
    A Receita Federal passou a emitir, a partir de julho de 2026, CNPJs com
    **letras** nas doze primeiras posições (os dois dígitos verificadores
    continuam numéricos). O `django-localflavor` aceita o novo formato desde a
    versão **5.1**; versões antigas recusam um CNPJ válido. Coluna
    `BigIntegerField` para CNPJ quebra duas vezes: perde o zero à esquerda e
    não cabe letra. E sempre passe para **maiúsculas** antes de validar: o
    validador só reconhece `A-Z`.

!!! tip "Valide, não só formate"
    Máscara no front (`000.000.000-00`) só garante o formato. O dígito
    verificador quem confere é o validador do campo: `111.111.111-11` tem
    cara de CPF e é recusado. Para regras próprias em cima disso, veja
    [Validators](../referencia/validators.md).

Combina com: [Validators](../referencia/validators.md), formulários com
`BRCPFField`/`BRCNPJField` de `localflavor.br.forms`, e a receita de texto
(normalização) mais abaixo.

### 2. django-phonenumber-field + phonenumbers — telefone em E.164

!!! quote "📖 Documentação oficial"
    django-phonenumber-field: <https://django-phonenumber-field.readthedocs.io/en/latest/> ·
    phonenumbers: <https://pypi.org/project/phonenumbers/>

O `phonenumbers` é o port Python da biblioteca de telefones do Google: sabe
o plano de numeração de cada país. O `django-phonenumber-field` usa essa lib
num campo que grava sempre no padrão internacional **E.164**
(`+5511987654321`).

```bash
uv add "django-phonenumber-field[phonenumberslite]"
```

```python
# config/settings.py
INSTALLED_APPS += ["phonenumber_field"]

PHONENUMBER_DEFAULT_REGION: str = "BR"
```

No model, o campo é uma linha: `phone = PhoneNumberField(blank=True)`, de
`phonenumber_field.modelfields`. No formulário de contato do autor:

```python
# apps/blog/forms.py
from django import forms
from phonenumber_field.formfields import PhoneNumberField


class GuestAuthorContactForm(forms.Form):
    """Collect how the editors reach a guest author.

    Attributes:
        name (str): The author's name.
        phone (PhoneNumber): Parsed with Brazil as the default region, so
            ``(11) 98765-4321`` is accepted without the ``+55``.
    """

    name = forms.CharField(max_length=80)
    phone = PhoneNumberField(region="BR")
```

E, fora de formulário (importação de planilha, login por telefone, link de
WhatsApp), a mesma normalização na mão:

```python
# apps/core/phones.py
import phonenumbers


def normalize_br_phone(raw: str) -> str | None:
    """Turn a phone number typed the Brazilian way into E.164.

    Args:
        raw: The number as typed, e.g. ``"(11) 98765-4321"``.

    Returns:
        ``"+5511987654321"``, or ``None`` when it is not a valid number.
    """
    try:
        number = phonenumbers.parse(raw, "BR")
    except phonenumbers.NumberParseException:
        return None
    if not phonenumbers.is_valid_number(number):
        return None
    return phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.E164)


def whatsapp_link(e164: str) -> str:
    """Build a WhatsApp click-to-chat link.

    Args:
        e164: A number in E.164, as stored by ``PhoneNumberField``.

    Returns:
        The ``wa.me`` link, which takes the number without the ``+``.
    """
    return f"https://wa.me/{e164.removeprefix('+')}"
```

```text
>>> normalize_br_phone("(11) 98765-4321")
'+5511987654321'
>>> normalize_br_phone("123") is None
True
>>> whatsapp_link("+5511987654321")
'https://wa.me/5511987654321'
```

!!! warning "Busque pelo mesmo formato que grava"
    O banco tem `+5511987654321`; a pessoa digita `11 98765-4321`. Um
    `filter(phone=texto_digitado)` nunca acha. Toda busca por telefone (login
    por telefone, deduplicação, webhook do WhatsApp) passa **antes** pelo
    `normalize_br_phone`. É o mesmo princípio do backend de login por e-mail
    **ou** username da [Segurança do login](login-security.md).

!!! tip "`is_valid_number`, não `is_possible_number`"
    `is_possible_number` só confere o tamanho. `is_valid_number` confere se
    o DDD e o prefixo existem no plano de numeração. Para cadastro, use o
    válido.

!!! tip "`phonenumberslite` basta para validar"
    O extra `phonenumberslite` traz só os metadados de numeração. Se precisar
    de operadora, fuso ou região geográfica do número, troque pelo extra
    `phonenumbers` (pacote maior).

Combina com: [Segurança do login](login-security.md) (login por telefone) e
o [Libs de dados](../libs/data-libs.md) (onde o campo aparece no catálogo).

### 3. python-dateutil — "mês passado" e datas em `dd/mm`

!!! quote "📖 Documentação oficial"
    <https://dateutil.readthedocs.io/en/stable/>

`timedelta` só conhece dias, horas e segundos. "Um mês" não é 30 dias, e é
aí que o `relativedelta` entra. O `parser` lê datas em formatos variados.

```bash
uv add python-dateutil
```

```python
# apps/blog/periods.py
from datetime import date, datetime

from dateutil import parser
from dateutil.relativedelta import relativedelta
from django.db.models import QuerySet
from django.utils import timezone

from apps.blog.models import Post


def previous_month(today: date) -> tuple[date, date]:
    """Return the first and last day of the month before ``today``.

    ``relativedelta(day=31)`` means "day 31, or the last day the month
    has", so February, April and leap years need no special case.

    Args:
        today: Any day of the current month.

    Returns:
        A ``(first_day, last_day)`` pair, both inclusive.
    """
    first = today.replace(day=1) - relativedelta(months=1)
    return first, first + relativedelta(day=31)


def posts_published_last_month() -> QuerySet[Post]:
    """Select the posts for the monthly newsletter.

    Returns:
        The posts published during the previous calendar month, in the
        project's time zone.
    """
    first, last = previous_month(timezone.localdate())
    return Post.objects.published().filter(published_at__date__range=(first, last))


def parse_br_datetime(text: str) -> datetime:
    """Read a date written the Brazilian way, day before month.

    Args:
        text: A date such as ``"03/04/2026 14:30"`` (3 April).

    Returns:
        An aware datetime in the current time zone.
    """
    value = parser.parse(text, dayfirst=True)
    if timezone.is_naive(value):
        value = timezone.make_aware(value)
    return value
```

```text
>>> previous_month(date(2026, 3, 15))
(datetime.date(2026, 2, 1), datetime.date(2026, 2, 28))
>>> previous_month(date(2026, 1, 10))
(datetime.date(2025, 12, 1), datetime.date(2025, 12, 31))
>>> date(2026, 1, 31) + relativedelta(months=1)
datetime.date(2026, 2, 28)
```

!!! danger "`parser.parse("03/04/2026")` é 4 de março"
    O padrão do `dateutil` é **mês primeiro**, o formato americano. Sem
    `dayfirst=True`, toda data brasileira com dia até 12 é lida trocada, e
    sem erro nenhum: só fica errada. Quando o formato é **conhecido**, prefira
    `datetime.strptime(texto, "%d/%m/%Y")`, que falha alto em vez de
    adivinhar. Use o `parser` para entrada heterogênea (APIs de terceiros,
    planilhas), e sempre com `dayfirst=True`.

!!! warning "O `parser` devolve datetime *naive*"
    Sem fuso no texto, o resultado é naive. Com `USE_TZ = True`, gravar isso
    num `DateTimeField` dá `RuntimeWarning` e o Django assume UTC: 14:30 de
    Brasília vira 11:30. O `make_aware` acima usa o fuso do projeto: para um
    sistema brasileiro, `TIME_ZONE = "America/Sao_Paulo"`.

!!! tip "`date + relativedelta(months=1)` não estoura o mês"
    31 de janeiro + 1 mês dá 28 (ou 29) de fevereiro, não 3 de março. Para
    "vence todo dia 31", guarde o **dia desejado** e recalcule a partir dele;
    somar mês em cima do resultado anterior vai encolhendo (31 → 28 → 28).

Combina com: [Agregação e group by](../referencia/aggregation-groupby.md)
(relatório por mês) e [Tarefas](../referencia/tasks.md) (rodar o relatório
todo dia 1).

### 4. babel — `R$ 1.234,56` na tela e de volta

!!! quote "📖 Documentação oficial"
    <https://babel.pocoo.org/en/latest/>

O Django formata números conforme o idioma **ativo no request**. Em e-mail,
PDF, tarefa do Celery ou comando de management, não há request. O `babel`
formata e lê números, moedas e datas com o locale **explícito**.

```bash
uv add babel
```

```python
# apps/core/formatting.py
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from babel.dates import format_date
from babel.numbers import NumberFormatError, format_currency, parse_decimal

LOCALE: str = "pt_BR"


def format_brl(cents: int) -> str:
    """Format an amount in centavos as Brazilian reais.

    Args:
        cents: The amount in centavos, e.g. ``123450``.

    Returns:
        ``"R$ 1.234,50"``, with a non-breaking space (U+00A0) after ``R$``.
    """
    return format_currency(Decimal(cents) / 100, "BRL", locale=LOCALE)


def parse_brl(text: str) -> int | None:
    """Read an amount typed in the Brazilian format and return centavos.

    ``strict=True`` refuses ambiguous input such as ``"1,234.56"``, which
    the lenient mode silently reads as ``1.23456``.

    Args:
        text: What the person typed, e.g. ``"R$ 1.234,56"``.

    Returns:
        The amount in centavos, or ``None`` when the text is not a
        well-formed amount. Never ``0`` for bad input: zero is a real amount.
    """
    cleaned = text.replace("R$", "").replace("\xa0", " ").strip()
    if not cleaned:
        return None
    try:
        amount = parse_decimal(cleaned, locale=LOCALE, strict=True)
    except NumberFormatError:
        return None
    return int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def format_long_date(day: date) -> str:
    """Write a date in full, the way it goes in a letter or a PDF.

    Args:
        day: The date to format.

    Returns:
        For example ``"8 de dezembro de 2026"``.
    """
    return format_date(day, format="long", locale=LOCALE)
```

```text
>>> format_brl(123450)
'R$\xa01.234,50'
>>> parse_brl("R$ 1.234,56")
123456
>>> parse_brl("1,234.56") is None
True
>>> format_long_date(date(2026, 12, 8))
'8 de dezembro de 2026'
```

!!! danger "Sem `strict=True`, o `parse_decimal` erra calado"
    No modo padrão, `parse_decimal("1,234.56", locale="pt_BR")` devolve
    `1.23456`, e `parse_decimal("564.6395", locale="pt_BR")` devolve
    `5646395`: o ponto vira separador de milhar e o número muda de grandeza
    sem exceção nenhuma. Isso acontece de verdade quando um integrador manda
    o valor no formato americano. Com `strict=True`, os dois levantam
    `NumberFormatError` e você decide.

!!! warning "O espaço depois do `R$` não é um espaço"
    O babel usa **espaço inquebrável** (`\xa0`) entre o símbolo e o número.
    Um teste com `assertEqual(format_brl(100), "R$ 1,00")` falha mesmo com a
    tela "igual". Compare com `"R$\xa01,00"`, e na leitura troque o `\xa0`
    como o `parse_brl` faz.

!!! tip "`"1.234"` é mil duzentos e trinta e quatro"
    Em `pt_BR`, o ponto é separador de milhar: `parse_brl("1.234")` dá
    `123400` centavos. Se a sua entrada pode vir com ponto decimal, recuse em
    vez de adivinhar, e mostre a forma esperada no campo.

Combina com: a receita 6 (centavos inteiros), [i18n](../referencia/i18n.md)
(para o texto da interface) e [Geração de arquivos](../referencia/file-generation.md)
(PDFs e planilhas sem request).

### 5. unidecode (e alternativas) — acento fora, com cuidado com a licença

!!! quote "📖 Documentação oficial"
    unidecode: <https://pypi.org/project/Unidecode/> ·
    anyascii: <https://pypi.org/project/anyascii/>

Tirar acento serve para três coisas diferentes, e cada uma pede uma
ferramenta: **slug** (o Django já resolve), **chave de busca** (a stdlib
resolve) e **transliterar tudo para ASCII** (aí entra uma lib).

```bash
uv add unidecode
```

```python
# apps/core/text.py
import unicodedata

from unidecode import unidecode


def search_key(text: str) -> str:
    """Build an accent- and case-insensitive key for comparisons.

    Uses only the standard library: decompose, drop the combining marks,
    casefold. Characters with no accent to remove (``ß``, ``北``) survive.

    Args:
        text: Any text, e.g. a tag name.

    Returns:
        For example ``"acao"`` for ``"Ação"``.
    """
    decomposed = unicodedata.normalize("NFKD", text)
    stripped = "".join(char for char in decomposed if not unicodedata.combining(char))
    return stripped.casefold()


def ascii_filename(title: str) -> str:
    """Transliterate a title into plain ASCII for a file name.

    Unlike :func:`search_key`, every character becomes ASCII, including
    non-Latin scripts and symbols.

    Args:
        title: A post title.

    Returns:
        For example ``"Sao Paulo -- Strasse.pdf"``.
    """
    return f"{unidecode(title)}.pdf"
```

```text
>>> search_key("Ação")
'acao'
>>> ascii_filename("São Paulo — Straße")
'Sao Paulo -- Strasse.pdf'
>>> from django.utils.text import slugify
>>> slugify("São Paulo — Ação")
'sao-paulo-acao'
```

!!! danger "`unidecode` é GPL"
    O `Unidecode` é licenciado **GPLv2+**. Se o seu software é **distribuído**
    (pacote publicado, app instalado no cliente, entrega on-premise), a GPL
    pode alcançar o seu código. Para um serviço que só roda no seu servidor o
    risco costuma ser menor, mas é decisão do jurídico, não do dev. As
    alternativas: **`anyascii`** (licença ISC, permissiva, mesma ideia) e
    **`text-unidecode`** (dupla licença Artistic/GPL, usada pelo
    `python-slugify`). Para só tirar acento de português, a stdlib basta,
    como no `search_key`.

!!! tip "Slug não precisa de lib"
    O `slugify` do Django já decompõe e descarta os acentos: `"Ação"` vira
    `acao`. O que ele faz com letra sem decomposição (`ß`) é **descartar**:
    `"Straße"` vira `strae`. Se o blog tiver títulos assim, transliterar com
    `unidecode`/`anyascii` antes do `slugify` dá `strasse`.

!!! warning "Busca no banco é outra conversa"
    `search_key` resolve comparação **em Python**. Para `WHERE` sem acento no
    PostgreSQL, use a extensão `unaccent` (ver
    [Busca no Postgres](../referencia/search-postgres.md)) ou grave a chave
    numa coluna indexada.

Combina com: o `SluggedModel` do `apps/core` (slug dos posts e tags) e
[Busca no Postgres](../referencia/search-postgres.md).

### 6. Dinheiro em centavos inteiros — um padrão, não uma lib

!!! quote "📖 Documentação oficial"
    `decimal` (stdlib): <https://docs.python.org/3/library/decimal.html>

Dinheiro em `float` erra: `0.1 + 0.2` dá `0.30000000000000004` e `19.9 * 3`
dá `59.699999999999996`. O padrão mais simples e robusto é guardar
**centavos em inteiro**: R$ 1.234,50 vira `123450`. Soma, subtração e
comparação ficam exatas, e o gateway de pagamento quase sempre já fala
centavos.

No model, um inteiro grande e um nome que não deixa dúvida:
`amount_cents = models.PositiveBigIntegerField(help_text="Valor em centavos de real.")`.
As contas ficam num módulo só:

```python
# apps/core/money.py
BASIS_POINTS_PER_UNIT: int = 10_000


def split_cents(total: int, parts: int) -> list[int]:
    """Split an amount into parts that always add back up to the total.

    The leftover centavos go one each to the first parts, so no centavo is
    created or lost: ``split_cents(10000, 3)`` is ``[3334, 3333, 3333]``.

    Args:
        total: The amount in centavos.
        parts: How many shares; must be positive.

    Returns:
        The shares, largest first.

    Raises:
        ValueError: When ``parts`` is zero or negative.
    """
    if parts <= 0:
        raise ValueError("parts must be positive")
    base, remainder = divmod(total, parts)
    return [base + 1 if index < remainder else base for index in range(parts)]


def apply_rate(cents: int, basis_points: int) -> int:
    """Apply a rate with integer arithmetic, rounding half up.

    One basis point is 0.01%, so 12.5% is ``1250``. Python's ``round()``
    rounds half to even, which surprises people reading a receipt; this
    rounds 0.5 centavo up.

    Args:
        cents: A non-negative amount in centavos.
        basis_points: The rate in basis points.

    Returns:
        The resulting amount in centavos.
    """
    return (cents * basis_points * 2 + BASIS_POINTS_PER_UNIT) // (
        BASIS_POINTS_PER_UNIT * 2
    )


def to_decimal_string(cents: int) -> str:
    """Render centavos the way machines read money: ``"1234.50"``.

    For JSON, CSV exports and ``schema.org`` markup. Never shown to people:
    for them, use the ``pt_BR`` formatting.

    Args:
        cents: The amount in centavos.

    Returns:
        The amount with a dot and exactly two decimals.
    """
    sign = "-" if cents < 0 else ""
    whole, fraction = divmod(abs(cents), 100)
    return f"{sign}{whole}.{fraction:02d}"
```

```text
>>> split_cents(10000, 3)
[3334, 3333, 3333]
>>> apply_rate(10000, 1250)
1250
>>> to_decimal_string(123450)
'1234.50'
>>> format_brl(123450)
'R$\xa01.234,50'
```

!!! danger "Dividir e arredondar cada parte perde centavo"
    R$ 100,00 para três coautores: `round(100 / 3, 2)` dá `33.33` para cada
    um, total `99.99`. Sumiu um centavo, e a conciliação bancária não fecha.
    `split_cents` distribui o resto (`[3334, 3333, 3333]`) e a soma é sempre
    o total. Tem teste para isso: `sum(split_cents(total, n)) == total`.

!!! warning "`round()` do Python arredonda para o par"
    `round(2.5)` é `2` e `round(3.5)` é `4` (*banker's rounding*). Num recibo,
    a pessoa espera "meio centavo sobe". Com inteiros, `apply_rate` faz
    half-up explícito; com `Decimal`, use `quantize(..., rounding=ROUND_HALF_UP)`,
    como o `parse_brl` da receita 4.

!!! tip "Entrada inválida é `None`, não zero"
    Uma função que lê valor digitado devolve `None` quando não entendeu.
    Devolver `0` faz um filtro "preço até R$ xx" com texto lixo virar
    "grátis", e zero é um valor **válido**. O `parse_brl` segue essa regra.

!!! tip "Duas saídas, nunca uma só"
    Pessoas leem `R$ 1.234,50` (`format_brl`); máquinas leem `"1234.50"`
    (`to_decimal_string`). Nunca desfaça a string formatada para tirar a
    vírgula: gere a forma de máquina direto dos centavos.

Combina com: babel (receita 4) para exibir e ler, e
[Pagamentos com Stripe](../libs/payments-stripe.md), que também fala em
centavos. Se preferir `DecimalField`, é uma escolha válida; só nunca `float`.

## Recap

- **Documentos**: uma forma canônica (só dígitos/letras maiúsculas) no banco,
  formatação só na tela; CNPJ é **texto**, e alfanumérico exige
  `django-localflavor >= 5.1`.
- **Telefone**: grave em E.164 e normalize **toda** busca do mesmo jeito.
- **Datas**: `relativedelta` para meses, `dayfirst=True` (ou `strptime`) para
  `dd/mm`, e `make_aware` no resultado.
- **babel**: locale explícito fora do request, `strict=True` na leitura, e
  atenção ao espaço inquebrável.
- **Acentos**: `slugify` para slug, `unicodedata` para busca, lib só para
  transliterar, e confira a **licença** (`unidecode` é GPL).
- **Dinheiro**: centavos em inteiro, divisão que distribui o resto,
  arredondamento explícito, `None` para entrada inválida.

Voltar para [Receitas](index.md).
