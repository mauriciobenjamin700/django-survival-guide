# Documents: spreadsheets, PDFs and Word

Every real system, sooner or later, has to **leave the screen**: an Excel report
for finance, a PDF to print, a Word certificate, a spreadsheet someone sends back
filled in. This page collects the recipes that solve this in Django, one library
at a time, with the traps that only show up in production.

The foundation is the reference [Generating files: PDF and CSV](../referencia/file-generation.md).
There you see `HttpResponse`, CSV and a first PDF with WeasyPrint. Here we go
further: spreadsheets with millions of rows, PDFs built in a task, digital
signatures, filled-in Word files and password-protected files. 📄

!!! quote "Think like a child 🧒"
    Picture a **stationery shop**. There is the **calculator** (pandas) to do the
    maths, the **squared notebook** (openpyxl and xlsxwriter) to write it out
    neatly, the **printer** (WeasyPrint and ReportLab) to get the page out, the
    **stapler** (pypdf) to join pages, the **magnifying glass** (pdfminer) to read
    what someone else wrote, the **notarised stamp** (pyHanko) and the **form
    with blanks** (docxtpl). Each recipe is one of those tools. You don't need
    them all: grab the one the request calls for.

## Use case

The blog in the `example/` project (`Post`, `Author`, `Tag`, `Comment`) has grown,
and the editorial team arrived with a list:

- "I want to know **how many posts each author published per month**."
- "I need to **export every post** to Excel, even if there are 300 thousand."
- "Guest authors want to **import posts from a spreadsheet**."
- "Every published post becomes a **PDF** with the blog's look."
- "For the event, print **cards with a QR code** for each post."
- "Merge the month's PDFs into an **edition** with a cover and bookmarks."
- "An author sent the draft **as a PDF**. Can we reuse the text?"
- "The official PDF of a post needs a **digital signature**."
- "Generate the **author of the month certificate** from marketing's Word template."
- "The partner sends the spreadsheet **protected by a password**."
- "Authors want to write in **Markdown**."

Each request has a recipe below, in the same order.

## Recipes

The recipes follow the same convention as the rest of the guide: the code lives
in `apps/blog/`, functions take and return `bytes` (easy to test and to save to
[storage](../referencia/storages.md)), and the caller decides whether to answer
within the request or in a task.

!!! tip "A rule for the whole page"
    A small file (one PDF, one certificate) can go straight out of the view. A
    large file (a full export, the monthly edition) goes to a
    [task](../referencia/tasks.md) that saves it to storage and notifies the
    user. The xlsxwriter recipe shows the full path.

### 1. pandas — analysis, not formatting

!!! quote "📖 Official documentation"
    [pandas.pydata.org/docs](https://pandas.pydata.org/docs/)

pandas is great for **questions about data**: grouping, pivoting, joining. The
"posts per author per month" request becomes a pivot table in a few lines.

```bash
uv add pandas
```

No settings. The ORM fetches only the columns needed and pandas does the pivot:

```python
# apps/blog/reports.py
import pandas as pd
from django.conf import settings

from apps.blog.models import Post

COLUMNS: list[str] = ["author", "published_at"]


def posts_per_author_per_month() -> pd.DataFrame:
    """Count published posts per author and per month.

    The ORM fetches only the two columns the analysis needs; pandas does the
    pivot, which is awkward to express in SQL across databases.

    Returns:
        One row per author name and one ``YYYY-MM`` column per month, holding
        post counts. Empty when nothing is published yet.
    """
    rows = Post.objects.published().values_list("author__display_name", "published_at")
    frame = pd.DataFrame.from_records(list(rows), columns=COLUMNS)
    if frame.empty:
        return frame
    local = pd.to_datetime(frame["published_at"], utc=True).dt.tz_convert(
        settings.TIME_ZONE
    )
    frame["month"] = local.dt.strftime("%Y-%m")
    return frame.pivot_table(
        index="author",
        columns="month",
        values="published_at",
        aggfunc="count",
        fill_value=0,
    )
```

```text
month   2026-11  2026-12
author
Ana           3        1
Bruno         0        2
```

!!! tip "The database aggregates, pandas pivots"
    If the question is "how many per author", an `annotate(Count(...))` solves it
    in the database without fetching a single row (see
    [Aggregation and group by](../referencia/aggregation-groupby.md)). pandas
    wins when the final shape is a **cross table**, a moving average or a join
    between different sources.

!!! warning "pandas is not a formatting tool"
    In large projects it is common to see `df.to_excel(...)` in dozens of places,
    each with its own copied `add_format`. The result: spreadsheets with
    different styles and a whole DataFrame in memory just to write rows. Use
    pandas to **compute**; to **write** the final spreadsheet, use xlsxwriter
    (recipe 3).

!!! danger "Timezone-aware dates break the export"
    Excel has no time zones. `df.to_excel(...)` with a timezone-aware column
    raises `ValueError: Excel does not support datetimes with timezones`. Convert
    to the local zone and only then drop the zone
    (`.dt.tz_convert(...).dt.tz_localize(None)`), or the time comes out in UTC.

!!! tip "Reading outside spreadsheets: `dtype=str`"
    `pd.read_excel(file, dtype=str)` keeps leading zeros (postal codes, tax IDs,
    product codes). Without it, `"01310-100"` may become a number and lose the
    zero.

**Pairs well with:** xlsxwriter (to write the result), [Aggregation and group
by](../referencia/aggregation-groupby.md).

### 2. openpyxl — read and edit existing spreadsheets

!!! quote "📖 Official documentation"
    [openpyxl.readthedocs.io](https://openpyxl.readthedocs.io/en/stable/)

openpyxl **opens** `.xlsx` files, something xlsxwriter cannot do. It is the
**import** library: the author downloads a template, fills it in and sends it
back.

```bash
uv add openpyxl
```

Two functions: one builds the template (with a comment explaining each column and
an example row), the other reads the uploaded file and creates the posts.

```python
# apps/blog/imports.py
import io
import zipfile
from dataclasses import dataclass, field
from typing import IO, Any

from django.db import transaction
from openpyxl import Workbook, load_workbook
from openpyxl.comments import Comment
from openpyxl.styles import Font
from openpyxl.utils.exceptions import InvalidFileException

from apps.blog.models import Author, Post, Tag

COLUMNS: tuple[tuple[str, str], ...] = (
    ("title", "Post title, up to 200 characters."),
    ("body", "Post text."),
    ("tags", "Comma-separated tags. May be empty."),
)


class PostImportError(ValueError):
    """Raised when an uploaded spreadsheet cannot be imported."""


@dataclass(frozen=True)
class PostRow:
    """One post read from the spreadsheet.

    Attributes:
        title: The post title.
        body: The post body.
        tags: Tag names, already split and stripped.
    """

    title: str
    body: str
    tags: list[str] = field(default_factory=list)


def build_import_template() -> bytes:
    """Build the ``.xlsx`` template users download before an import.

    The header carries a comment explaining each column and the second row is
    an example, so nobody has to read a manual to fill it in.

    Returns:
        The template workbook as bytes.
    """
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Posts"
    sheet.append([name for name, _ in COLUMNS])
    sheet.append(["My first post", "Hello, world!", "django, python"])
    for index, (_, help_text) in enumerate(COLUMNS, start=1):
        cell = sheet.cell(row=1, column=index)
        cell.font = Font(bold=True)
        cell.comment = Comment(help_text, "Blog")
        sheet.column_dimensions[cell.column_letter].width = 30
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _text(values: tuple[Any, ...], position: int) -> str:
    """Return a cell as stripped text, tolerating short rows.

    Args:
        values: The row values, as yielded by ``iter_rows(values_only=True)``.
        position: The 0-based column position.

    Returns:
        The cell text, or an empty string when the cell is missing or empty.
    """
    if position >= len(values) or values[position] is None:
        return ""
    return str(values[position]).strip()


def read_post_rows(file: IO[bytes]) -> list[PostRow]:
    """Read posts from the first sheet of an uploaded ``.xlsx``.

    Args:
        file: The uploaded file, opened in binary mode.

    Returns:
        One :class:`PostRow` per non-empty row; ``[]`` when only the header is
        there.

    Raises:
        PostImportError: The file is not a readable ``.xlsx`` or misses a
            required column.
    """
    try:
        workbook = load_workbook(file, read_only=True, data_only=True)
    except (InvalidFileException, zipfile.BadZipFile, KeyError) as error:
        raise PostImportError("Could not open the file. Save it as .xlsx.") from error
    try:
        rows = workbook.worksheets[0].iter_rows(values_only=True)
        header = [str(value or "").strip().lower() for value in next(rows, ())]
        missing = [name for name, _ in COLUMNS if name not in header]
        if missing:
            raise PostImportError(f"Missing columns: {', '.join(missing)}.")
        title, body, tags = (header.index(name) for name, _ in COLUMNS)
        return [
            PostRow(
                title=_text(values, title),
                body=_text(values, body),
                tags=[t.strip() for t in _text(values, tags).split(",") if t.strip()],
            )
            for values in rows
            if any(value is not None for value in values)
        ]
    finally:
        workbook.close()


@transaction.atomic
def import_posts(file: IO[bytes], author: Author) -> list[Post]:
    """Create draft posts from an uploaded spreadsheet.

    Args:
        file: The uploaded ``.xlsx``.
        author: The author the new posts belong to.

    Returns:
        The created posts, in spreadsheet order.
    """
    posts: list[Post] = []
    for row in read_post_rows(file):
        post = Post.objects.create(title=row.title, body=row.body, author=author)
        post.tags.set([Tag.objects.get_or_create(name=name)[0] for name in row.tags])
        posts.append(post)
    return posts
```

In the view, `import_posts(request.FILES["file"], request.user.author_profile)` and
an `except PostImportError` that becomes a form error. See
[File uploads](../referencia/file-uploads.md) to validate the size first.

!!! warning "`read_only=True` keeps the file open"
    In read-only mode, openpyxl reads the spreadsheet **on demand** (using little
    memory), but keeps the file open until you call `workbook.close()`. Hence the
    `try/finally`. Without it, an import that fails halfway leaks the file.

!!! warning "`data_only=True` and formulas"
    `data_only=True` returns the **computed value** of formulas, not the text
    `=SUM(...)`. That value only exists if the file was saved by a program that
    computes (Excel, LibreOffice). A spreadsheet generated by code and never
    opened returns `None` in formula cells.

!!! tip "A friendly error, not a traceback"
    For whoever uploads, "corrupted file", "it's an old `.xls`" and "renamed a
    PDF to `.xlsx`" are the same problem. Turn every opening failure into one
    message that says what to do ("Save it as .xlsx").

!!! note "Why `create` and not `bulk_create`?"
    `bulk_create` does not call `save()`, and `save()` is where `Post` builds its
    `slug`. For a few thousand rows, `create` inside `transaction.atomic` is
    simple and correct. For more, build the slugs first and use `bulk_create`.

**Pairs well with:** msoffcrypto-tool (recipe 10, password-protected file),
[Forms](../referencia/forms.md).

### 3. xlsxwriter — large, formatted exports

!!! quote "📖 Official documentation"
    [xlsxwriter.readthedocs.io](https://xlsxwriter.readthedocs.io/)

xlsxwriter **only writes**, but it writes fast, with full formatting and, in
`constant_memory` mode, with constant memory. It is the choice for "export
everything".

```bash
uv add xlsxwriter
```

```python
# apps/blog/exports.py
import io

import xlsxwriter
from django.db.models import QuerySet
from django.utils import timezone
from xlsxwriter.format import Format
from xlsxwriter.workbook import Workbook
from xlsxwriter.worksheet import Worksheet

from apps.blog.models import Post

EXCEL_MAX_ROWS: int = 1_048_576
HEADERS: tuple[str, ...] = ("Title", "Author", "Status", "Published at", "Tags")
WIDTHS: tuple[int, ...] = (50, 25, 12, 18, 30)


def _add_sheet(workbook: Workbook, number: int, header: Format) -> Worksheet:
    """Create a worksheet with a frozen, formatted header row.

    Args:
        workbook: The workbook receiving the sheet.
        number: 1-based sheet number, used to name overflow sheets.
        header: The format applied to the header cells.

    Returns:
        The new worksheet, with the header already on row 0.
    """
    name = "Posts" if number == 1 else f"Posts ({number})"
    sheet = workbook.add_worksheet(name)
    for column, width in enumerate(WIDTHS):
        sheet.set_column(column, column, width)
    sheet.write_row(0, 0, HEADERS, header)
    sheet.freeze_panes(1, 0)
    return sheet


def export_posts_xlsx(posts: QuerySet[Post]) -> bytes:
    """Write posts to a formatted ``.xlsx`` without holding it all in memory.

    ``constant_memory`` flushes each row to disk as soon as the next one
    starts, so memory stays flat even for hundreds of thousands of posts. The
    price is that rows must be written strictly top to bottom.

    Args:
        posts: The posts to export; related rows are fetched here.

    Returns:
        The finished workbook as bytes.
    """
    output = io.BytesIO()
    workbook = xlsxwriter.Workbook(
        output, {"constant_memory": True, "remove_timezone": True}
    )
    header = workbook.add_format({"bold": True, "bg_color": "#D9EAD3", "border": 1})
    date = workbook.add_format({"num_format": "dd/mm/yyyy hh:mm"})
    rows_per_sheet = EXCEL_MAX_ROWS - 1
    queryset = posts.select_related("author").prefetch_related("tags")

    sheet = _add_sheet(workbook, 1, header)
    row = 0
    for index, post in enumerate(queryset.iterator(chunk_size=2000)):
        if index and index % rows_per_sheet == 0:
            sheet.autofilter(0, 0, row, len(HEADERS) - 1)
            sheet = _add_sheet(workbook, index // rows_per_sheet + 1, header)
            row = 0
        row += 1
        sheet.write_string(row, 0, post.title)
        sheet.write_string(row, 1, post.author.display_name)
        sheet.write_string(row, 2, post.get_status_display())
        if post.published_at:
            sheet.write_datetime(row, 3, timezone.localtime(post.published_at), date)
        sheet.write_string(row, 4, ", ".join(tag.name for tag in post.tags.all()))
    sheet.autofilter(0, 0, row, len(HEADERS) - 1)
    workbook.close()
    return output.getvalue()
```

A full export does not fit in a request. A [native Django
task](../referencia/tasks.md) builds the file and saves it to storage:

```python
# apps/blog/tasks.py
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.tasks import task
from django.utils import timezone

from apps.blog.exports import export_posts_xlsx
from apps.blog.models import Post


@task
def export_published_posts() -> str:
    """Build the published-posts spreadsheet and save it to storage.

    Returns:
        The storage name of the saved file, to build a download link later.
    """
    content = export_posts_xlsx(Post.objects.published())
    name = f"exports/posts-{timezone.now():%Y%m%d-%H%M%S}.xlsx"
    return default_storage.save(name, ContentFile(content))
```

The view calls `export_published_posts.enqueue()` and answers right away. With
[Celery](../libs/celery.md) it is the same: swap `@task` for `@shared_task` and
`.enqueue()` for `.delay()`.

!!! danger "`constant_memory` drops out-of-order rows, silently"
    In `constant_memory` mode, each row is written to disk as soon as you start
    the next one. If the code goes back and writes to an earlier row, **the data
    vanishes silently**: no exception, just an empty cell in the file. Always
    write top to bottom, one row at a time.

!!! warning "Time zones: convert before removing"
    `write_datetime` with a timezone-aware date raises `TypeError: Excel doesn't
    support timezones`. The `remove_timezone` option only **erases** the zone; it
    does not convert. Hence the `timezone.localtime(...)` first: without it, the
    report shows UTC times and nobody understands why the post "went live at 3 in
    the morning".

!!! warning "Excel stops at 1,048,576 rows"
    That is the limit of one sheet. Past it, the file opens truncated (or not at
    all). The recipe creates `Posts (2)`, `Posts (3)` sheets when the first one
    fills up.

!!! tip "Formats in one place"
    Create each `add_format` **once** per workbook and reuse it. In large
    projects, the same `{"bold": True, "border": 1}` shows up copied across dozens
    of exports, each with its own shade of grey. A module with the house formats
    fixes it.

**Pairs well with:** pandas (to compute first), [Tasks](../referencia/tasks.md),
[Storages](../referencia/storages.md).

### 4. WeasyPrint — PDF from a Django template

!!! quote "📖 Official documentation"
    [doc.courtbouillon.org/weasyprint](https://doc.courtbouillon.org/weasyprint/stable/)

The basics (template, `HTML(string=...)`, `base_url` with `request`) are in
[Generating files](../referencia/file-generation.md). This recipe solves the
problem that shows up right after: **building the PDF in a task**, where there is
no `request`.

```bash
uv add weasyprint
```

The PDF's CSS lives in a regular static file:

```css
/* apps/blog/static/blog/pdf.css */
@page {
    size: A4;
    margin: 2cm;
    @bottom-right { content: "Page " counter(page) " of " counter(pages); }
}
body { font-family: sans-serif; color: #222; }
h1 { color: #00796b; }
.meta { color: #777; font-size: 0.9em; }
```

```html
<!-- apps/blog/templates/blog/post_pdf.html -->
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <title>{{ post.title }}</title>
</head>
<body>
    <h1>{{ post.title }}</h1>
    <p class="meta">
        By {{ post.author.display_name }} on {{ post.published_at|date:"Y-m-d" }}
    </p>
    {{ post.body|linebreaks }}
</body>
</html>
```

```python
# apps/blog/pdf.py
from django.conf import settings
from django.contrib.staticfiles import finders
from django.core.exceptions import ImproperlyConfigured
from django.template.loader import render_to_string
from weasyprint import CSS, HTML

from apps.blog.models import Post


def render_post_pdf(post: Post) -> bytes:
    """Render a post as PDF, from a view or from a background task.

    The stylesheet is read from disk through the staticfiles finders instead
    of over HTTP, so the PDF looks the same with or without a request, and the
    worker never has to call the site back to fetch its own CSS.

    Args:
        post: The post to render; its author is read by the template.

    Returns:
        The PDF document as bytes.

    Raises:
        ImproperlyConfigured: The PDF stylesheet is missing from static files.
    """
    stylesheet = finders.find("blog/pdf.css")
    if not isinstance(stylesheet, str):
        raise ImproperlyConfigured("blog/pdf.css is missing from static files.")
    html = render_to_string("blog/post_pdf.html", {"post": post})
    document = HTML(string=html, base_url=str(settings.BASE_DIR))
    return document.write_pdf(stylesheets=[CSS(filename=stylesheet)])
```

The same function serves the view (`HttpResponse(render_post_pdf(post),
content_type="application/pdf")`) and the task.

!!! warning "`base_url` pointing at your own site"
    A common shortcut in tasks is to build `base_url` from the site's domain
    (`https://myblog.com`). It works, but the worker then **downloads its own CSS
    over HTTP** for every PDF: it gets slow, breaks when the site is down or
    behind a login, and in dev mixes `http`/`https`. Reading static files from
    disk, as in the recipe, needs no network.

!!! info "System dependencies"
    WeasyPrint uses Pango (text) and needs **installed fonts**. In a
    Debian-based Docker image: `apt-get install -y libpango-1.0-0
    libpangoft2-1.0-0 libharfbuzz-subset0 fonts-dejavu-core`. `slim` images ship
    no fonts: without the last package, the PDF shows squares instead of
    letters.

!!! danger "Never render user HTML unfiltered"
    WeasyPrint fetches every URL the HTML asks for: images, CSS and even
    `file:///`. If the template uses `|safe` on content written by readers,
    someone can point at server files or the internal network. Keep Django's
    autoescape on and, if you need rich HTML, run it through a sanitizer such as
    [nh3](https://nh3.readthedocs.io/en/latest/) first.

**Pairs well with:** pyHanko (sign the PDF), pypdf (merge several),
[Tasks](../referencia/tasks.md).

### 5. ReportLab — PDF drawn coordinate by coordinate

!!! quote "📖 Official documentation"
    [docs.reportlab.com](https://docs.reportlab.com/)

When the layout is **absolute positioning** (labels, badges, cut-out cards,
barcodes), HTML gets in the way. ReportLab draws straight onto the `canvas`, in
millimetres, and already ships QR code and barcode generators.

```bash
uv add reportlab
```

```python
# apps/blog/labels.py
import io
from collections.abc import Iterable

from reportlab.graphics import renderPDF
from reportlab.graphics.barcode import createBarcodeDrawing
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

from apps.blog.models import Post

CARD_WIDTH: float = 95 * mm
CARD_HEIGHT: float = 50 * mm
MARGIN: float = 10 * mm
QR_SIZE: float = 38 * mm
COLUMNS: int = 2
ROWS: int = 5


def build_qr_cards(posts: Iterable[Post], site_url: str) -> bytes:
    """Draw an A4 sheet of cut-out cards, each with a post title and a QR code.

    Every element sits at an absolute coordinate, which is exactly what an
    HTML-to-PDF engine is bad at and what ReportLab is made for.

    Args:
        posts: The posts that get a card, in order.
        site_url: The public site root, e.g. ``"https://blog.example.com"``.

    Returns:
        The PDF document as bytes.
    """
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    _, page_height = A4
    per_page = COLUMNS * ROWS
    for index, post in enumerate(posts):
        if index and index % per_page == 0:
            pdf.showPage()
        slot = index % per_page
        x = MARGIN + (slot % COLUMNS) * CARD_WIDTH
        y = page_height - MARGIN - (slot // COLUMNS + 1) * CARD_HEIGHT
        pdf.rect(x, y, CARD_WIDTH, CARD_HEIGHT, stroke=1, fill=0)
        pdf.setFont("Helvetica-Bold", 10)
        pdf.drawString(x + 4 * mm, y + CARD_HEIGHT - 8 * mm, post.title[:45])
        pdf.setFont("Helvetica", 8)
        pdf.drawString(x + 4 * mm, y + 6 * mm, post.author.display_name)
        url = f"{site_url.rstrip('/')}{post.get_absolute_url()}"
        qr = createBarcodeDrawing("QR", value=url, width=QR_SIZE, height=QR_SIZE)
        renderPDF.draw(qr, pdf, x + CARD_WIDTH - QR_SIZE - 3 * mm, y + 4 * mm)
    pdf.save()
    return buffer.getvalue()
```

Call it with `Post.objects.published().select_related("author")` so it does not
run one query per card.

!!! tip "The origin is the **bottom** corner"
    In ReportLab, `(0, 0)` is the bottom-left corner of the page, not the top.
    Hence the `page_height - ...` when computing `y`. Getting this wrong is reason
    #1 for "my drawing came out upside down".

!!! tip "Barcodes included"
    `createBarcodeDrawing` accepts `"QR"`, `"Code128"`, `"EAN13"`, `"I2of5"`
    (the one on Brazilian bank slips) and others. No extra library needed.

!!! note "Fonts with accents"
    The standard fonts (`Helvetica`, `Times`) cover Western European languages.
    For another font, register a `.ttf` with `pdfmetrics.registerFont(TTFont(...))`.

**Pairs well with:** pypdf (attach the cards to another PDF).

### 6. pypdf — merge, cut and count pages

!!! quote "📖 Official documentation"
    [pypdf.readthedocs.io](https://pypdf.readthedocs.io/en/stable/)

pypdf handles PDFs that **already exist**: merge, split, rotate, read metadata.
The "monthly edition" is a cover plus each post's PDF, with one bookmark per
post.

```bash
uv add pypdf
```

```python
# apps/blog/editions.py
import io
from collections.abc import Iterable

from pypdf import PdfReader, PdfWriter


def build_edition(cover: bytes, chapters: Iterable[tuple[str, bytes]]) -> bytes:
    """Merge a cover and one PDF per post into a single bookmarked edition.

    Args:
        cover: The cover page PDF.
        chapters: ``(title, pdf)`` pairs; each title becomes a bookmark.

    Returns:
        The merged PDF as bytes.
    """
    writer = PdfWriter()
    writer.append(io.BytesIO(cover), import_outline=False)
    for title, pdf in chapters:
        writer.append(io.BytesIO(pdf), outline_item=title, import_outline=False)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


def first_pages(pdf: bytes, count: int) -> bytes:
    """Cut a preview made of the first pages of a PDF.

    Args:
        pdf: The source PDF.
        count: How many pages to keep; fewer if the source is shorter.

    Returns:
        A new PDF with only the first ``count`` pages.
    """
    reader = PdfReader(io.BytesIO(pdf))
    writer = PdfWriter()
    writer.append(reader, pages=(0, min(count, len(reader.pages))))
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()
```

Usage: `build_edition(cover, [(p.title, render_post_pdf(p)) for p in posts])`.

!!! warning "`PyPDF2` is the past: use `pypdf`"
    `PyPDF2` was merged back into `pypdf` and no longer gets fixes. Older
    projects often have **both** installed. Migrating is mostly a matter of
    changing the import; the difference that shows up most is `PdfMerger`, which
    does not exist in current `pypdf`: use `PdfWriter.append(...)`, as above.

!!! danger "Merging signed PDFs invalidates the signature"
    Any rewrite with pypdf produces a new file, and the original's digital
    signature stops being valid. Sign **after** merging (recipe 8).

!!! tip "Validating uploads: count the pages"
    `len(PdfReader(file).pages)` is the cheapest way to confirm the upload is a
    readable PDF (and to reject the 900-page one). If `reader.is_encrypted`, ask
    for the version without a password.

**Pairs well with:** WeasyPrint and ReportLab (build the parts), pyHanko (sign
the result).

### 7. pdfminer.six — text with position

!!! quote "📖 Official documentation"
    [pdfminersix.readthedocs.io](https://pdfminersix.readthedocs.io/en/latest/)

pypdf extracts text, but pdfminer.six knows **where** each piece is and **how
big the font is**. That lets you, for example, find a draft's title: it is the
line with the largest font on the first page.

```bash
uv add pdfminer.six
```

```python
# apps/blog/pdf_text.py
from dataclasses import dataclass
from typing import IO

from pdfminer.high_level import extract_pages, extract_text
from pdfminer.layout import LAParams, LTChar, LTTextContainer, LTTextLine

LAYOUT: LAParams = LAParams(char_margin=1.0, line_margin=0.3)


class NoTextLayerError(ValueError):
    """Raised when a PDF has no extractable text, e.g. a scanned document."""


@dataclass(frozen=True)
class Draft:
    """A post draft recovered from a PDF.

    Attributes:
        title: The line set in the largest font on the first page.
        body: The full text, in reading order.
    """

    title: str
    body: str


def _largest_line(file: IO[bytes]) -> str:
    """Return the first-page line set in the largest font.

    Args:
        file: The PDF, rewound to the start.

    Returns:
        The text of the biggest line, or an empty string if there is none.
    """
    best_size, best_text = 0.0, ""
    for page in extract_pages(file, maxpages=1, laparams=LAYOUT):
        for element in page:
            if not isinstance(element, LTTextContainer):
                continue
            for line in element:
                if not isinstance(line, LTTextLine):
                    continue
                sizes = [char.size for char in line if isinstance(char, LTChar)]
                if sizes and max(sizes) > best_size:
                    best_size, best_text = max(sizes), line.get_text().strip()
    return best_text


def read_draft(file: IO[bytes]) -> Draft:
    """Turn an author's PDF into a post draft.

    Args:
        file: The uploaded PDF, opened in binary mode.

    Returns:
        The recovered title and body.

    Raises:
        NoTextLayerError: The PDF is an image (scan) with no text to extract.
    """
    body = extract_text(file, laparams=LAYOUT)
    if not body.strip():
        raise NoTextLayerError("The PDF has no text. Is it a scan?")
    file.seek(0)
    return Draft(title=_largest_line(file), body=body.strip())
```

!!! warning "A scanned PDF has no text"
    A PDF that is a photo of paper returns an empty string. It is not a library
    bug: there is no text to extract. Detect it (as above) and tell the user;
    extracting text from an image is OCR, a different problem.

!!! tip "`LAParams` is the tuning knob"
    `char_margin` says how far apart two letters can be and still form one word;
    `line_margin`, how far apart two lines can be and still form one paragraph.
    Documents with columns or tables usually need values **smaller** than the
    defaults (`2.0` and `0.5`). Tune by looking at a real PDF, not in the dark.

!!! note "pypdf or pdfminer?"
    Only need the running text? pypdf's `PdfReader(...).pages[0].extract_text()`
    is enough and already installed. Need position, font or a reliable reading
    order? pdfminer.six.

**Pairs well with:** pypdf (validate and count pages before extracting).

### 8. pyHanko — PAdES digital signature

!!! quote "📖 Official documentation"
    [pyhanko.readthedocs.io](https://pyhanko.readthedocs.io/en/latest/)

A digital signature proves **who** signed and that the file **has not changed**
since. pyHanko signs PDFs in the PAdES standard with a PKCS#12 certificate
(`.pfx`/`.p12`), the format in which certificates such as Brazil's ICP-Brasil
ones are usually delivered.

```bash
uv add pyhanko
```

The certificate and its password come from the environment, **never from the
repository**:

```bash
export BLOG_SIGNING_PFX=/run/secrets/blog-signing.pfx
export BLOG_SIGNING_PASSWORD="the-certificate-password"
```

```python
# apps/blog/signing.py
import io
import os
from functools import cache
from pathlib import Path

from pyhanko import stamp
from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter
from pyhanko.sign import fields, signers

FIELD_NAME: str = "BlogSignature"
STAMP_BOX: tuple[int, int, int, int] = (360, 20, 575, 75)


@cache
def load_signer() -> signers.SimpleSigner:
    """Load the blog's signing certificate once per process.

    The PKCS#12 (``.pfx``) file and its password come from the environment,
    never from the repository. ``cache`` keeps the parsed key in memory, so a
    rotated certificate needs a process restart.

    Returns:
        A signer holding the private key and the certificate chain.

    Raises:
        KeyError: The environment variables are not set.
        ValueError: The password is wrong or the file is not a PKCS#12.
    """
    data = Path(os.environ["BLOG_SIGNING_PFX"]).read_bytes()
    password = os.environ["BLOG_SIGNING_PASSWORD"].encode()
    return signers.SimpleSigner.load_pkcs12_data(
        data, other_certs=[], passphrase=password
    )


def sign_pdf(pdf: bytes, signer: signers.Signer, reason: str) -> bytes:
    """Add a visible PAdES signature to a PDF.

    pyHanko appends the signature as an incremental update, so the original
    bytes stay intact. Any change made to the file *after* this call breaks
    the signature: signing is always the last step.

    Args:
        pdf: The PDF to sign, e.g. from ``render_post_pdf``.
        signer: The signer from :func:`load_signer`.
        reason: Why the document was signed, shown by PDF readers.

    Returns:
        The signed PDF as bytes.
    """
    writer = IncrementalPdfFileWriter(io.BytesIO(pdf), strict=False)
    metadata = signers.PdfSignatureMetadata(
        field_name=FIELD_NAME, reason=reason, location="Blog"
    )
    pdf_signer = signers.PdfSigner(
        metadata,
        signer=signer,
        stamp_style=stamp.TextStampStyle(
            stamp_text="Signed by %(signer)s\nOn %(ts)s", border_width=1
        ),
        new_field_spec=fields.SigFieldSpec(FIELD_NAME, box=STAMP_BOX),
    )
    return pdf_signer.sign_pdf(writer).getvalue()
```

The full flow for the official post: `sign_pdf(render_post_pdf(post),
load_signer(), "Official publication")`, in a task, saving to storage.

!!! danger "The `.pfx` is your pen: treat it as a secret"
    Whoever has the file **and** the password signs on your behalf. No `.pfx` in
    git, in the Docker image or in `MEDIA_ROOT`. Mount it as a secret
    (Docker/Kubernetes) or fetch it from a vault when needed. See
    [Secrets in CI/CD](../sobre/ci-cd.md).

!!! warning "Use the public loading API"
    `SimpleSigner.load_pkcs12_data(...)` reads the `.pfx` straight from bytes.
    It is common to find code that opens the PKCS#12 with `cryptography` and
    converts key and certificate with **private** pyHanko functions (the `_`
    prefix). It works until the next upgrade. It is not needed.

!!! warning "A valid signature is not a trusted signature"
    pyHanko guarantees the signature is **intact**. Whether the PDF reader shows
    "trusted" depends on it knowing the certificate authority's chain (in
    Brazil, ICP-Brasil, checkable with the government's ITI validator). A
    self-signed certificate, great for tests, shows as "untrusted". For
    long-term validity, add a timestamp (`timestamper=` with a TSA server).

!!! tip "`strict=False` for third-party PDFs"
    PDFs produced by other tools sometimes have a non-standard internal
    structure (a hybrid cross-reference, for example). `strict=False` accepts
    those files without weakening the signature.

To test without a real certificate, generate a self-signed one in a fixture:

```python
# apps/blog/tests/test_signing.py
import datetime as dt
import io
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import (
    BestAvailableEncryption,
    pkcs12,
)
from cryptography.x509.oid import NameOID
from pyhanko.pdf_utils.reader import PdfFileReader
from pyhanko.sign.validation import validate_pdf_signature

from apps.blog import signing
from apps.blog.models import Post
from apps.blog.pdf import render_post_pdf


@pytest.fixture
def signing_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Point the signer at a throwaway self-signed certificate.

    Args:
        tmp_path: Per-test temporary directory for the ``.pfx`` file.
        monkeypatch: Sets the environment variables for this test only.
    """
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Blog Editor")])
    now = dt.datetime.now(dt.UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now)
        .not_valid_after(now + dt.timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    pfx = tmp_path / "blog.pfx"
    pfx.write_bytes(
        pkcs12.serialize_key_and_certificates(
            b"blog", key, certificate, None, BestAvailableEncryption(b"test")
        )
    )
    monkeypatch.setenv("BLOG_SIGNING_PFX", str(pfx))
    monkeypatch.setenv("BLOG_SIGNING_PASSWORD", "test")
    signing.load_signer.cache_clear()


def test_signed_pdf_is_intact(signing_env: None, published_post: Post) -> None:
    """A freshly signed post PDF validates as intact and untampered."""
    signed = signing.sign_pdf(
        render_post_pdf(published_post), signing.load_signer(), "Test"
    )
    reader = PdfFileReader(io.BytesIO(signed))
    status = validate_pdf_signature(reader.embedded_signatures[0])
    assert status.intact
    assert status.valid
```

The `cache_clear()` matters: since `load_signer` uses `@cache`, without it the
second test reuses the first test's certificate.

**Pairs well with:** WeasyPrint (builds the PDF), pypdf (merge before signing),
[Security](../referencia/security.md).

### 9. docxtpl — fill in a Word template

!!! quote "📖 Official documentation"
    [docxtpl.readthedocs.io](https://docxtpl.readthedocs.io/en/latest/)

Marketing designed the certificate in Word, with a logo, a font and a border.
Instead of rebuilding that in code, you type `{{ author }}` in the `.docx` itself
and docxtpl fills it in with Jinja.

```bash
uv add docxtpl
```

Create `apps/blog/docx/author_certificate.docx` in Word or LibreOffice with the
text `We certify that {{ author }} published {{ posts }} posts. Issued on {{
issued_on }}.`, formatted as you like.

```python
# apps/blog/certificates.py
import io

from django.conf import settings
from django.http import FileResponse, HttpRequest
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.text import slugify
from docxtpl import DocxTemplate

from apps.blog.models import Author

TEMPLATE = settings.BASE_DIR / "apps" / "blog" / "docx" / "author_certificate.docx"


def render_author_certificate(author: Author) -> bytes:
    """Fill the Word certificate template for an author.

    Args:
        author: The author being certified.

    Returns:
        The filled ``.docx`` as bytes.
    """
    document = DocxTemplate(TEMPLATE)
    context = {
        "author": author.display_name,
        "posts": author.posts.published().count(),
        "issued_on": date_format(timezone.localdate(), "DATE_FORMAT"),
    }
    document.render(context, autoescape=True)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def author_certificate(request: HttpRequest, pk: int) -> FileResponse:
    """Download the certificate of one author as ``.docx``.

    Args:
        request: The incoming request.
        pk: Primary key of the author.

    Returns:
        A download response with a safe, accent-free file name.
    """
    author = get_object_or_404(Author, pk=pk)
    return FileResponse(
        io.BytesIO(render_author_certificate(author)),
        as_attachment=True,
        filename=f"certificate-{slugify(author.display_name)}.docx",
    )
```

!!! danger "Without `autoescape=True`, text vanishes silently"
    A `.docx` is XML inside. By default docxtpl does **not** escape the context:
    an author named `Ana & <Bia>` produces invalid XML and Word shows only `Ana`
    (or refuses to open it). No exception is raised. Always pass
    `autoescape=True`.

!!! tip "File name: let Django build it"
    Building `Content-Disposition` by hand with `quote(name)` breaks with accents
    and spaces in some browsers. `FileResponse(..., as_attachment=True,
    filename=...)` produces the right header. `slugify` also keeps the name
    accent-free, which helps whoever attaches it to an email.

!!! warning "Type the tag in one go"
    Word splits text into internal chunks when you edit in the middle
    (spell-check, formatting changes). If `{{ author }}` ends up split, the tag is
    not recognised. When creating the template, type each tag whole, without
    formatting parts of it.

!!! note "Need it as PDF?"
    docxtpl produces `.docx`. For PDF, convert with LibreOffice in headless mode
    (`soffice --headless --convert-to pdf`) in a task, or design the certificate
    in HTML and use WeasyPrint.

**Pairs well with:** [Tasks](../referencia/tasks.md) (batches of certificates),
pyHanko (after converting to PDF).

### 10. msoffcrypto-tool — open a password-protected Office file

!!! quote "📖 Official documentation"
    [msoffcrypto-tool.readthedocs.io](https://msoffcrypto-tool.readthedocs.io/en/latest/)

Partners exchanging spreadsheets with personal data often **protect them with a
password**. openpyxl cannot open those files. msoffcrypto-tool decrypts them into
memory and hands back a regular file.

```bash
uv add msoffcrypto-tool
```

The agreed password lives in the environment (`PARTNER_FILE_PASSWORD`), read in
settings.

```python
# apps/blog/partner_files.py
import io
from typing import IO

import msoffcrypto
from msoffcrypto.exceptions import DecryptionError, FileFormatError, InvalidKeyError

from apps.blog.imports import PostImportError


def open_office_file(file: IO[bytes], password: str) -> io.BytesIO:
    """Return a readable copy of an Office file, decrypting it when needed.

    Args:
        file: The uploaded ``.xlsx``/``.docx``, opened in binary mode.
        password: The password agreed with whoever sent the file.

    Returns:
        A rewound in-memory file ready for openpyxl or python-docx.

    Raises:
        PostImportError: The file is not an Office file or the password is
            wrong.
    """
    try:
        office = msoffcrypto.OfficeFile(file)
        if not office.is_encrypted():
            file.seek(0)
            return io.BytesIO(file.read())
        office.load_key(password=password, verify_password=True)
        decrypted = io.BytesIO()
        office.decrypt(decrypted)
    except FileFormatError as error:
        raise PostImportError("The file is not an Office document.") from error
    except (InvalidKeyError, DecryptionError) as error:
        raise PostImportError("The file password is wrong.") from error
    decrypted.seek(0)
    return decrypted
```

And recipe 2's import now accepts both cases:
`import_posts(open_office_file(upload, settings.PARTNER_FILE_PASSWORD), author)`.

!!! warning "The decrypted file lives only in memory"
    Do not save the password-free version to disk or storage. It exists to be read
    and thrown away; the encrypted original is what you keep, if needed.

!!! tip "No `xlrd` needed"
    Older code decrypts and opens the result with `xlrd`, sometimes with patches
    to make it accept `.xlsx`. Since version 2.0, `xlrd` only reads `.xls`. For
    `.xlsx`, hand the decrypted `BytesIO` straight to openpyxl.

**Pairs well with:** openpyxl (recipe 2), [Per-environment
configuration](../referencia/config-ambientes.md).

### 11. markdown-it-py — the author writes Markdown

!!! quote "📖 Official documentation"
    [markdown-it-py.readthedocs.io](https://markdown-it-py.readthedocs.io/en/latest/)

markdown-it-py follows the CommonMark spec to the letter and is fast. A template
filter turns `post.body` into HTML.

```bash
uv add markdown-it-py
```

```python
# apps/blog/templatetags/markdown_extras.py
from django import template
from django.utils.safestring import SafeString, mark_safe
from markdown_it import MarkdownIt

register = template.Library()

RENDERER: MarkdownIt = MarkdownIt("js-default")


@register.filter(name="markdown")
def render_markdown(text: str) -> SafeString:
    """Render Markdown written by an author into HTML.

    The ``js-default`` preset keeps ``html`` off, so a ``<script>`` typed in
    the post is escaped instead of executed, and links with dangerous schemes
    such as ``javascript:`` are refused by the parser.

    Args:
        text: The Markdown source, e.g. ``post.body``.

    Returns:
        HTML marked safe for the template engine.
    """
    return mark_safe(RENDERER.render(text))
```

```html
{% load markdown_extras %}
<article>{{ post.body|markdown }}</article>
```

!!! danger "The `commonmark` preset lets raw HTML through"
    `MarkdownIt("commonmark")` (and the default `MarkdownIt()`) come with
    `html=True`: a `<script>` in the text comes out **intact** in the HTML. That
    is acceptable for content only the team writes (static pages versioned in
    the repository), not for user text. For authors and readers, use
    `"js-default"`, which escapes HTML and already includes tables and
    strikethrough.

!!! tip "Render once, not on every visit"
    Converting Markdown is cheap, but not free. For a heavily read post, store the
    HTML in a field (`body_html`) filled in `save()`, or in the
    [cache](../referencia/cache.md).

**Pairs well with:** WeasyPrint (the same HTML becomes a PDF),
[Templates](../referencia/templates.md), [Security](../referencia/security.md).

## Recap

- **pandas computes, it does not format.** Pivot with it; write the final
  spreadsheet with xlsxwriter. Timezone-aware dates must be converted before
  going to Excel.
- **openpyxl reads** (with `read_only=True` + `close()`), **xlsxwriter writes**
  (with `constant_memory`, always top to bottom, up to 1,048,576 rows per sheet).
- Large files go to a **task** that saves to **storage**.
- **WeasyPrint** reuses templates; in a task, read CSS from disk instead of
  calling your own site. **ReportLab** for absolute layout and barcodes.
- **pypdf** merges and cuts (goodbye `PyPDF2`); **pdfminer.six** extracts text
  with position and font.
- **pyHanko** signs last, with the `.pfx` handled as a secret and the public
  loading API.
- **docxtpl** with `autoescape=True`; **msoffcrypto-tool** decrypts only in
  memory; **markdown-it-py** with `js-default` for user text.

Back to [Recipes](index.md).
