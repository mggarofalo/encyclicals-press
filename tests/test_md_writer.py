"""Tests for :mod:`encyclicals_press.md_writer` — pure serialization of parser decisions."""

from __future__ import annotations

from datetime import date

from encyclicals_press.md_writer import render_markdown
from encyclicals_press.schema import Encyclical, Paragraph


def _enc(paragraphs: list[Paragraph]) -> Encyclical:
    return Encyclical(
        title_slug="t",
        author_slug="a",
        publication_date_slug="2000-01-01",
        title="T",
        subtitle=None,
        author="P",
        promulgated=date(2000, 1, 1),
        incipit="T",
        salutation="",
        paragraphs=paragraphs,
        footnotes=[],
        source_url="",
    )


def test_kind_drives_fence_not_surface_text() -> None:
    # A non-italic dateline and a lower-case signature still get their fences,
    # because the parser said so — the writer doesn't re-classify by pattern.
    md = render_markdown(
        _enc(
            [
                Paragraph(number=1, section=None, text="Body."),
                Paragraph(kind="dateline", number=None, section=None, text="Given in Rome."),
                Paragraph(kind="signature", number=None, section=None, text="Someone"),
            ]
        )
    )
    assert "::: {.paragraph n=1}\nBody.\n:::" in md
    assert "::: {.dateline}\nGiven in Rome.\n:::" in md
    assert "::: {.signature}\nSomeone\n:::" in md


def test_short_uppercase_prose_is_not_promoted_to_signature() -> None:
    md = render_markdown(_enc([Paragraph(number=None, section=None, text="AMEN.")]))
    assert ".signature" not in md
    assert "AMEN.\n\n" in md
