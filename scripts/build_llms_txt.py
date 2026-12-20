"""Generate ``llms.txt`` and ``llms-full.txt`` for both locales after the MkDocs build.

Reads ``nav`` and ``nav_translations`` directly from ``mkdocs.yml`` so the
generated files always mirror the published navigation without duplicating it
in plugin configuration. Writes:

- ``site/llms.txt`` and ``site/llms-full.txt`` (Portuguese, default locale)
- ``site/en/llms.txt`` and ``site/en/llms-full.txt`` (English)

Usage:
    python scripts/build_llms_txt.py
"""

from __future__ import annotations

import pathlib
import re
import sys
from typing import Any, NamedTuple

import yaml

MKDOCS_CONFIG = pathlib.Path("mkdocs.yml")
DOCS_DIR = pathlib.Path("docs")
SITE_DIR = pathlib.Path("site")
BASE_URL = "https://mauriciobenjamin700.github.io/django-survival-guide/"
MAX_DESCRIPTION_LENGTH = 160

SITE_DESCRIPTIONS: dict[str, str] = {
    "pt": (
        "Aprenda Django moderno com tipagem clara, orientação a objetos e zero mágica."
    ),
    "en": (
        "Learn modern Django with clear typing, object orientation, and zero magic."
    ),
}

MARKDOWN_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
INLINE_CODE_RE = re.compile(r"`([^`]+)`")
EMPHASIS_RE = re.compile(r"(\*\*|__|\*|_)(.*?)\1")
SENTENCE_END_RE = re.compile(r"^(.+?[.!?])(?:\s|$)")
FENCE_RE = re.compile(r"^(`{3,}|~{3,})")


class _MkDocsLoader(yaml.SafeLoader):
    """YAML loader that ignores ``!!python/name:`` tags used by MkDocs extensions."""


def _ignore_python_name(
    loader: yaml.Loader,
    tag_suffix: str,
    node: yaml.Node,
) -> str:
    """Return the tag suffix as a plain string instead of importing the object.

    Args:
        loader: Active YAML loader instance.
        tag_suffix: Dotted Python path following ``!!python/name:``.
        node: Scalar YAML node attached to the tag.

    Returns:
        The dotted Python path string.
    """
    return tag_suffix


_MkDocsLoader.add_multi_constructor(
    "tag:yaml.org,2002:python/name:",
    _ignore_python_name,
)


class NavEntry(NamedTuple):
    """A single page entry extracted from ``mkdocs.yml``.

    Attributes:
        title: Localized page title.
        doc_path: Source markdown path relative to ``docs/`` (PT filename).
    """

    title: str
    doc_path: str


class NavSection(NamedTuple):
    """A top-level section in ``mkdocs.yml``.

    Attributes:
        title: Localized section heading.
        entries: Ordered pages belonging to this section.
    """

    title: str
    entries: list[NavEntry]


def load_mkdocs_config(path: pathlib.Path = MKDOCS_CONFIG) -> dict[str, Any]:
    """Load ``mkdocs.yml`` without importing Python objects from extension tags.

    Args:
        path: Path to the MkDocs configuration file.

    Returns:
        Parsed configuration mapping.
    """
    data: Any = yaml.load(path.read_text(encoding="utf-8"), Loader=_MkDocsLoader)
    if not isinstance(data, dict):
        raise ValueError(f"Expected mapping in {path}, got {type(data).__name__}.")
    return data


def extract_nav_translations(config: dict[str, Any], locale: str) -> dict[str, str]:
    """Extract ``nav_translations`` for a locale from the ``i18n`` plugin config.

    Args:
        config: Parsed ``mkdocs.yml`` mapping.
        locale: Target locale code (for example ``"en"``).

    Returns:
        Mapping from Portuguese nav labels to translated labels.
    """
    for plugin in config.get("plugins", []):
        if not isinstance(plugin, dict) or "i18n" not in plugin:
            continue
        i18n_cfg = plugin["i18n"]
        if not isinstance(i18n_cfg, dict):
            continue
        for language in i18n_cfg.get("languages", []):
            if isinstance(language, dict) and language.get("locale") == locale:
                translations = language.get("nav_translations", {})
                if isinstance(translations, dict):
                    return {str(k): str(v) for k, v in translations.items()}
    return {}


def parse_nav(
    config: dict[str, Any],
    translations: dict[str, str],
) -> list[NavSection]:
    """Convert the ``nav`` structure into ordered sections with localized labels.

    Args:
        config: Parsed ``mkdocs.yml`` mapping.
        translations: Mapping from source nav labels to target locale labels.

    Returns:
        Ordered list of navigation sections.
    """
    sections: list[NavSection] = []
    for item in config.get("nav", []):
        if not isinstance(item, dict):
            continue
        for raw_label, raw_value in item.items():
            label = translations.get(str(raw_label), str(raw_label))
            if isinstance(raw_value, str):
                sections.append(
                    NavSection(title=label, entries=[NavEntry(label, raw_value)])
                )
            elif isinstance(raw_value, list):
                entries: list[NavEntry] = []
                _collect_entries(raw_value, translations, entries)
                if entries:
                    sections.append(NavSection(title=label, entries=entries))
    return sections


def _collect_entries(
    items: list[Any],
    translations: dict[str, str],
    out: list[NavEntry],
) -> None:
    """Recursively flatten nested nav items into ``out``.

    Args:
        items: Raw nav list entries from ``mkdocs.yml``.
        translations: Mapping from source nav labels to target locale labels.
        out: Accumulator list for leaf page entries.
    """
    for item in items:
        if not isinstance(item, dict):
            continue
        for raw_label, raw_value in item.items():
            label = translations.get(str(raw_label), str(raw_label))
            if isinstance(raw_value, str):
                out.append(NavEntry(label, raw_value))
            elif isinstance(raw_value, list):
                _collect_entries(raw_value, translations, out)


def resolve_doc_file(doc_path: str, locale: str) -> pathlib.Path:
    """Resolve the markdown source file for a nav entry and locale.

    Args:
        doc_path: Nav path relative to ``docs/`` (always the PT filename).
        locale: Target locale code (``"pt"`` or ``"en"``).

    Returns:
        Path to the markdown file inside ``DOCS_DIR``.
    """
    relative = pathlib.PurePosixPath(doc_path)
    if locale == "en":
        relative = relative.with_name(f"{relative.stem}.en{relative.suffix}")
    return DOCS_DIR.joinpath(*relative.parts)


def build_page_url(doc_path: str, locale: str) -> str:
    """Build the published absolute URL for a page.

    Args:
        doc_path: Nav path relative to ``docs/``.
        locale: Target locale code (``"pt"`` or ``"en"``).

    Returns:
        Absolute URL ending with a trailing slash.
    """
    prefix = f"{BASE_URL}en/" if locale == "en" else BASE_URL
    if doc_path == "index.md":
        return prefix
    if doc_path.endswith("/index.md"):
        return f"{prefix}{doc_path.removesuffix('index.md')}"
    return f"{prefix}{doc_path.removesuffix('.md')}/"


def _strip_inline_markdown(text: str) -> str:
    """Simplify inline markdown syntax for single-line index descriptions.

    Args:
        text: Raw markdown paragraph text.

    Returns:
        Plain text with links, emphasis, and whitespace normalized.
    """
    cleaned = MARKDOWN_LINK_RE.sub(r"\1", text)
    cleaned = INLINE_CODE_RE.sub(r"\1", cleaned)
    cleaned = EMPHASIS_RE.sub(r"\2", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def _truncate_description(text: str, limit: int = MAX_DESCRIPTION_LENGTH) -> str:
    """Extract the first sentence and cap it at ``limit`` characters.

    Args:
        text: Cleaned prose paragraph.
        limit: Maximum character length.

    Returns:
        A single-line summary string.
    """
    match = SENTENCE_END_RE.match(text)
    sentence = match.group(1) if match else text
    if len(sentence) <= limit:
        return sentence
    cut = sentence[: limit - 1].rsplit(" ", 1)[0].rstrip(",;:")
    return f"{cut}…"


def extract_description(markdown: str) -> str:
    """Extract the first sentence of the first prose paragraph in a page.

    Skips headings, admonitions (and their indented bodies), fenced code
    blocks, HTML blocks, blockquotes, tables, lists, and horizontal rules.

    Args:
        markdown: Raw markdown source of the page.

    Returns:
        Short summary string, or an empty string when no prose is found.
    """
    paragraph_lines: list[str] = []
    in_fence = False
    fence_marker = ""
    in_admonition = False

    for line in markdown.splitlines():
        stripped = line.strip()

        if in_fence:
            if stripped.startswith(fence_marker):
                in_fence = False
                fence_marker = ""
            continue

        fence_match = FENCE_RE.match(stripped)
        if fence_match:
            if paragraph_lines:
                break
            in_fence = True
            fence_marker = fence_match.group(1)[0] * 3
            continue

        if in_admonition:
            if not stripped or line.startswith(("    ", "\t")):
                continue
            in_admonition = False

        if stripped.startswith(("!!!", "???")):
            if paragraph_lines:
                break
            in_admonition = True
            continue

        if not stripped:
            if paragraph_lines:
                break
            continue

        if stripped.startswith(("#", ">", "|", "<", "---", "***", "- ", "* ", "+ ")):
            if paragraph_lines:
                break
            continue

        if re.match(r"^\d+\.\s", stripped):
            if paragraph_lines:
                break
            continue

        paragraph_lines.append(stripped)

    if not paragraph_lines:
        return ""

    return _truncate_description(_strip_inline_markdown(" ".join(paragraph_lines)))


def render_llms_txt(
    site_name: str,
    description: str,
    sections: list[NavSection],
    locale: str,
) -> str:
    """Render the concise ``llms.txt`` index following the llmstxt.org format.

    Args:
        site_name: Site title for the H1 heading.
        description: Short summary for the blockquote below the title.
        sections: Ordered localized navigation sections.
        locale: Target locale code (``"pt"`` or ``"en"``).

    Returns:
        Formatted ``llms.txt`` content ending with a newline.
    """
    lines: list[str] = [f"# {site_name}", "", f"> {description}", ""]
    for section in sections:
        lines.append(f"## {section.title}")
        lines.append("")
        for entry in section.entries:
            source = resolve_doc_file(entry.doc_path, locale)
            url = build_page_url(entry.doc_path, locale)
            summary = extract_description(source.read_text(encoding="utf-8"))
            if summary:
                lines.append(f"- [{entry.title}]({url}): {summary}")
            else:
                lines.append(f"- [{entry.title}]({url})")
        lines.append("")
    return "\n".join(lines)


def render_llms_full_txt(
    site_name: str,
    description: str,
    sections: list[NavSection],
    locale: str,
) -> str:
    """Render ``llms-full.txt`` with the raw markdown of every page in nav order.

    Args:
        site_name: Site title for the H1 heading.
        description: Short summary for the blockquote below the title.
        sections: Ordered localized navigation sections.
        locale: Target locale code (``"pt"`` or ``"en"``).

    Returns:
        Concatenated ``llms-full.txt`` content ending with a newline.
    """
    blocks: list[str] = [f"# {site_name}\n\n> {description}"]
    for section in sections:
        for entry in section.entries:
            source = resolve_doc_file(entry.doc_path, locale)
            url = build_page_url(entry.doc_path, locale)
            body = source.read_text(encoding="utf-8").strip()
            blocks.append(f"# {entry.title}\n\nSource: {url}\n\n{body}")
    return "\n\n".join(blocks) + "\n"


def build_all() -> int:
    """Generate both ``llms.txt`` and ``llms-full.txt`` for ``pt`` and ``en``.

    Returns:
        ``0`` on success, ``1`` if any referenced markdown file is missing.
    """
    config = load_mkdocs_config()
    site_name = str(config.get("site_name", "Django Survival Guide"))

    for locale in ("pt", "en"):
        translations = (
            extract_nav_translations(config, locale) if locale != "pt" else {}
        )
        sections = parse_nav(config, translations)
        missing = [
            resolve_doc_file(entry.doc_path, locale)
            for section in sections
            for entry in section.entries
            if not resolve_doc_file(entry.doc_path, locale).exists()
        ]
        if missing:
            for path in missing:
                print(f"Missing markdown file: {path}", file=sys.stderr)
            return 1

        output_dir = SITE_DIR / locale if locale != "pt" else SITE_DIR
        output_dir.mkdir(parents=True, exist_ok=True)
        description = SITE_DESCRIPTIONS[locale]

        llms_path = output_dir / "llms.txt"
        llms_full_path = output_dir / "llms-full.txt"
        llms_path.write_text(
            render_llms_txt(site_name, description, sections, locale),
            encoding="utf-8",
        )
        llms_full_path.write_text(
            render_llms_full_txt(site_name, description, sections, locale),
            encoding="utf-8",
        )
        page_count = sum(len(section.entries) for section in sections)
        print(
            f"[{locale}] {page_count} pages -> "
            f"{llms_path} ({llms_path.stat().st_size / 1024:.1f} KB), "
            f"{llms_full_path} ({llms_full_path.stat().st_size / 1024:.1f} KB)"
        )

    return 0


if __name__ == "__main__":
    sys.exit(build_all())
