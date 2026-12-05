"""Regression tests against the Una Caro fixture — the older ``roman_curia``
page template (DDF Doctrinal Note, 2025). Lorem-ipsum'd like every fixture;
the structure the parser depends on is the real page's."""

from __future__ import annotations

from collections import Counter
from datetime import date
from pathlib import Path

import pytest

from encyclicals_press.md_writer import render_markdown
from encyclicals_press.parse import parse
from encyclicals_press.render.corpus_reader import _parse_blocks
from encyclicals_press.schema import Encyclical

FIXTURE = Path(__file__).parent / "fixtures" / "una-caro.html"


@pytest.fixture(scope="module")
def una_caro() -> Encyclical:
    return parse(FIXTURE.read_text(encoding="utf-8"), slug="una-caro", emit_warnings=False)


def test_title_block_names_a_curial_author_and_genre(una_caro: Encyclical) -> None:
    assert una_caro.title == "Una Caro"
    assert una_caro.author == "Dicastery for the Doctrine of the Faith"
    assert una_caro.author_slug == "dicastery-for-the-doctrine-of-the-faith"
    assert una_caro.author_rubric is None
    assert una_caro.document_type == "Doctrinal Note"
    assert una_caro.subtitle == (
        "In Praise of Monogamy\n"
        "On the Value of Matrimony as an Exclusive Union and Mutual Belonging"
    )
    assert una_caro.promulgated == date(2025, 11, 25)
    assert una_caro.source_url.endswith("rc_ddf_doc_20251125_una-caro_en.html")


def test_numbering_and_footnotes_are_complete(una_caro: Encyclical) -> None:
    assert [p.number for p in una_caro.paragraphs if p.number] == list(range(1, 157))
    assert [f.number for f in una_caro.footnotes] == list(range(1, 257))
    assert una_caro.footnotes[0].text, "footnote 1 sits outside any <p>"


def test_presentation_survives_the_toc_and_keeps_its_signoff(una_caro: Encyclical) -> None:
    first = una_caro.paragraphs[0]
    assert first.section == "Presentation" and first.number is None
    presentation = [p for p in una_caro.paragraphs if p.section == "Presentation"]
    assert [p.kind for p in presentation] == ["prose"] * 5 + ["signature"]
    assert presentation[-1].text.count("\n") == 1  # name over office


def test_chapters_and_stacked_headings(una_caro: Encyclical) -> None:
    chapters = list(dict.fromkeys(p.chapter for p in una_caro.paragraphs if p.chapter))
    assert [c.split(".")[0] for c in chapters] == ["I", "II", "III", "IV", "V", "VI", "VII"]
    assert any(
        p.section == "Magisterial Interventions\nEarly Interventions" for p in una_caro.paragraphs
    )


def test_set_off_blocks(una_caro: Encyclical) -> None:
    kinds = Counter(p.kind for p in una_caro.paragraphs)
    assert kinds["verse"] == 7  # the poems in §109–113
    assert kinds["quote"] == 7  # the (a)(b)(c) list in §145 and the (a)–(d) list in §152
    assert kinds["section-break"] == 1  # after §81
    assert all("\n" in p.text for p in una_caro.paragraphs if p.kind == "verse")


def test_closing_matter(una_caro: Encyclical) -> None:
    closing = [p for p in una_caro.paragraphs if p.kind in {"dateline", "signature"}][-4:]
    assert [p.kind for p in closing] == ["dateline", "signature", "signature", "signature"]
    assert "Given in Rome" in closing[0].text
    assert "Leo PP. XIV" in closing[-1].text
    # The italic approval note before the dateline is prose, not a heading.
    approval = una_caro.paragraphs[-5]
    assert approval.kind == "prose" and approval.section != approval.text


def test_corpus_round_trip_keeps_block_kinds(una_caro: Encyclical) -> None:
    md = render_markdown(una_caro)
    body = md.split("\n---\n", 1)[1].split("\n## Footnotes\n")[0]
    blocks = _parse_blocks(body)
    kinds = Counter(b.kind for b in blocks)
    assert kinds["verse"] == 7 and kinds["quote"] == 7 and kinds["section-break"] == 1
    assert kinds["signature"] == 4 and kinds["dateline"] == 1
    verse = next(b for b in blocks if b.kind == "verse")
    assert "\n" in verse.text
