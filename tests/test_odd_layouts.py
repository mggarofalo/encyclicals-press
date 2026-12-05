"""Heuristics for layouts beyond the modern encyclical template.

Each test pins one decision with a minimal inline HTML snippet shaped like
the vatican.va markup that motivated it — mostly the older ``roman_curia``
template used by Una Caro (DDF, 2025), plus the encyclical quirks found
while bringing the whole documented list through the pipeline.
"""

from __future__ import annotations

from selectolax.lexbor import LexborHTMLParser

from encyclicals_press.fetch import derive_slug
from encyclicals_press.parse import _extract_source_url, parse
from encyclicals_press.parse.heuristics import (
    classify_block,
    drop_table_of_contents,
    find_body_container,
    find_title_block,
    is_heading,
    is_salutation,
    looks_like_signature,
    node_to_markdown,
    parse_title_lines,
    split_body_and_footnotes,
)


def _p(html: str):
    return LexborHTMLParser(f"<html><body>{html}</body></html>").css_first("p")


def _ps(html: str):
    return LexborHTMLParser(f"<html><body>{html}</body></html>").css("p")


# ---- body container --------------------------------------------------------

ROMAN_CURIA_PAGE = """
<table><tr><td>nav</td></tr><tr><td><table><tr><td id="text">
  <p align="right">[<a href="https://x/doc_be.html">BE</a> -
     <a href="https://x/doc_en.html">EN</a>]</p>
  <div class="WordSection1"><p align="center">DICASTERY FOR THE DOCTRINE OF THE FAITH</p></div>
  <div class="WordSection1">
    <p align="center"><b><i><font size="5">U</font><font size="4">NA
      CARO</font></i></b></p>
    <p align="center"><b>In Praise of Monogamy</b></p>
    <p align="center"><b>Doctrinal <i>Note </i>on the Value<br>of Matrimony</b></p>
    <p><b>Index</b></p>
    <p><b><a href="#_Toc1">Presentation</a></b></p>
    <blockquote><p><a href="#_Toc2">Sub one</a><br><a href="#_Toc3">Sub two</a></p></blockquote>
    <p align="center"><a name="_Toc1"><b>Presentation</b></a></p>
    <p>Unnumbered front matter.</p>
    <p>1.        Body.<a name="_ftnref1" href="#_ftn1">[1]</a></p>
    <p>2. More body.<a name="_ftnref2" href="#_ftn2">[2]</a></p>
  </div>
  <p>Given in Rome, on 25 November 2025.</p>
  <div id="ftn1"><a name="_ftn1" href="#_ftnref1">[1]</a> Bare <i>first</i> note.
    <p><a name="_ftn2" href="#_ftnref2">[2]</a> Second note.</p></div>
</td></tr></table></td></tr></table>
"""


def test_body_container_falls_back_to_deepest_element_holding_the_text() -> None:
    tree = LexborHTMLParser(ROMAN_CURIA_PAGE)
    body = find_body_container(tree)
    assert body is not None
    assert body.attributes.get("id") == "text"


def test_title_block_is_the_centered_run_after_the_language_switcher() -> None:
    tree = LexborHTMLParser(ROMAN_CURIA_PAGE)
    block = find_title_block(tree, find_body_container(tree))
    texts = [node_to_markdown(p) for p in block]
    assert texts[0] == "DICASTERY FOR THE DOCTRINE OF THE FAITH"
    assert texts[1] == "***UNA CARO***"
    assert len(block) == 4  # stops before the uncentered "Index"


def test_title_block_run_stops_at_the_first_body_heading() -> None:
    html = (
        '<div><p align="center">IOANNES PAULUS PP. II</p>'
        '<p align="center"><b><i>UT UNUM SINT</i></b></p>'
        '<p align="center"><b>INTRODUCTION</b></p><p>1. Body.</p></div>'
    )
    tree = LexborHTMLParser(html)
    block = find_title_block(tree, tree.css_first("div"))
    assert len(block) == 2


def test_encyclical_rubric_beacon_is_case_sensitive() -> None:
    # A footnote citing "Encyclical letter Mirae caritatis" must not be
    # mistaken for the title block.
    html = (
        '<div class="vaticanrichtext"><p>MYSTERIUM FIDEI</p><p>1. Body.</p>'
        "<p>(4) Encyclical letter <i>Mirae caritatis</i></p></div>"
    )
    tree = LexborHTMLParser(html)
    block = find_title_block(tree, tree.css_first("div"))
    assert node_to_markdown(block[0]) == "MYSTERIUM FIDEI"


# ---- title lines -------------------------------------------------------------


def test_curial_title_block_yields_issuer_genre_and_subtitle_lines() -> None:
    out = parse_title_lines(
        [
            "DICASTERY FOR THE DOCTRINE OF THE FAITH",
            "UNA CARO",
            "In Praise of Monogamy",
            "Doctrinal Note on the Value of Matrimony as an Exclusive Union",
        ]
    )
    assert out.author == "Dicastery for the Doctrine of the Faith"
    assert out.author_rubric is None
    assert out.title == "Una Caro"
    assert out.document_type == "Doctrinal Note"
    assert out.subtitle == "In Praise of Monogamy\nOn the Value of Matrimony as an Exclusive Union"


def test_papal_title_block_gets_rubric_and_encyclical_default() -> None:
    out = parse_title_lines(["SPE SALVI", "BENEDICT XVI"])
    assert out.author_rubric == "Of His Holiness"
    assert out.document_type == "Encyclical Letter"


def test_genre_line_is_read_not_assumed() -> None:
    out = parse_title_lines(["ENCYCLICAL LETTER", "LUMEN FIDEI", "FRANCIS"])
    assert out.document_type == "Encyclical Letter"
    assert out.title == "Lumen Fidei"


# ---- table of contents -------------------------------------------------------


def test_link_toc_is_dropped_but_unnumbered_front_matter_is_kept() -> None:
    tree = LexborHTMLParser(ROMAN_CURIA_PAGE)
    body, _ = split_body_and_footnotes(tree, find_body_container(tree))
    kept = [node_to_markdown(p) for p in drop_table_of_contents(body)]
    assert "**Index**" not in kept
    assert "Sub one Sub two" not in kept
    assert kept[kept.index("**Presentation**") + 1] == "Unnumbered front matter."


def test_without_a_link_toc_unnumbered_opening_prose_is_kept() -> None:
    # Paul VI's pages open with a greeting and an unnumbered §1 before "2.";
    # none of it is a table of contents.
    ps = _ps(
        "<p><i>Venerable Brothers, Health and Apostolic Benediction.</i></p>"
        "<p>It is a solemn custom of the faithful.</p><p>2. Like Our predecessors.</p>"
    )
    assert drop_table_of_contents(ps) == ps


# ---- headings ----------------------------------------------------------------


def test_long_all_italic_paragraph_is_prose_not_a_heading() -> None:
    approval = "<p><i>" + "The Supreme Pontiff approved the present Note. " * 6 + "</i></p>"
    assert not is_heading(_p(approval))
    assert is_heading(_p("<p><i><b>Monogamy in the Second Chapter of Genesis</b></i></p>"))


def test_unemphasised_caps_label_is_a_heading() -> None:
    assert is_heading(_p('<p><a name="X"></a>WITHOUT BORDERS</p>'))
    assert not is_heading(_p("<p>AMEN.</p>"))
    assert not is_heading(_p("<p>A sentence in ordinary case.</p>"))


# ---- block forms -------------------------------------------------------------


def test_lone_asterisk_is_a_section_break() -> None:
    assert classify_block(_p('<p align="center">*</p>')) == "section-break"


def test_blockquote_with_line_breaks_is_verse_otherwise_quote() -> None:
    verse = _p("<blockquote><p><i>We have circled <br>till we have arrived</i>.</p></blockquote>")
    quote = _p("<blockquote><p>(<i>a</i>) Where a couple cannot have children.</p></blockquote>")
    assert classify_block(verse) == "verse"
    assert classify_block(quote) == "quote"


def test_right_aligned_name_over_office_is_a_signature() -> None:
    signoff = _p('<p align="right"><i>Víctor Manuel Card. Fernández<br>Prefect</i></p>')
    assert classify_block(signoff) == "signature"
    assert classify_block(_p("<p>Ordinary prose.</p>")) == "prose"


def test_multi_line_signatory_blocks_qualify_as_signatures() -> None:
    assert looks_like_signature("Msgr. Armando Matteo\n*Secretary\nfor the Doctrinal Section*")
    assert looks_like_signature("BENEDICTUS PP. XVI")
    assert not looks_like_signature("© Copyright - Libreria Editrice Vaticana")


# ---- inline markdown ---------------------------------------------------------


def test_keep_breaks_turns_br_into_newline_and_collapses_source_wraps() -> None:
    p = _p("<p><i>We have circled\n   and circled <br>\ntill we have arrived</i></p>")
    assert node_to_markdown(p) == "*We have circled and circled till we have arrived*"
    assert node_to_markdown(p, keep_breaks=True) == (
        "*We have circled and circled\ntill we have arrived*"
    )


def test_adjacent_emphasis_merge_never_eats_a_line_break() -> None:
    p = _p("<p><i>one</i><br><i>two</i></p>")
    assert node_to_markdown(p, keep_breaks=True) == "*one*\n*two*"


def test_bare_name_anchor_keeps_its_edge_whitespace() -> None:
    p = _p('<p>that <a name="_Hlk1">acknowledges the risks </a>of habitual</p>')
    assert node_to_markdown(p) == "that acknowledges the risks of habitual"


# ---- footnotes ---------------------------------------------------------------


def test_footnote_without_a_paragraph_is_recovered_in_order() -> None:
    tree = LexborHTMLParser(ROMAN_CURIA_PAGE)
    _, footnotes = split_body_and_footnotes(tree, find_body_container(tree))
    texts = [node_to_markdown(f) for f in footnotes]
    assert texts == ["[1] Bare *first* note.", "[2] Second note."]


# ---- provenance --------------------------------------------------------------


def test_roman_curia_filename_slug() -> None:
    url = "https://www.vatican.va/roman_curia/congregations/cfaith/documents/rc_ddf_doc_20251125_una-caro_en.html"
    assert derive_slug(url) == "una-caro"


def test_source_url_falls_back_to_english_language_link() -> None:
    assert _extract_source_url(ROMAN_CURIA_PAGE) == "https://x/doc_en.html"


# ---- encyclical title blocks without overrides ----------------------------------


def test_latin_pope_name_is_rendered_in_english() -> None:
    out = parse_title_lines(["IOANNES PAULUS PP. II", "DIVES IN MISERICORDIA"])
    assert out.author == "John Paul II"
    assert out.title == "Dives in Misericordia"


def test_paul_vi_genre_line_names_author_and_subject() -> None:
    out = parse_title_lines(
        [
            "CHRISTI MATRI",
            "ENCYCLICAL OF POPE PAUL VI ON PRAYERS",
            "FOR PEACE DURING OCTOBER",
            "SEPTEMBER 15, 1966",
        ]
    )
    assert out.title == "Christi Matri"
    assert out.author == "Paul VI"
    assert out.document_type == "Encyclical"
    assert out.subtitle == "On Prayers for Peace During October"


def test_subject_is_split_from_the_salutation_it_closes() -> None:
    out = parse_title_lines(
        [
            "IOANNES PAULUS PP. II",
            "EVANGELIUM VITAE",
            "To the Bishops",
            "Priests and Deacons",
            "Men and Women religious lay Faithful and all People of Good Will "
            "on the Value and Inviolability of Human Life",
        ]
    )
    assert out.subtitle == "On the Value and Inviolability of Human Life"
    assert out.salutation.endswith("All People of Good Will")


def test_salutation_without_explicit_subject_keeps_last_line_as_subtitle() -> None:
    out = parse_title_lines(
        ["ENCYCLICAL LETTER", "SPE SALVI", "BENEDICT XVI", "TO THE BISHOPS", "ON CHRISTIAN HOPE"]
    )
    assert out.subtitle == "On Christian Hope"
    assert out.salutation == "To the Bishops"


def test_latin_papal_name_alone_is_a_signature() -> None:
    assert looks_like_signature("Franciscus")
    assert not looks_like_signature("Venerable Brothers")


# ---- salutations set in the body -------------------------------------------

PAUL_VI_PAGE = """
<table><tr><td><table><tr><td id="text">
  <p align="center"><i><b>MENSE MAIO</b></i></p>
  <p align="center">ENCYCLICAL OF POPE PAUL VI ON PRAYERS DURING MAY</p>
  <p align="center">APRIL 29, 1965</p>
  <p><i>To His Venerable Brethren the Patriarchs, Primates, Archbishops, Bishops.</i></p>
  <p><i>Venerable Brethren, Health and Apostolic Benediction.</i></p>
  <p>The month of May is almost here.</p>
  <p>2. We are delighted.</p>
  <p align="center"><i>A Time For Special Prayers</i></p>
  <p>3. To the Bishops of the whole world We turn.</p>
  <p>Given in Rome, at St. Peter's, on April 29, 1965.</p>
  <p>PAULUS PP. VI</p>
</td></tr></table></td></tr></table>
"""


def test_body_addressee_and_greeting_form_the_salutation() -> None:
    out = parse(PAUL_VI_PAGE, "mense-maio", emit_warnings=False)
    assert out.salutation == (
        "To His Venerable Brethren the Patriarchs, Primates, Archbishops, Bishops.\n"
        "Venerable Brethren, Health and Apostolic Benediction."
    )
    # The greeting is not a heading, and the unnumbered opening prose — not
    # the addressee line — is §1.
    assert [(p.number, p.section) for p in out.paragraphs[:2]] == [(1, None), (2, None)]
    assert out.paragraphs[0].text == "The month of May is almost here."
    # Past the opening, an addressee-shaped sentence is ordinary prose.
    assert out.paragraphs[2].text.startswith("To the Bishops")


def test_greeting_joins_a_title_block_salutation_and_its_label_is_dropped() -> None:
    page = PAUL_VI_PAGE.replace(
        "<p><i>To His Venerable Brethren the Patriarchs, Primates, Archbishops, Bishops.</i></p>",
        "<p align='center'>TO THE BISHOPS, ON PEACE</p><p><b>Blessing</b></p>",
    )
    out = parse(page, "mense-maio", emit_warnings=False)
    assert out.salutation == "To the Bishops\nVenerable Brethren, Health and Apostolic Benediction."
    assert all(p.section is None for p in out.paragraphs[:2])


def test_salutation_lines_are_recognised_by_their_formulas() -> None:
    assert is_salutation("*Venerable Brothers, Health and the Apostolic Blessing!*")
    assert is_salutation("Venerable Brothers, Greetings and apostolic Blessing")
    assert is_salutation("*To the Bishops, Priests and Faithful of the Whole Catholic World.*")
    assert not is_salutation("To this end the Church has always taught.")
    assert not is_salutation("The Apostolic See has spoken.")
