"""Intermediate schema for encyclicals.

Flat by design — the corpus Markdown is the artifact users read and hand-edit, and
the schema is just the data carrier between stages (parse, normalize, render). Resist
the urge to grow this into a block tree.
"""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict

ParagraphKind = Literal["prose", "quote", "verse", "section-break", "dateline", "signature"]
"""The typographic role of a :class:`Paragraph`, decided by the parser.

* ``prose`` — ordinary body text, numbered or continuation.
* ``quote`` — a set-off (block) quotation.
* ``verse`` — a set-off quotation whose line breaks matter; lines are
  separated by ``\\n`` in :attr:`Paragraph.text`.
* ``section-break`` — a typographic separator (``*``) between passages;
  :attr:`Paragraph.text` is empty.
* ``dateline`` — the closing "Given in Rome…" line.
* ``signature`` — a signatory block; one line per ``\\n``.
"""


class Paragraph(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: ParagraphKind = "prose"
    """What role this block plays. The renderer dispatches on it and never
    re-derives it from the text."""

    number: int | None
    """The encyclical paragraph number (1, 2, ...). ``None`` for continuation
    paragraphs that share a number with the preceding one, and for prose that
    sits outside the numbered body (the closing dateline and signature)."""

    chapter: str | None = None
    """The most recent Roman-numeral chapter divider above this paragraph,
    as ``"I. Inheritance"`` / ``"II. The Mystery"`` etc. The renderer
    promotes this to a ``#chapter-divider`` block. ``None`` for documents
    without explicit chapter dividers."""

    section: str | None
    """The most recent heading-like paragraph above this one in document order.
    Carried, not nested — the corpus is too lightly structured to justify a tree.
    When headings stack with no prose between them (a section title over its
    first subsection), all of them are kept, joined by ``\\n``, outermost first."""

    text: str
    """Inline Markdown. Footnote references appear as ``[^N]``; italic spans as
    ``*span*``; scripture/source links as ``[text](url)``."""


class Footnote(BaseModel):
    model_config = ConfigDict(extra="forbid")

    number: int
    text: str
    """Inline Markdown, same conventions as :attr:`Paragraph.text`."""


class Encyclical(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title_slug: str
    """Kebab-case identifier derived from the title — e.g. ``redemptor-hominis``.
    Used as the corpus filename and as the last component of output PDF names."""

    author_slug: str
    """Kebab-case slug for the issuing author — e.g. ``john-paul-ii`` or
    ``dicastery-for-the-doctrine-of-the-faith``. Used as the corpus
    subdirectory and as the middle component of output PDF names. Derived
    from :attr:`author` at parse time; hand-editable thereafter."""

    publication_date_slug: str
    """ISO date slug for the promulgation — e.g. ``1979-03-04``. Stored
    explicitly so output filenames are self-describing without re-deriving
    from :attr:`promulgated`."""

    title: str
    subtitle: str | None
    author: str
    """Display name of the issuing authority: the pope for an encyclical
    (``Benedict XVI``), a dicastery for a curial document."""

    author_rubric: str | None = None
    """The small-caps line set above :attr:`author` on the title page
    (``Of His Holiness``). ``None`` when the author needs no introduction."""

    document_type: str | None = None
    """The document's genre as its title block names it (``Encyclical
    Letter``, ``Doctrinal Note``). Set as the title-page rubric."""

    promulgated: date
    incipit: str | None
    """The Latin opening words set on the title page (*Spe salvi facti
    sumus*). ``None`` when they would only repeat :attr:`title`."""
    salutation: str
    """The full opening salutation block (``"To the Bishops, Priests and Deacons..."``)
    rendered as a SCOTUS-style rubric preamble before the numbered body. One
    line per ``\\n``: the addressees, then any greeting (``Venerable Brothers,
    Health and Apostolic Benediction``) on a line of its own."""

    paragraphs: list[Paragraph]
    footnotes: list[Footnote]
    source_url: str
