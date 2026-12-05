"""Emit Typst source from a :class:`ParsedCorpus`.

Generates a self-contained ``.typ`` file that imports the project
templates, applies the ``edition`` show rule with the document's
metadata, and then walks the body blocks in order. Helper template
functions (``paragraph-num``, ``chapter-divider``, …) are imported from
``templates/lib/typography.typ`` so they're in scope for the body.

The emitter is a pure layout layer: every semantic decision (which
heading is a chapter divider, what counts as a signature, where the
paragraph number lives) is already resolved in the parser and encoded
as a typed corpus block. The walk here is a straight dispatch on
``block.kind``.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime

from .corpus_reader import ParsedCorpus
from .markdown import inline_to_typst, inline_to_typst_markup, wrap_section_opening


def emit_typst(parsed: ParsedCorpus) -> str:
    """Render *parsed* to a Typst source string."""
    meta = parsed.meta
    promulgated = _coerce_date(meta.get("promulgated"))

    lines: list[str] = [
        '#import "/templates/lib/typography.typ": '
        "paragraph-num, section-heading, chapter-divider, "
        "salutation, dateline, signature, block-quote, verse, section-break",
        "",
        '#import "/templates/default.typ": edition, section-opening',
        "",
        "#show: edition.with(",
        f"  title: {_quote(meta.get('title', ''))},",
        f"  subtitle: {_quote_optional(meta.get('subtitle'))},",
        f"  document-type: {_quote_optional(meta.get('document_type'))},",
        f"  author-rubric: {_quote_optional(meta.get('author_rubric'))},",
        f"  author: {_quote(_author(meta))},",
        f"  promulgated: {_typst_date(promulgated)},",
        f"  incipit: {_quote_optional(meta.get('incipit'))},",
        f"  source-url: {_quote(meta.get('source_url', ''))},",
        f"  fetch-date: {_quote(_today())},",
        ")",
        "",
    ]

    first_para_in_section = True

    for block in parsed.blocks:
        wrapper = _WRAPPED_BLOCKS.get(block.kind)
        if wrapper is not None:
            func, convert = wrapper
            lines.append(f"#{func}({convert(block.text, parsed.footnotes)})")
        elif block.kind == "section":
            lines.append(f"#section-heading({_quote(block.text)})")
            first_para_in_section = True
        elif block.kind == "chapter-divider":
            numeral = (block.numeral or "") + "."
            lines.append(f"#chapter-divider({_quote(numeral)}, {_quote(block.text)})")
            first_para_in_section = True
        elif block.kind == "section-break":
            lines.append("#section-break()")
            first_para_in_section = True
        elif block.kind == "paragraph":
            markup = inline_to_typst_markup(block.text, parsed.footnotes)
            opening = f"#paragraph-num({block.number}) " if block.number else ""
            if first_para_in_section:
                markup = wrap_section_opening(markup)
                first_para_in_section = False
            lines.append(opening + markup)
        elif block.kind == "continuation":
            lines.append(inline_to_typst_markup(block.text, parsed.footnotes))
        else:
            continue
        lines.append("")

    return "\n".join(lines)


# ---- internals ----------------------------------------------------------


def _lines_to_typst(text: str, footnotes: dict[int, str]) -> str:
    """Like :func:`inline_to_typst`, but each ``\\n`` becomes a Typst line
    break. Escaping never introduces a newline, so every newline in the
    converted markup is one the corpus asked for."""
    return "[" + inline_to_typst_markup(text, footnotes).replace("\n", " \\\n") + "]"


# Block kinds rendered as one template call around their converted text:
# kind → (template function, Markdown → Typst content converter).
_WRAPPED_BLOCKS: dict[str, tuple[str, Callable[[str, dict[int, str]], str]]] = {
    "salutation": ("salutation", inline_to_typst),
    "quote": ("block-quote", inline_to_typst),
    "verse": ("verse", _lines_to_typst),
    "dateline": ("dateline", inline_to_typst),
    "signature": ("signature", _lines_to_typst),
}


def _author(meta: dict) -> str:
    # Corpus files written before the ``pope`` → ``author`` rename are
    # hand-edited artifacts; keep reading them rather than forcing a re-ingest.
    return meta.get("author") or meta.get("pope") or ""


def _quote(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _quote_optional(value: object) -> str:
    if value is None or value == "":
        return "none"
    return _quote(str(value))


def _typst_date(value: date | None) -> str:
    if value is None:
        return "none"
    return f"datetime(year: {value.year}, month: {value.month}, day: {value.day})"


def _coerce_date(value: object) -> date | None:
    if value is None:
        return None
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        return date.fromisoformat(value)
    raise TypeError(f"unexpected date value: {value!r}")


def _today() -> str:
    return datetime.now(tz=UTC).date().isoformat()
