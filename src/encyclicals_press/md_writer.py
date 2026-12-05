"""Serialize an :class:`Encyclical` to corpus Markdown.

Output convention (Pandoc-flavored Markdown):

* YAML frontmatter carrying every metadata field.
* Section headings as ``## Heading``.
* Roman-numeral chapter dividers as ``::: {.chapter-divider numeral=I}``
  fenced divs — distinct from regular section headings so the renderer
  doesn't need to classify by regex.
* Numbered paragraphs as fenced divs::

      ::: {.paragraph n=49}
      Body text with [^12] inline footnote markers.
      :::

* Unnumbered continuation prose as a plain paragraph (no fence).
* Every non-prose block (closing dateline, signatures, …) as a fenced
  div named after its :attr:`Paragraph.kind`. The parser decides the
  kind; this module only serializes it.
* Footnotes at the tail as Pandoc-style ``[^N]: text``.

This file is the project's actual product — it is meant to be hand-edited.
Keep the format readable.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from .schema import Encyclical, Paragraph

# A chapter divider section is a Roman-numeral preamble plus title text,
# produced by the parser's ``flush_chapter`` path. The md_writer promotes
# these to typed fence blocks so the renderer doesn't have to rediscover
# the structure via regex.
_CHAPTER_SECTION_RE = re.compile(r"^([IVXLCDM]+)\.\s*(.*)$")


def write_markdown(enc: Encyclical, out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(render_markdown(enc), encoding="utf-8", newline="\n")


def render_markdown(enc: Encyclical) -> str:
    return "".join(
        [
            _render_frontmatter(enc),
            "\n",
            _render_salutation(enc),
            _render_body(enc),
            _render_footnotes(enc),
        ]
    )


def _render_frontmatter(enc: Encyclical) -> str:
    data = {
        "title_slug": enc.title_slug,
        "author_slug": enc.author_slug,
        "publication_date_slug": enc.publication_date_slug,
        "title": enc.title,
        "subtitle": enc.subtitle,
        "document_type": enc.document_type,
        "author_rubric": enc.author_rubric,
        "author": enc.author,
        "promulgated": enc.promulgated.isoformat(),
        "incipit": enc.incipit,
        "salutation": enc.salutation,
        "source_url": enc.source_url,
    }
    body = yaml.safe_dump(data, sort_keys=False, allow_unicode=True, default_flow_style=False)
    return f"---\n{body}---\n"


def _render_salutation(enc: Encyclical) -> str:
    if not enc.salutation:
        return ""
    return f"::: {{.salutation}}\n{enc.salutation}\n:::\n\n"


def _render_body(enc: Encyclical) -> str:
    chunks: list[str] = []
    current_chapter: str | None = None
    current_section: str | None = None
    for p in enc.paragraphs:
        if p.chapter != current_chapter and p.chapter is not None:
            chunks.append(_render_chapter_divider(p.chapter))
            current_chapter = p.chapter
            current_section = None  # any prior section was inside the old chapter
        if p.section != current_section and p.section is not None:
            chunks.extend(f"## {heading}\n\n" for heading in p.section.split("\n"))
            current_section = p.section
        chunks.append(_render_paragraph(p))
    return "".join(chunks)


def _render_chapter_divider(chapter: str) -> str:
    """Emit a ``::: {.chapter-divider numeral=I}`` fence.

    ``chapter`` arrives in the canonical ``"I. Title"`` form the parser
    emits. A malformed value (no Roman prefix) falls back to a section
    heading so we never silently swallow content.
    """
    m = _CHAPTER_SECTION_RE.match(chapter)
    if m is None:
        return f"## {chapter}\n\n"
    numeral, title = m.group(1), m.group(2).strip()
    if not title:
        return f"::: {{.chapter-divider numeral={numeral}}}\n:::\n\n"
    return f"::: {{.chapter-divider numeral={numeral}}}\n{title}\n:::\n\n"


def _render_paragraph(p: Paragraph) -> str:
    if p.kind != "prose":
        body = f"{p.text}\n" if p.text else ""
        return f"::: {{.{p.kind}}}\n{body}:::\n\n"
    if p.number is None:
        # Continuation paragraph; emit as plain Markdown.
        return f"{p.text}\n\n"
    return f"::: {{.paragraph n={p.number}}}\n{p.text}\n:::\n\n"


def _render_footnotes(enc: Encyclical) -> str:
    if not enc.footnotes:
        return ""
    lines = ["\n## Footnotes\n\n"]
    for f in enc.footnotes:
        lines.append(f"[^{f.number}]: {f.text}\n\n")
    return "".join(lines)
