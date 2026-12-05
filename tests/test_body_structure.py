"""End-to-end body-structure decisions in :func:`encyclicals_press.parse.parse`,
exercised on small synthetic pages."""

from __future__ import annotations

from encyclicals_press.parse import parse
from encyclicals_press.schema import Encyclical


def _page(body: str) -> str:
    return (
        '<html><body><div class="vaticanrichtext">'
        '<p align="center">ENCYCLICAL LETTER<br>TESTUM<br>OF HIS HOLINESS<br>LEO XIV</p>'
        f"{body}"
        "<p><i>Given in Rome, on 1 May 2026.</i></p><p><b>LEO PP. XIV</b></p>"
        "</div></body></html>"
    )


def _parse(body: str) -> Encyclical:
    return parse(_page(body), slug="testum", emit_warnings=False)


def test_stacked_headings_are_all_kept_outermost_first() -> None:
    enc = _parse(
        "<p><b>I. POLLUTION AND CLIMATE CHANGE</b></p>"
        "<p><i>Pollution, waste and the throwaway culture</i></p>"
        "<p>1. Body.</p><p><i>Climate as a common good</i></p><p>2. More.</p>"
    )
    sections = [p.section for p in enc.paragraphs if p.number]
    # "I. POLLUTION…" opens a chapter here (no CHAPTER preambles), so the
    # stack starts at the italic subsection; stack two plain headings instead.
    assert sections[0] == "Pollution, waste and the throwaway culture"
    assert sections[1] == "Climate as a common good"


def test_plain_headings_with_nothing_between_stack() -> None:
    enc = _parse(
        "<p><i><b>Magisterial Interventions</b></i></p><p><i>Early Interventions</i></p>"
        "<p>1. Body.</p>"
    )
    assert enc.paragraphs[0].section == "Magisterial Interventions\nEarly Interventions"


def test_roman_headings_are_sections_once_chapters_use_preambles() -> None:
    enc = _parse(
        "<p>CHAPTER ONE</p><p><b>WHAT IS HAPPENING</b></p><p>1. Body.</p>"
        "<p><b>I. POLLUTION AND CLIMATE CHANGE</b></p><p>2. More.</p>"
    )
    p2 = next(p for p in enc.paragraphs if p.number == 2)
    assert p2.chapter == "I. What Is Happening"
    assert p2.section == "I. POLLUTION AND CLIMATE CHANGE"


def test_unnumbered_opening_becomes_paragraph_one() -> None:
    enc = _parse("<p>The opening prose.</p><p>More opening prose.</p><p>2. Second.</p>")
    numbered = [(p.number, p.text) for p in enc.paragraphs if p.number]
    assert numbered[0] == (1, "The opening prose.")
    assert [n for n, _ in numbered] == [1, 2]


def test_dropped_leading_digit_is_repaired_from_its_neighbours() -> None:
    # Ecclesiam Suam: "62.", "3.", "64."
    enc = _parse("<p>62. Sixty-two.</p><p>3. Typo.</p><p>64. Sixty-four.</p>")
    assert [p.number for p in enc.paragraphs if p.number] == [62, 63, 64]


def test_numbered_caps_label_is_a_section_not_a_paragraph() -> None:
    enc = _parse(
        '<p align="center">1. REASONS FOR PRIESTLY CELIBACY</p><p>1. Body.</p><p>2. More.</p>'
    )
    assert [p.number for p in enc.paragraphs if p.number] == [1, 2]
    assert enc.paragraphs[0].section == "1. REASONS FOR PRIESTLY CELIBACY"


def test_number_split_by_emphasis_or_spaced_period() -> None:
    # Humanae Vitae "1<b>4.</b>", Redemptor Hominis "10 ."
    enc = _parse("<p>13. Thirteen.</p><p>1<b>4.</b> Fourteen.</p><p>15 . Fifteen.</p>")
    assert [p.number for p in enc.paragraphs if p.number] == [13, 14, 15]


def test_set_off_blocks_carry_their_passage_but_no_number() -> None:
    enc = _parse(
        "<p><b>Poetry</b></p><p>1. Intro:</p>"
        "<blockquote><p><i>line one<br>line two</i></p></blockquote>"
        '<p align="center">*</p><p>2. After.</p>'
    )
    verse = next(p for p in enc.paragraphs if p.kind == "verse")
    brk = next(p for p in enc.paragraphs if p.kind == "section-break")
    assert verse.text == "*line one\nline two*"
    assert verse.number is None and verse.section == "Poetry"
    assert brk.text == ""


def test_a_caps_label_after_the_signature_is_not_a_second_signatory() -> None:
    page = _page("<p>1. Body.</p>").replace("</div>", "<p>NOTES</p></div>")
    enc = parse(page, slug="testum", emit_warnings=False)
    assert [p.text for p in enc.paragraphs if p.kind == "signature"] == ["LEO PP. XIV"]
