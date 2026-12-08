# Brazil: CPF, CNPJ, phones, dates, reais and accents

Every Brazilian system trips over the same things: CPF with and without dots,
CNPJ that may now contain **letters**, phone numbers with and without the area
code, dates in `dd/mm/yyyy`, `R$ 1.234,56` with a decimal comma, and accented
names that must become a search key or a file name. The
[Production stack](../libs/production-stack.md#7-brazil-documents-phone-and-text)
lists the libraries; this page shows how to use them without falling into the
traps that show up in production.

There are six recipes, all on the blog from `example/`: the blog started
**paying guest authors**, and with that it gained CPF, CNPJ, CEP (postal
code), phone numbers, amounts in reais and monthly reports.

!!! quote "Think like a child 🧒"
    Picture a **mailbox**. Letters arrive with the address written a thousand
    ways: with dots, without dots, block letters, cursive. The mail carrier
    first **writes it out clean** (normalises), stores everything the same
    way, and only when delivering writes it nicely again (formats). And money
    is counted in **one-cent coins**, never pieces of a coin, so the sums
    close exactly at the end of the day.

## Use case

The blog's guest authors are now paid per published post. Finance asks for:

- each author's **CPF** (individual) or **CNPJ** (company), **CEP** and
  **state**, validated;
- a **phone number** for WhatsApp contact;
- the report of posts published **last month**;
- amounts shown as `R$ 1.234,50` and typed the same way;
- the receipt PDF's file name without accents;
- a post's fee split among three co-authors **without losing a centavo**.

## Recipes

### 1. django-localflavor — CPF, CNPJ, CEP and state

!!! quote "📖 Official documentation"
    <https://django-localflavor.readthedocs.io/en/latest/localflavor/br.html>

`localflavor.br` ships model and form fields that validate check digits. What
it does **not** do is decide the format the value is stored in: that is on
you.

```bash
uv add django-localflavor
```

```python
# config/settings.py
INSTALLED_APPS += ["localflavor"]
```

First, a canonical form for the documents:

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

Then the model that uses the fields and normalises before saving:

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

In the shell, the result:

```text
>>> profile = PayoutProfile(author=author, cpf="123.456.789-09",
...                         cnpj="12.abc.345/01de-35", postal_code="01310-100", state="SP")
>>> profile.full_clean(); profile.save()
>>> profile.cpf, profile.cnpj
('12345678909', '12ABC34501DE35')
>>> format_cnpj(profile.cnpj)
'12.ABC.345/01DE-35'
```

!!! danger "The field accepts both formats, and stores both"
    `BRCPFField` validates both `123.456.789-09` and `12345678909`, and stores
    **what was typed**. Without normalising, the same CPF goes in twice, the
    `UniqueConstraint` misses it, and `filter(cpf=...)` finds one and not the
    other. Pick **one** canonical form (digits only) and format only on
    screen. The CEP is the opposite: `BRPostalCodeField` **requires**
    `00000-000`, so there the canonical form already has the dash.

!!! warning "Alphanumeric CNPJ: store it as text, never as a number"
    Starting in July 2026, the Brazilian tax authority issues CNPJs with
    **letters** in the first twelve positions (the two check digits stay
    numeric). `django-localflavor` accepts the new format since version
    **5.1**; older versions reject a valid CNPJ. A `BigIntegerField` column
    for CNPJ breaks twice: it loses the leading zero and cannot hold letters.
    And always **uppercase** before validating: the validator only recognises
    `A-Z`.

!!! tip "Validate, don't just format"
    A front-end mask (`000.000.000-00`) only guarantees the shape. The check
    digit is verified by the field's validator: `111.111.111-11` looks like a
    CPF and is rejected. For your own rules on top of that, see
    [Validators](../referencia/validators.md).

Goes well with: [Validators](../referencia/validators.md), forms with
`BRCPFField`/`BRCNPJField` from `localflavor.br.forms`, and the text
(normalisation) recipe below.

### 2. django-phonenumber-field + phonenumbers — phones in E.164

!!! quote "📖 Official documentation"
    django-phonenumber-field: <https://django-phonenumber-field.readthedocs.io/en/latest/> ·
    phonenumbers: <https://pypi.org/project/phonenumbers/>

`phonenumbers` is the Python port of Google's phone library: it knows every
country's numbering plan. `django-phonenumber-field` uses it in a field that
always stores the international **E.164** format (`+5511987654321`).

```bash
uv add "django-phonenumber-field[phonenumberslite]"
```

```python
# config/settings.py
INSTALLED_APPS += ["phonenumber_field"]

PHONENUMBER_DEFAULT_REGION: str = "BR"
```

On the model, the field is one line: `phone = PhoneNumberField(blank=True)`,
from `phonenumber_field.modelfields`. On the author contact form:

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

And outside forms (spreadsheet import, login by phone, WhatsApp link), the
same normalisation by hand:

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

!!! warning "Search with the same format you store"
    The database has `+5511987654321`; the person types `11 98765-4321`. A
    `filter(phone=typed_text)` never matches. Every lookup by phone (login by
    phone, deduplication, WhatsApp webhook) goes through `normalize_br_phone`
    **first**. It is the same principle as the e-mail **or** username login
    backend in [Login security](login-security.md).

!!! tip "`is_valid_number`, not `is_possible_number`"
    `is_possible_number` only checks the length. `is_valid_number` checks
    that the area code and prefix exist in the numbering plan. For sign-up
    forms, use the valid one.

!!! tip "`phonenumberslite` is enough to validate"
    The `phonenumberslite` extra ships only the numbering metadata. If you
    need the carrier, time zone or geographic region of a number, switch to
    the `phonenumbers` extra (a bigger package).

Goes well with: [Login security](login-security.md) (login by phone) and
[Data libraries](../libs/data-libs.md) (where the field shows up in the
catalogue).

### 3. python-dateutil — "last month" and `dd/mm` dates

!!! quote "📖 Official documentation"
    <https://dateutil.readthedocs.io/en/stable/>

`timedelta` only knows days, hours and seconds. "One month" is not 30 days,
and that is where `relativedelta` comes in. The `parser` reads dates in
varied formats.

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

!!! danger "`parser.parse("03/04/2026")` is March 4"
    `dateutil` defaults to **month first**, the American format. Without
    `dayfirst=True`, every Brazilian date with a day up to 12 is read
    swapped, with no error at all: it is just wrong. When the format is
    **known**, prefer `datetime.strptime(text, "%d/%m/%Y")`, which fails
    loudly instead of guessing. Use the `parser` for heterogeneous input
    (third-party APIs, spreadsheets), and always with `dayfirst=True`.

!!! warning "The `parser` returns a *naive* datetime"
    With no time zone in the text, the result is naive. With `USE_TZ = True`,
    saving it to a `DateTimeField` raises a `RuntimeWarning` and Django
    assumes UTC: 14:30 in Brasília becomes 11:30. The `make_aware` above uses
    the project's time zone: for a Brazilian system,
    `TIME_ZONE = "America/Sao_Paulo"`.

!!! tip "`date + relativedelta(months=1)` does not overflow the month"
    January 31 + 1 month is February 28 (or 29), not March 3. For "due every
    31st", store the **desired day** and recompute from it; adding a month to
    the previous result keeps shrinking (31 → 28 → 28).

Goes well with: [Aggregation and group by](../referencia/aggregation-groupby.md)
(monthly report) and [Tasks](../referencia/tasks.md) (run the report on the
1st of every month).

### 4. babel — `R$ 1.234,56` on screen and back

!!! quote "📖 Official documentation"
    <https://babel.pocoo.org/en/latest/>

Django formats numbers according to the language **active in the request**.
In an e-mail, a PDF, a Celery task or a management command, there is no
request. `babel` formats and parses numbers, currencies and dates with an
**explicit** locale.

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

!!! danger "Without `strict=True`, `parse_decimal` fails silently"
    In the default mode, `parse_decimal("1,234.56", locale="pt_BR")` returns
    `1.23456`, and `parse_decimal("564.6395", locale="pt_BR")` returns
    `5646395`: the dot becomes a thousands separator and the number changes
    magnitude with no exception at all. This really happens when an
    integration sends the amount in the American format. With `strict=True`,
    both raise `NumberFormatError` and you decide.

!!! warning "The space after `R$` is not a space"
    Babel uses a **non-breaking space** (`\xa0`) between the symbol and the
    number. A test with `assertEqual(format_brl(100), "R$ 1,00")` fails even
    though the screen looks "the same". Compare with `"R$\xa01,00"`, and when
    parsing replace the `\xa0` as `parse_brl` does.

!!! tip "`"1.234"` is one thousand two hundred thirty-four"
    In `pt_BR`, the dot is the thousands separator: `parse_brl("1.234")`
    gives `123400` centavos. If your input may arrive with a decimal dot,
    reject it instead of guessing, and show the expected format in the field.

Goes well with: recipe 6 (integer centavos), [i18n](../referencia/i18n.md)
(for interface text) and [File generation](../referencia/file-generation.md)
(PDFs and spreadsheets without a request).

### 5. unidecode (and alternatives) — accents out, mind the licence

!!! quote "📖 Official documentation"
    unidecode: <https://pypi.org/project/Unidecode/> ·
    anyascii: <https://pypi.org/project/anyascii/>

Removing accents serves three different purposes, and each calls for a
different tool: **slugs** (Django already handles it), **search keys** (the
standard library handles it) and **transliterating everything to ASCII**
(that is where a library comes in).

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

!!! danger "`unidecode` is GPL"
    `Unidecode` is licensed **GPLv2+**. If your software is **distributed**
    (a published package, an app installed at the customer, an on-premise
    delivery), the GPL may reach your code. For a service that only runs on
    your own server the risk is usually lower, but it is a legal decision,
    not a developer's. The alternatives: **`anyascii`** (ISC licence,
    permissive, same idea) and **`text-unidecode`** (dual Artistic/GPL
    licence, used by `python-slugify`). To just strip Portuguese accents, the
    standard library is enough, as in `search_key`.

!!! tip "Slugs need no library"
    Django's `slugify` already decomposes and drops accents: `"Ação"` becomes
    `acao`. What it does with a letter that has no decomposition (`ß`) is
    **drop it**: `"Straße"` becomes `strae`. If the blog has titles like
    that, transliterating with `unidecode`/`anyascii` before `slugify` gives
    `strasse`.

!!! warning "Searching the database is another story"
    `search_key` solves comparison **in Python**. For an accent-insensitive
    `WHERE` on PostgreSQL, use the `unaccent` extension (see
    [Postgres search](../referencia/search-postgres.md)) or store the key in
    an indexed column.

Goes well with: the `SluggedModel` from `apps/core` (slugs for posts and
tags) and [Postgres search](../referencia/search-postgres.md).

### 6. Money as integer centavos — a pattern, not a library

!!! quote "📖 Official documentation"
    `decimal` (stdlib): <https://docs.python.org/3/library/decimal.html>

Money in `float` goes wrong: `0.1 + 0.2` is `0.30000000000000004` and
`19.9 * 3` is `59.699999999999996`. The simplest, most robust pattern is to
store **centavos as an integer**: R$ 1.234,50 becomes `123450`. Addition,
subtraction and comparison are exact, and payment gateways almost always
speak centavos already.

On the model, a big integer and a name that leaves no doubt:
`amount_cents = models.PositiveBigIntegerField(help_text="Amount in centavos of BRL.")`.
The arithmetic lives in a single module:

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

!!! danger "Dividing and rounding each share loses a centavo"
    R$ 100,00 for three co-authors: `round(100 / 3, 2)` gives `33.33` each,
    total `99.99`. A centavo vanished, and the bank reconciliation does not
    close. `split_cents` distributes the remainder (`[3334, 3333, 3333]`) and
    the sum is always the total. There is a test for that:
    `sum(split_cents(total, n)) == total`.

!!! warning "Python's `round()` rounds to even"
    `round(2.5)` is `2` and `round(3.5)` is `4` (*banker's rounding*). On a
    receipt, people expect "half a centavo goes up". With integers,
    `apply_rate` does explicit half-up; with `Decimal`, use
    `quantize(..., rounding=ROUND_HALF_UP)`, as `parse_brl` in recipe 4 does.

!!! tip "Invalid input is `None`, not zero"
    A function that reads a typed amount returns `None` when it did not
    understand. Returning `0` turns a "price up to R$ xx" filter with garbage
    text into "free", and zero is a **valid** amount. `parse_brl` follows
    this rule.

!!! tip "Two outputs, never just one"
    People read `R$ 1.234,50` (`format_brl`); machines read `"1234.50"`
    (`to_decimal_string`). Never undo the formatted string to strip the
    comma: build the machine form straight from the centavos.

Goes well with: babel (recipe 4) to display and parse, and
[Stripe payments](../libs/payments-stripe.md), which also speaks centavos. If
you prefer `DecimalField`, that is a valid choice; just never `float`.

## Recap

- **Documents**: one canonical form (digits/uppercase letters only) in the
  database, formatting only on screen; a CNPJ is **text**, and alphanumeric
  ones need `django-localflavor >= 5.1`.
- **Phones**: store E.164 and normalise **every** lookup the same way.
- **Dates**: `relativedelta` for months, `dayfirst=True` (or `strptime`) for
  `dd/mm`, and `make_aware` on the result.
- **babel**: an explicit locale outside the request, `strict=True` when
  parsing, and mind the non-breaking space.
- **Accents**: `slugify` for slugs, `unicodedata` for search, a library only
  to transliterate, and check the **licence** (`unidecode` is GPL).
- **Money**: integer centavos, a split that distributes the remainder,
  explicit rounding, `None` for invalid input.

Back to [Recipes](index.md).
