# Documentos: planilhas, PDFs e Word

Todo sistema de verdade, cedo ou tarde, precisa **sair da tela**: um relatório em
Excel para o financeiro, um PDF para imprimir, um certificado em Word, uma
planilha que alguém manda de volta preenchida. Esta página junta as receitas que
resolvem isso no Django, uma biblioteca por vez, com as armadilhas que só
aparecem em produção.

A base é a referência [Gerando arquivos: PDF e CSV](../referencia/file-generation.md).
Lá você vê `HttpResponse`, CSV e o primeiro PDF com WeasyPrint. Aqui a gente vai
mais fundo: planilha com milhões de linhas, PDF gerado numa task, assinatura
digital, Word preenchido e arquivo protegido por senha. 📄

!!! quote "Pensa como criança 🧒"
    Imagina uma **papelaria**. Tem a **calculadora** (pandas) para fazer as
    contas, o **caderno quadriculado** (openpyxl e xlsxwriter) para passar a
    limpo, a **impressora** (WeasyPrint e ReportLab) para tirar a folha, o
    **grampeador** (pypdf) para juntar folhas, a **lupa** (pdfminer) para ler o
    que outra pessoa escreveu, o **carimbo com firma reconhecida** (pyHanko) e o
    **formulário com lacunas** (docxtpl). Cada receita é uma ferramenta dessa
    papelaria. Você não precisa de todas: pega a que o pedido pede.

## Caso de uso

O blog do projeto `example/` (`Post`, `Author`, `Tag`, `Comment`) cresceu, e a
equipe editorial chegou com uma lista:

- "Quero saber **quantos posts cada autor publicou por mês**."
- "Preciso **exportar todos os posts** para Excel, mesmo que sejam 300 mil."
- "Os autores convidados querem **importar posts de uma planilha**."
- "Cada post publicado vira um **PDF** com a cara do blog."
- "Para o evento, imprime **cartões com QR code** de cada post."
- "Junta os PDFs do mês numa **edição** com capa e marcadores."
- "Um autor mandou o rascunho **em PDF**. Dá para aproveitar o texto?"
- "O PDF oficial do post precisa de **assinatura digital**."
- "Gera o **certificado de autor do mês** no modelo Word do marketing."
- "O parceiro manda a planilha **protegida por senha**."
- "Os autores querem escrever em **Markdown**."

Cada pedido tem uma receita abaixo, na mesma ordem.

## Receitas

As receitas usam a mesma convenção do resto do guia: o código mora em
`apps/blog/`, as funções recebem e devolvem `bytes` (fácil de testar e de salvar
no [storage](../referencia/storages.md)), e quem chama decide se responde no
request ou numa task.

!!! tip "Regra que vale para a página inteira"
    Arquivo pequeno (um PDF, um certificado) pode sair direto na view. Arquivo
    grande (exportação inteira, edição do mês) vai para uma
    [task](../referencia/tasks.md) que salva no storage e avisa o usuário. A
    receita do xlsxwriter mostra o caminho completo.

### 1. pandas — análise, não formatação

!!! quote "📖 Documentação oficial"
    [pandas.pydata.org/docs](https://pandas.pydata.org/docs/)

O pandas é ótimo para **perguntas sobre dados**: agrupar, pivotar, cruzar. O
pedido "posts por autor por mês" vira uma tabela dinâmica em poucas linhas.

```bash
uv add pandas
```

Nenhum setting. O ORM busca só as colunas necessárias e o pandas faz o pivô:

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

!!! tip "O banco agrega, o pandas pivota"
    Se a pergunta é "quantos por autor", um `annotate(Count(...))` resolve no
    banco, sem trazer linha nenhuma (veja
    [Agregação e group by](../referencia/aggregation-groupby.md)). O pandas
    ganha quando a forma final é uma **tabela cruzada**, uma média móvel ou um
    cruzamento entre fontes diferentes.

!!! warning "pandas não é ferramenta de formatação"
    Em projetos grandes é comum ver `df.to_excel(...)` em dezenas de lugares, cada
    um com seus `add_format` copiados. O resultado: planilhas com estilos
    diferentes e um DataFrame inteiro em memória só para escrever linhas. Use o
    pandas para **calcular**; para **escrever** a planilha final, use o
    xlsxwriter (receita 3).

!!! danger "Datas com fuso quebram a exportação"
    O Excel não tem fuso horário. `df.to_excel(...)` com uma coluna
    timezone-aware levanta `ValueError: Excel does not support datetimes with
    timezones`. Converta para o fuso local e só então remova o fuso
    (`.dt.tz_convert(...).dt.tz_localize(None)`), senão o horário sai em UTC.

!!! tip "Lendo planilhas de fora: `dtype=str`"
    `pd.read_excel(arquivo, dtype=str)` mantém zeros à esquerda (CEP, CPF,
    código de produto). Sem isso, `"01310-100"` pode virar número e perder o zero.

**Combina com:** xlsxwriter (para escrever o resultado), [Agregação e group
by](../referencia/aggregation-groupby.md).

### 2. openpyxl — ler e editar planilhas existentes

!!! quote "📖 Documentação oficial"
    [openpyxl.readthedocs.io](https://openpyxl.readthedocs.io/en/stable/)

O openpyxl **abre** arquivos `.xlsx`, coisa que o xlsxwriter não faz. É a lib da
**importação**: o autor baixa um modelo, preenche e manda de volta.

```bash
uv add openpyxl
```

Duas funções: uma gera o modelo (com comentário explicando cada coluna e uma
linha de exemplo), a outra lê o arquivo enviado e cria os posts.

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
    ("title", "Título do post, até 200 caracteres."),
    ("body", "Texto do post."),
    ("tags", "Tags separadas por vírgula. Pode ficar vazio."),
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
    sheet.append(["Meu primeiro post", "Olá, mundo!", "django, python"])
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
        raise PostImportError(
            "Não consegui abrir o arquivo. Salve como .xlsx."
        ) from error
    try:
        rows = workbook.worksheets[0].iter_rows(values_only=True)
        header = [str(value or "").strip().lower() for value in next(rows, ())]
        missing = [name for name, _ in COLUMNS if name not in header]
        if missing:
            raise PostImportError(f"Faltam as colunas: {', '.join(missing)}.")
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

Na view, `import_posts(request.FILES["file"], request.user.author_profile)` e um
`except PostImportError` que vira mensagem no formulário. Veja
[Upload de arquivos](../referencia/file-uploads.md) para validar tamanho antes.

!!! warning "`read_only=True` segura o arquivo aberto"
    No modo leitura, o openpyxl lê a planilha **sob demanda** (gasta pouca
    memória), mas mantém o arquivo aberto até você chamar `workbook.close()`.
    Por isso o `try/finally`. Sem ele, um import que falha no meio vaza o
    arquivo.

!!! warning "`data_only=True` e fórmulas"
    `data_only=True` devolve o **valor calculado** das fórmulas, não o texto
    `=SOMA(...)`. Esse valor só existe se o arquivo foi salvo por um programa que
    calcula (Excel, LibreOffice). Planilha gerada por código e nunca aberta
    devolve `None` nas células com fórmula.

!!! tip "Erro amigável, não traceback"
    Para quem envia, "arquivo corrompido", "é um `.xls` antigo" e "renomeou um
    PDF para `.xlsx`" são o mesmo problema. Converta todas as falhas de abertura
    numa única mensagem que diz o que fazer ("Salve como .xlsx").

!!! note "Por que `create` e não `bulk_create`?"
    O `bulk_create` não chama `save()`, e é no `save()` que o `Post` gera o
    `slug`. Para poucos milhares de linhas, `create` dentro de
    `transaction.atomic` é simples e correto. Para mais, gere os slugs antes e
    use `bulk_create`.

**Combina com:** msoffcrypto-tool (receita 10, arquivo com senha),
[Formulários](../referencia/forms.md).

### 3. xlsxwriter — exportação grande e formatada

!!! quote "📖 Documentação oficial"
    [xlsxwriter.readthedocs.io](https://xlsxwriter.readthedocs.io/)

O xlsxwriter **só escreve**, mas escreve rápido, com formatação completa e, no
modo `constant_memory`, com memória constante. É a escolha para "exporta
tudo".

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
HEADERS: tuple[str, ...] = ("Título", "Autor", "Status", "Publicado em", "Tags")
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

Exportação inteira não cabe no request. Uma [task nativa do
Django](../referencia/tasks.md) gera o arquivo e salva no storage:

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

A view chama `export_published_posts.enqueue()` e responde na hora. Com
[Celery](../libs/celery.md) é igual: troque `@task` por `@shared_task` e
`.enqueue()` por `.delay()`.

!!! danger "`constant_memory` descarta linha fora de ordem, sem erro"
    No modo `constant_memory`, cada linha é gravada no disco assim que você
    começa a próxima. Se o código voltar e escrever numa linha anterior, **o
    dado some em silêncio**: nenhuma exceção, só uma célula vazia no arquivo.
    Escreva sempre de cima para baixo, uma linha por vez.

!!! warning "Fuso horário: converta antes de remover"
    `write_datetime` com data timezone-aware levanta `TypeError: Excel doesn't
    support timezones`. A opção `remove_timezone` só **apaga** o fuso; não
    converte. Por isso o `timezone.localtime(...)` antes: sem ele, o relatório
    mostra horários em UTC e ninguém entende por que o post "saiu às 3 da
    manhã".

!!! warning "O Excel para em 1.048.576 linhas"
    É o limite de uma aba. Passou disso, o arquivo abre truncado (ou nem abre). A
    receita cria abas `Posts (2)`, `Posts (3)` quando enche a primeira.

!!! tip "Formatos num lugar só"
    Crie cada `add_format` **uma vez** por workbook e reaproveite. Em projetos
    grandes, o mesmo `{"bold": True, "border": 1}` aparece copiado em dezenas de
    exportações, cada uma com um tom de cinza. Um módulo com os formatos da casa
    resolve.

**Combina com:** pandas (para calcular antes), [Tasks](../referencia/tasks.md),
[Storages](../referencia/storages.md).

### 4. WeasyPrint — PDF a partir de template Django

!!! quote "📖 Documentação oficial"
    [doc.courtbouillon.org/weasyprint](https://doc.courtbouillon.org/weasyprint/stable/)

O básico (template, `HTML(string=...)`, `base_url` com `request`) está em
[Gerando arquivos](../referencia/file-generation.md). Esta receita resolve o
problema que aparece logo depois: **gerar o PDF numa task**, onde não existe
`request`.

```bash
uv add weasyprint
```

O CSS do PDF fica num arquivo estático comum:

```css
/* apps/blog/static/blog/pdf.css */
@page {
    size: A4;
    margin: 2cm;
    @bottom-right { content: "Página " counter(page) " de " counter(pages); }
}
body { font-family: sans-serif; color: #222; }
h1 { color: #00796b; }
.meta { color: #777; font-size: 0.9em; }
```

```html
<!-- apps/blog/templates/blog/post_pdf.html -->
<!DOCTYPE html>
<html lang="pt-br">
<head>
    <meta charset="utf-8">
    <title>{{ post.title }}</title>
</head>
<body>
    <h1>{{ post.title }}</h1>
    <p class="meta">
        Por {{ post.author.display_name }} em {{ post.published_at|date:"d/m/Y" }}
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

A mesma função serve a view (`HttpResponse(render_post_pdf(post),
content_type="application/pdf")`) e a task.

!!! warning "`base_url` apontando para o próprio site"
    Um atalho comum em task é montar `base_url` com o domínio do site
    (`https://meublog.com`). Funciona, mas o worker passa a **baixar o próprio
    CSS por HTTP** a cada PDF: fica lento, quebra quando o site está fora do ar
    ou atrás de login, e em dev mistura `http`/`https`. Ler os estáticos do
    disco, como na receita, não depende de rede.

!!! info "Dependências de sistema"
    O WeasyPrint usa Pango (texto) e precisa de **fontes instaladas**. Na imagem
    Docker baseada em Debian: `apt-get install -y libpango-1.0-0
    libpangoft2-1.0-0 libharfbuzz-subset0 fonts-dejavu-core`. Imagens `slim` não
    trazem fontes: sem o último pacote, o PDF sai com quadradinhos no lugar das
    letras.

!!! danger "Nunca renderize HTML de usuário sem filtro"
    O WeasyPrint busca toda URL que o HTML pede: imagens, CSS e até
    `file:///`. Se o template usar `|safe` em conteúdo escrito por leitores,
    alguém pode apontar para arquivos do servidor ou para a rede interna. Mantenha
    o autoescape do Django ligado e, se precisar de HTML rico, passe antes por um
    sanitizador como o [nh3](https://nh3.readthedocs.io/en/latest/).

**Combina com:** pyHanko (assinar o PDF), pypdf (juntar vários),
[Tasks](../referencia/tasks.md).

### 5. ReportLab — PDF desenhado coordenada por coordenada

!!! quote "📖 Documentação oficial"
    [docs.reportlab.com](https://docs.reportlab.com/)

Quando o layout é **posição absoluta** (etiqueta, crachá, cartão recortável,
código de barras), HTML atrapalha. O ReportLab desenha direto no `canvas`, em
milímetros, e já traz geradores de QR code e códigos de barras.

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

Chame com `Post.objects.published().select_related("author")` para não fazer uma
query por cartão.

!!! tip "A origem é o canto de **baixo**"
    No ReportLab, `(0, 0)` é o canto inferior esquerdo da página, não o superior.
    Por isso o `page_height - ...` no cálculo de `y`. Errar isso é o motivo nº 1
    de "meu desenho saiu de cabeça para baixo".

!!! tip "Códigos de barras prontos"
    `createBarcodeDrawing` aceita `"QR"`, `"Code128"`, `"EAN13"`, `"I2of5"`
    (o do boleto bancário) e outros. Não precisa de lib extra.

!!! note "Fontes com acento"
    As fontes padrão (`Helvetica`, `Times`) cobrem português. Para outra fonte,
    registre um `.ttf` com `pdfmetrics.registerFont(TTFont(...))`.

**Combina com:** pypdf (anexar os cartões a outro PDF).

### 6. pypdf — juntar, cortar e contar páginas

!!! quote "📖 Documentação oficial"
    [pypdf.readthedocs.io](https://pypdf.readthedocs.io/en/stable/)

O pypdf manipula PDFs que **já existem**: juntar, separar, girar, ler metadados.
A "edição do mês" é uma capa mais o PDF de cada post, com um marcador por post.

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

Uso: `build_edition(capa, [(p.title, render_post_pdf(p)) for p in posts])`.

!!! warning "`PyPDF2` é passado: use `pypdf`"
    O `PyPDF2` foi incorporado de volta ao `pypdf` e não recebe mais correções.
    Projetos antigos costumam ter **os dois** instalados. A migração é quase só
    trocar o import; a diferença que mais aparece é o `PdfMerger`, que não existe
    no `pypdf` atual: use `PdfWriter.append(...)`, como acima.

!!! danger "Juntar PDFs assinados invalida a assinatura"
    Qualquer reescrita com o pypdf gera um arquivo novo, e a assinatura digital
    do original deixa de valer. Assine **depois** de juntar (receita 8).

!!! tip "Validar upload: conte as páginas"
    `len(PdfReader(arquivo).pages)` é o jeito mais barato de confirmar que o
    upload é um PDF legível (e de recusar o de 900 páginas). Se
    `reader.is_encrypted`, peça a versão sem senha.

**Combina com:** WeasyPrint e ReportLab (geram as partes), pyHanko (assina o
resultado).

### 7. pdfminer.six — texto com posição

!!! quote "📖 Documentação oficial"
    [pdfminersix.readthedocs.io](https://pdfminersix.readthedocs.io/en/latest/)

O pypdf extrai texto, mas o pdfminer.six sabe **onde** cada pedaço está e
**qual o tamanho da fonte**. Isso permite, por exemplo, achar o título de um
rascunho: é a linha com a maior fonte da primeira página.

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
        raise NoTextLayerError("O PDF não tem texto. É uma digitalização?")
    file.seek(0)
    return Draft(title=_largest_line(file), body=body.strip())
```

!!! warning "PDF digitalizado não tem texto"
    Um PDF que é foto de papel devolve string vazia. Não é bug da lib: não há
    texto para extrair. Detecte (como acima) e avise; extrair texto de imagem é
    OCR, outro problema.

!!! tip "`LAParams` é o botão de ajuste"
    `char_margin` diz quão longe duas letras podem estar e ainda serem a mesma
    palavra; `line_margin`, quão longe duas linhas podem estar e ainda serem o
    mesmo parágrafo. Documentos com colunas ou tabelas costumam pedir valores
    **menores** que o padrão (`2.0` e `0.5`). Ajuste olhando um PDF real, não
    no escuro.

!!! note "pypdf ou pdfminer?"
    Só precisa do texto corrido? `PdfReader(...).pages[0].extract_text()` do
    pypdf basta e já está instalado. Precisa de posição, fonte ou ordem de
    leitura confiável? pdfminer.six.

**Combina com:** pypdf (validar e contar páginas antes de extrair).

### 8. pyHanko — assinatura digital PAdES

!!! quote "📖 Documentação oficial"
    [pyhanko.readthedocs.io](https://pyhanko.readthedocs.io/en/latest/)

Assinatura digital prova **quem** assinou e que o arquivo **não mudou** depois.
O pyHanko assina PDFs no padrão PAdES com um certificado PKCS#12 (`.pfx`/`.p12`),
o formato em que certificados como os da ICP-Brasil costumam ser entregues.

```bash
uv add pyhanko
```

O certificado e a senha vêm do ambiente, **nunca do repositório**:

```bash
export BLOG_SIGNING_PFX=/run/secrets/blog-signing.pfx
export BLOG_SIGNING_PASSWORD="a-senha-do-certificado"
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
            stamp_text="Assinado por %(signer)s\nEm %(ts)s", border_width=1
        ),
        new_field_spec=fields.SigFieldSpec(FIELD_NAME, box=STAMP_BOX),
    )
    return pdf_signer.sign_pdf(writer).getvalue()
```

O fluxo completo do post oficial: `sign_pdf(render_post_pdf(post),
load_signer(), "Publicação oficial")`, numa task, salvando no storage.

!!! danger "O `.pfx` é a sua caneta: trate como segredo"
    Quem tem o arquivo **e** a senha assina em seu nome. Nada de `.pfx` no git,
    na imagem Docker ou no `MEDIA_ROOT`. Monte como secret (Docker/Kubernetes)
    ou busque num cofre na hora de usar. Veja
    [Segredos no CI/CD](../sobre/ci-cd.md).

!!! warning "Use a API pública de carregamento"
    `SimpleSigner.load_pkcs12_data(...)` lê o `.pfx` direto dos bytes. É comum
    encontrar código que abre o PKCS#12 com `cryptography` e converte chave e
    certificado com funções **privadas** do pyHanko (prefixo `_`). Funciona até
    o próximo upgrade. Não precisa.

!!! warning "Assinatura válida não é assinatura confiável"
    O pyHanko garante que a assinatura está **íntegra**. Se o leitor de PDF
    mostra "confiável" depende de ele conhecer a cadeia da autoridade
    certificadora (no Brasil, a ICP-Brasil, validável no verificador do ITI).
    Um certificado autoassinado, ótimo para testes, aparece como "não
    confiável". Para validade de longo prazo, adicione carimbo do tempo
    (`timestamper=` com um servidor TSA).

!!! tip "`strict=False` para PDFs de terceiros"
    PDFs gerados por outras ferramentas às vezes têm uma estrutura interna fora
    do padrão (referência cruzada híbrida, por exemplo). `strict=False` aceita
    esses arquivos sem perder a validade da assinatura.

Para testar sem certificado real, gere um autoassinado numa fixture:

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
        render_post_pdf(published_post), signing.load_signer(), "Teste"
    )
    reader = PdfFileReader(io.BytesIO(signed))
    status = validate_pdf_signature(reader.embedded_signatures[0])
    assert status.intact
    assert status.valid
```

O `cache_clear()` é importante: como `load_signer` usa `@cache`, sem ele o
segundo teste reaproveita o certificado do primeiro.

**Combina com:** WeasyPrint (gera o PDF), pypdf (junta antes de assinar),
[Segurança](../referencia/security.md).

### 9. docxtpl — preencher um modelo Word

!!! quote "📖 Documentação oficial"
    [docxtpl.readthedocs.io](https://docxtpl.readthedocs.io/en/latest/)

O marketing desenhou o certificado no Word, com logo, fonte e borda. Em vez de
recriar isso em código, você escreve `{{ author }}` no próprio `.docx` e o
docxtpl preenche com Jinja.

```bash
uv add docxtpl
```

Crie `apps/blog/docx/author_certificate.docx` no Word ou LibreOffice com o texto
`Certificamos que {{ author }} publicou {{ posts }} posts. Emitido em {{
issued_on }}.`, formatado como quiser.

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
        filename=f"certificado-{slugify(author.display_name)}.docx",
    )
```

!!! danger "Sem `autoescape=True`, o texto some em silêncio"
    O `.docx` é XML por dentro. Por padrão o docxtpl **não** escapa o contexto:
    um autor chamado `Ana & <Bia>` gera XML inválido e o Word mostra só
    `Ana` (ou se recusa a abrir). Nenhuma exceção é levantada. Passe sempre
    `autoescape=True`.

!!! tip "Nome do arquivo: deixe o Django montar"
    Montar `Content-Disposition` na mão com `quote(nome)` quebra com acento e
    espaço em alguns navegadores. `FileResponse(..., as_attachment=True,
    filename=...)` gera o cabeçalho certo. O `slugify` ainda deixa o nome
    sem acento, bom para quem vai anexar num e-mail.

!!! warning "Digite a tag de uma vez só"
    O Word divide o texto em pedaços internos quando você edita no meio (corretor
    ortográfico, troca de formatação). Se `{{ author }}` ficar partido, a tag não
    é reconhecida. Ao criar o modelo, digite cada tag inteira, sem formatar
    pedaços dela.

!!! note "Precisa em PDF?"
    O docxtpl gera `.docx`. Para PDF, converta com o LibreOffice em modo headless
    (`soffice --headless --convert-to pdf`) numa task, ou desenhe o certificado
    em HTML e use o WeasyPrint.

**Combina com:** [Tasks](../referencia/tasks.md) (lote de certificados),
pyHanko (depois de converter para PDF).

### 10. msoffcrypto-tool — abrir arquivo Office com senha

!!! quote "📖 Documentação oficial"
    [msoffcrypto-tool.readthedocs.io](https://msoffcrypto-tool.readthedocs.io/en/latest/)

Parceiros que trocam planilhas com dados pessoais costumam **proteger com
senha**. O openpyxl não abre esses arquivos. O msoffcrypto-tool decifra para a
memória e entrega um arquivo comum.

```bash
uv add msoffcrypto-tool
```

A senha combinada fica no ambiente (`PARTNER_FILE_PASSWORD`), lida no settings.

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
        raise PostImportError("O arquivo não é um documento do Office.") from error
    except (InvalidKeyError, DecryptionError) as error:
        raise PostImportError("A senha do arquivo está incorreta.") from error
    decrypted.seek(0)
    return decrypted
```

E a importação da receita 2 passa a aceitar os dois casos:
`import_posts(open_office_file(upload, settings.PARTNER_FILE_PASSWORD), author)`.

!!! warning "Arquivo decifrado só na memória"
    Não salve a versão sem senha no disco nem no storage. Ela existe para ser
    lida e descartada; o original cifrado é o que fica guardado, se precisar.

!!! tip "Não precisa de `xlrd`"
    Código antigo decifra e abre o resultado com `xlrd`, às vezes com remendos
    para ele aceitar `.xlsx`. Desde a versão 2.0 o `xlrd` só lê `.xls`. Para
    `.xlsx`, entregue o `BytesIO` decifrado direto ao openpyxl.

**Combina com:** openpyxl (receita 2), [Configuração por
ambiente](../referencia/config-ambientes.md).

### 11. markdown-it-py — o autor escreve Markdown

!!! quote "📖 Documentação oficial"
    [markdown-it-py.readthedocs.io](https://markdown-it-py.readthedocs.io/en/latest/)

O markdown-it-py segue a especificação CommonMark à risca e é rápido. Um filtro
de template transforma o `post.body` em HTML.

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

!!! danger "O preset `commonmark` deixa HTML cru passar"
    `MarkdownIt("commonmark")` (e o padrão `MarkdownIt()`) vem com `html=True`:
    um `<script>` no texto sai **intacto** no HTML. Isso é aceitável para
    conteúdo que só a equipe escreve (páginas institucionais versionadas no
    repositório), não para texto de usuário. Para autores e leitores, use
    `"js-default"`, que escapa HTML e já traz tabelas e tachado.

!!! tip "Renderize uma vez, não a cada visita"
    Converter Markdown é barato, mas não é grátis. Em post muito lido, guarde o
    HTML num campo (`body_html`) preenchido no `save()`, ou em
    [cache](../referencia/cache.md).

**Combina com:** WeasyPrint (o mesmo HTML vira PDF),
[Templates](../referencia/templates.md), [Segurança](../referencia/security.md).

## Recap

- **pandas calcula, não formata.** Pivote com ele; escreva a planilha final com
  xlsxwriter. Datas com fuso precisam ser convertidas antes de ir para o Excel.
- **openpyxl lê** (com `read_only=True` + `close()`), **xlsxwriter escreve**
  (com `constant_memory`, sempre de cima para baixo, até 1.048.576 linhas por
  aba).
- Arquivo grande vai para uma **task** que salva no **storage**.
- **WeasyPrint** reaproveita template; em task, leia CSS do disco em vez de
  chamar o próprio site. **ReportLab** para layout absoluto e códigos de barras.
- **pypdf** junta e corta (adeus `PyPDF2`); **pdfminer.six** extrai texto com
  posição e fonte.
- **pyHanko** assina por último, com o `.pfx` tratado como segredo e a API
  pública de carregamento.
- **docxtpl** com `autoescape=True`; **msoffcrypto-tool** decifra só na memória;
  **markdown-it-py** com `js-default` para texto de usuário.

Voltar para [Receitas](index.md).
