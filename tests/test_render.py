"""Tests for the corpus → Typst render path (pure layout over parser decisions)."""

from __future__ import annotations

from datetime import date

import yaml

from encyclicals_press.md_writer import render_markdown
from encyclicals_press.render.corpus_reader import ParsedCorpus, _parse_blocks
from encyclicals_press.render.markdown import escape_typst, inline_to_typst_markup
from encyclicals_press.render.typst_emitter import emit_typst
from encyclicals_press.schema import Encyclical, Paragraph


def test_line_start_markers_are_escaped() -> None:
    # "#emph[/ E tu…" made Typst read a term list and fail with "expected colon".
    assert escape_typst("/ E tu") == "\\/ E tu"
    assert escape_typst("- a") == "\\- a"
    assert escape_typst("1. b") == "1\\. b"
    assert escape_typst("x\n= h") == "x\n\\= h"
    assert escape_typst("a / b — c") == "a / b — c"


def test_emphasis_contents_are_converted_not_escaped() -> None:
    out = inline_to_typst_markup("*[General Audience](https://x/y.html)* (2024)", {})
    assert out == '#emph[#link("https://x/y.html")[General Audience]] (2024)'


def test_italic_may_span_a_line_break() -> None:
    assert inline_to_typst_markup("*one\ntwo*", {}) == "#emph[one\ntwo]"


def _corpus(blocks_md: str) -> ParsedCorpus:
    return ParsedCorpus(
        meta={"title": "T", "author": "A", "promulgated": "2025-01-01"},
        blocks=_parse_blocks(blocks_md),
    )


def test_verse_and_signature_lines_become_typst_line_breaks() -> None:
    src = emit_typst(
        _corpus(
            "::: {.verse}\n*one\ntwo*\n:::\n\n"
            "::: {.signature}\nName\n*Office*\n:::\n\n"
            "::: {.quote}\nA quoted\nwrapped line.\n:::\n\n"
            "::: {.section-break}\n:::\n"
        )
    )
    assert "#verse([#emph[one \\\ntwo]])" in src
    assert "#signature([Name \\\n#emph[Office]])" in src
    assert "#block-quote([A quoted wrapped line.])" in src
    assert "#section-break()" in src


def test_salutation_keeps_addressee_and_greeting_on_separate_lines() -> None:
    src = emit_typst(_corpus("::: {.salutation}\nTo the Bishops\nVenerable Brothers\n:::\n"))
    assert "#salutation([To the Bishops \\\nVenerable Brothers])" in src


def test_legacy_pope_key_still_feeds_the_author() -> None:
    src = emit_typst(ParsedCorpus(meta={"title": "T", "pope": "Leo XIV"}, blocks=[]))
    assert 'author: "Leo XIV"' in src


def test_stacked_section_headings_each_get_a_heading_line() -> None:
    enc = Encyclical(
        title_slug="t",
        author_slug="a",
        publication_date_slug="2000-01-01",
        title="T",
        subtitle=None,
        author="A",
        promulgated=date(2000, 1, 1),
        incipit="T",
        salutation="",
        paragraphs=[Paragraph(number=1, section="Outer\nInner", text="Body.")],
        footnotes=[],
        source_url="",
    )
    md = render_markdown(enc)
    assert "## Outer\n\n## Inner\n\n::: {.paragraph n=1}" in md


def test_missing_incipit_reaches_the_template_as_none() -> None:
    enc = Encyclical(
        title_slug="t",
        author_slug="a",
        publication_date_slug="2000-01-01",
        title="Una Caro",
        subtitle=None,
        author="A",
        promulgated=date(2000, 1, 1),
        incipit=None,
        salutation="",
        paragraphs=[],
        footnotes=[],
        source_url="",
    )
    md = render_markdown(enc)
    assert "incipit: null" in md
    meta = yaml.safe_load(md.split("---\n")[1])
    assert "  incipit: none," in emit_typst(ParsedCorpus(meta=meta, blocks=[]))
