"""Default heuristics for the parsing pipeline.

Every decision a parser has to make about vatican.va HTML — where the title
lives, what counts as a heading, how to recognise the closing dateline —
lives here as a named, single-responsibility function. A :class:`Strategy`
bundles a choice for each. Replace any field on the strategy to override
the corresponding heuristic for a specific document layout without
rewriting the whole parser.

The functions break into two layers:

* **Markup helpers** at the top: pure utilities that walk the HTML node
  tree and emit our internal Markdown dialect. These are not strategy
  fields — they are shared infrastructure.
* **Strategy heuristics** below: each maps to one field on
  :class:`Strategy`. Their docstrings document the contract.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from datetime import date

from selectolax.lexbor import LexborHTMLParser, LexborNode

from ..schema import ParagraphKind as BlockForm

# ---- regexes shared across heuristics ----------------------------------

# A numbered paragraph begins ``"N. Text..."`` — but vatican.va inconsistently
# drops the space between the period and the first word (Dilexit Nos has
# ``"131.Later"`` and ``"135.In"`` mid-document), and Paul VI's pages wrap
# the marker in ``<b>`` so the markdown form is ``"**2.** Text..."``. Allow
# an optional asterisk wrapper, then a digit, then a period (Redemptor
# Hominis has ``"10 . The human dimension"``, so allow one space before
# it); require the next non-marker character to look like the start of
# prose so plain numerics like ``"1.5 metres"`` don't accidentally match.
PARAGRAPH_NUMBER_RE = re.compile(r"^\s*\*{0,2}\s*(\d{1,4}) ?\.\*{0,2}\s*(?=[A-Za-z“”\"‘’'(\[*])")
# Humanae Vitae's §14 is ``1<b>4.</b>``: emphasis splitting the digits.
_SPLIT_NUMBER_RE = re.compile(r"^(\s*)(\d+)\*\*(\d+)\.\*\*")
# Body footnote refs and definition back-links can use either a bare
# fragment (``#_ftn1`` / ``#_ftnref1``) or an absolute URL whose fragment
# is the same (``/content/.../doc.html#_ftn1``). ``search`` rather than
# ``match`` so either form qualifies.
FOOTNOTE_BODY_HREF_RE = re.compile(r"#?_ftn(\d+)$")
FOOTNOTE_DEF_HREF_RE = re.compile(r"#?_ftnref(\d+)$")
ROMAN_RE = re.compile(r"^[IVXLCDM]+\.?$", re.IGNORECASE)

_MONTH_NAMES = (
    "January|February|March|April|May|June|July|August|September|October|November|December"
)

# Date-form variants seen across pontificates. Tried in order; the first
# regex to match wins. Patterns are anchored only where they need to be —
# Paul VI's datelines often omit "on" entirely ("Rome, April 29, 1965, in
# the second year of Our Pontificate") and JP2's commonly use the
# "Nth day of Month" form ("on the 25th day of July, ... 1968").
DATE_RE_DAY_MONTH = re.compile(
    rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:day\s+of\s+)?({_MONTH_NAMES})\b.*?(\d{{4}})",
    re.IGNORECASE,
)
DATE_RE_MONTH_DAY = re.compile(
    rf"\b({_MONTH_NAMES})\s+(\d{{1,2}})(?:st|nd|rd|th)?\b.*?(\d{{4}})",
    re.IGNORECASE,
)
DATE_RE_ORDINAL = re.compile(
    rf"\bthe\s+([a-z-]+?)(?:\s+day)?\s+of\s+({_MONTH_NAMES})\b.*?(\d{{4}})",
    re.IGNORECASE,
)

_MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11,
    "december": 12,
}  # fmt: skip

_ORDINAL_WORDS = {
    "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5,
    "sixth": 6, "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10,
    "eleventh": 11, "twelfth": 12, "thirteenth": 13, "fourteenth": 14,
    "fifteenth": 15, "sixteenth": 16, "seventeenth": 17, "eighteenth": 18,
    "nineteenth": 19, "twentieth": 20, "twenty-first": 21, "twenty-second": 22,
    "twenty-third": 23, "twenty-fourth": 24, "twenty-fifth": 25,
    "twenty-sixth": 26, "twenty-seventh": 27, "twenty-eighth": 28,
    "twenty-ninth": 29, "thirtieth": 30, "thirty-first": 31,
}  # fmt: skip

SIGNATURE_MAX_LEN = 60
SIGNATURE_MAX_LINES = 4
SIGNATURE_UPPERCASE_RATIO = 0.7
TITLE_BLOCK_MAX_LEN = 400
HEADING_MAX_LEN = 220
"""Longest heading seen across the tested corpus is ~185 characters (an
Evangelium Vitae scripture-quote heading). An all-italic paragraph longer
than this is emphasised prose — e.g. a curial document's approval note."""
BODY_CONTAINER_SHARE = 0.9
TITLE_RUN_SEARCH_DEPTH = 3


@dataclass
class TitleBlock:
    """The fields a title-block parser produces."""

    title: str
    subtitle: str | None
    author: str
    salutation: str
    author_rubric: str | None = None
    document_type: str | None = None


# ============================================================================
# Markup helpers — shared HTML-walking infrastructure
# ============================================================================


def is_empty(p: LexborNode) -> bool:
    """True for ``<p>`` elements with no rendered text (or just ``&nbsp;``)."""
    text = p.text(deep=True, strip=True)
    return text in ("", "\xa0")


def split_on_breaks(p: LexborNode) -> list[str]:
    """Return the text lines of a ``<p>`` split on its ``<br />`` elements."""
    lines: list[str] = []
    buf: list[str] = []

    def emit() -> None:
        if buf:
            lines.append("".join(buf))
            buf.clear()

    def walk(node: LexborNode) -> None:
        for child in node.iter(include_text=True):
            if child.tag == "br":
                emit()
            elif child.tag == "-text":
                buf.append(child.text() or "")
            else:
                walk(child)

    walk(p)
    emit()
    return lines


@dataclass(frozen=True)
class InlineRun:
    """A run of sibling inline nodes that the source never wrapped in a ``<p>``.

    Una Caro's first footnote is bare text inside ``<div id="ftn1">``; the
    following footnotes are proper ``<p>``s. An :class:`InlineRun` stands in
    for the missing paragraph and quacks like one for everything the parser
    asks of a paragraph: :meth:`iter`, :meth:`text` and tag-name :meth:`css`.
    """

    nodes: tuple[LexborNode, ...]

    def iter(self, include_text: bool = True):  # noqa: ARG002 — mirrors LexborNode
        return iter(self.nodes)

    def text(self, deep: bool = True, strip: bool = False) -> str:  # noqa: ARG002
        out = "".join(n.text(deep=True) or "" for n in self.nodes)
        return out.strip() if strip else out

    def css(self, tag: str) -> list[LexborNode]:
        found: list[LexborNode] = []
        for n in self.nodes:
            if n.tag == tag:
                found.append(n)
            if n.tag != "-text":
                found.extend(n.css(tag))
        return found


Paragraphish = LexborNode | InlineRun

LINE_BREAK = "\n"
"""What a ``<br>`` becomes when :func:`node_to_markdown` keeps line breaks.
Source newlines are layout noise and collapse to spaces, so a newline in
the output always means the source asked for a line break."""


def node_to_markdown(node: Paragraphish, *, keep_breaks: bool = False) -> str:
    """Convert a paragraph node's inline content to project-flavored Markdown.

    Footnote references collapse to ``[^N]``. Italic spans become ``*X*``,
    bold becomes ``**X**``. Anchors that aren't footnote references become
    Markdown links. ``<font>`` and similar presentational wrappers are
    transparently unwrapped.

    ``<br>`` becomes a space, or a newline when *keep_breaks* is set (verse,
    signature blocks — anything whose line structure is part of its meaning).
    """
    parts: list[str] = []
    _emit_inline(node, parts, LINE_BREAK if keep_breaks else " ")
    return _tidy("".join(parts))


def _emit_inline(node: Paragraphish, out: list[str], br: str = " ") -> None:  # noqa: PLR0912
    for child in node.iter(include_text=True):
        if child.tag == "-text":
            out.append(_SOURCE_NEWLINE_RE.sub(" ", child.text() or ""))
        elif child.tag == "br":
            out.append(br)
        elif child.tag in ("i", "em"):
            inner: list[str] = []
            _emit_inline(child, inner, br)
            _emit_wrapped(inner, "*", out)
        elif child.tag in ("b", "strong"):
            inner = []
            _emit_inline(child, inner, br)
            _emit_wrapped(inner, "**", out)
        elif child.tag == "a":
            href = child.attributes.get("href") or ""
            body_ref = FOOTNOTE_BODY_HREF_RE.search(href)
            # FOOTNOTE_BODY_HREF_RE matches both ``_ftn1`` and ``_ftnref1``
            # because both end in digits — distinguish by checking the
            # presence of ``ref`` in the matched substring.
            def_ref = FOOTNOTE_DEF_HREF_RE.search(href)
            if def_ref is not None:
                body_ref = None
            if body_ref is not None:
                out.append(f"[^{body_ref.group(1)}]")
                continue
            if def_ref is not None:
                inner = []
                _emit_inline(child, inner, br)
                out.append("".join(inner))
                continue
            inner = []
            _emit_inline(child, inner, br)
            raw = "".join(inner)
            href_attr = child.attributes.get("href") or ""
            if not href_attr:
                # A bare ``<a name>`` target (bookmark, TOC anchor) is
                # transparent: keep its text *and* its edge whitespace, or
                # ``<a name="x">the risks </a>of`` glues into ``risksof``.
                out.append(raw)
            elif raw.strip():
                lead = raw[: len(raw) - len(raw.lstrip())]
                trail = raw[len(raw.rstrip()) :]
                out.append(f"{lead}[{raw.strip()}]({href_attr}){trail}")
        elif child.tag in ("sup", "sub", "font", "u", "span"):
            _emit_inline(child, out, br)
        else:
            _emit_inline(child, out, br)


def _emit_wrapped(inner: list[str], marker: str, out: list[str]) -> None:
    """Wrap *inner* in *marker* while preserving outer whitespace.

    The vatican.va HTML frequently puts the trailing space *inside* the
    formatting tag (``<i>Corpus Inscriptionum Latinarum </i>VI``). Without
    this, the emitted Markdown would be ``*Corpus Inscriptionum Latinarum*VI``,
    gluing the words together.
    """
    raw = "".join(inner)
    if not raw.strip():
        return
    leading = raw[: len(raw) - len(raw.lstrip())]
    trailing = raw[len(raw.rstrip()) :]
    core = raw.strip()
    out.append(f"{leading}{marker}{core}{marker}{trailing}")


_SOURCE_NEWLINE_RE = re.compile(r"[\r\n]+")
_WHITESPACE_RE = re.compile(r"[ \t\xa0]+")
_SPACE_AROUND_BREAK_RE = re.compile(r" *\n *")
_HYPHEN_BREAK_RE = re.compile(r"(\w)-\s+(\w)")
_BRACKETED_FOOTNOTE_RE = re.compile(r"\[\s*\[\^(\d+)\]\s*\]")


def _tidy(text: str) -> str:
    text = html.unescape(text)
    text = text.replace("\xa0", " ")
    text = _WHITESPACE_RE.sub(" ", text)
    text = _HYPHEN_BREAK_RE.sub(r"\1\2", text)
    text = _BRACKETED_FOOTNOTE_RE.sub(r"[^\1]", text)
    # Merge adjacent emphasis runs (``*a* *b*`` → ``*a b*``) — but never
    # across a kept line break, which would erase it.
    text = re.sub(r"\*\*[ \t]+\*\*", " ", text)
    text = re.sub(r"\*[ \t]+\*", " ", text)
    text = _SPACE_AROUND_BREAK_RE.sub(LINE_BREAK, text)
    return text.strip()


def strip_inline_markup(s: str) -> str:
    """Remove asterisk markers so heading text can be inspected as plain text."""
    return re.sub(r"\*+", "", s).strip()


_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)\s]+\)")
_MD_FOOTNOTE_RE = re.compile(r"\[\^\d+\]")


def slugify(s: str) -> str:
    """Reduce ``s`` to a kebab-case slug: lowercase, alphanumerics joined by ``-``.

    Used to derive ``author_slug`` from a display pope name (``John Paul II`` →
    ``john-paul-ii``) and as a fallback for any other slug-like field.
    """
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def clean_heading_text(s: str) -> str:
    """Reduce a heading run to plain text.

    Section and chapter titles shouldn't carry footnote markers, scripture
    links, or emphasis — the renderer would otherwise have to strip them.
    Resolve once, at the parser boundary: drop ``[label](url)`` to ``label``,
    drop ``[^N]`` outright, drop ``**bold**`` / ``*italic*`` markers.
    """
    s = _MD_LINK_RE.sub(r"\1", s)
    s = _MD_FOOTNOTE_RE.sub("", s)
    s = re.sub(r"\*+", "", s)
    return s.strip()


def extract_paragraph_number(text: str) -> tuple[int | None, str]:
    """If *text* starts with ``"N. "``, return ``(N, rest)``; else ``(None, text)``."""
    text = _SPLIT_NUMBER_RE.sub(r"\1**\2\3.**", text)
    m = PARAGRAPH_NUMBER_RE.match(text)
    if m is None:
        return None, text
    return int(m.group(1)), text[m.end() :].strip()


def parse_dateline_date(text: str) -> date | None:
    """Pull the day/month/year out of a dateline.

    Handles several forms observed in the wild:

    * ``on 14 September ... 1981``         — Day-Month numeric (Benedict, Francis)
    * ``the 25th day of July ... 1968``    — ordinal-suffix numeric (Paul VI)
    * ``May 18 ... 1986`` / ``June 24, 1967`` — Month-Day numeric (JP2, Paul VI)
    * ``the fourteenth day of September ... 1981`` — word-form ordinal (JP2 early)
    * ``the sixth day of August ... 1964`` — word-form ordinal mid-dateline (Paul VI)
    """
    plain = strip_inline_markup(text)
    m = DATE_RE_ORDINAL.search(plain)
    if m is not None:
        day = _ORDINAL_WORDS.get(m.group(1).lower())
        if day is not None:
            return date(int(m.group(3)), _MONTHS[m.group(2).lower()], day)
    m = DATE_RE_DAY_MONTH.search(plain)
    if m is not None:
        return date(int(m.group(3)), _MONTHS[m.group(2).lower()], int(m.group(1)))
    m = DATE_RE_MONTH_DAY.search(plain)
    if m is not None:
        return date(int(m.group(3)), _MONTHS[m.group(1).lower()], int(m.group(2)))
    return None


# ---- title-casing utilities (used by parse_title_lines) ---------------

_SMALL_WORDS = {
    # English connectives and articles
    "and", "or", "of", "the", "to", "in", "for", "on", "a", "an",
    "at", "by", "as", "with", "from",
    # Latin connectives and prepositions that appear in encyclical titles
    # (Fides et Ratio, Ecclesia de Eucharistia, Dominum et Vivificantem)
    "et", "de", "ad", "ex", "per", "pro", "sub", "cum",
}  # fmt: skip


def title_case(text: str) -> str:
    """Title-case while preserving Roman numerals and small connecting words.

    The "capitalize" step finds the first alphabetic character in the word
    so that punctuation prefixes like an opening curly quote in
    ``"LAUDATO`` don't leave the actual ``l`` un-capitalized.
    """
    words = text.split()
    out: list[str] = []
    for i, word in enumerate(words):
        if _is_roman_numeral(word):
            out.append(word.upper())
            continue
        # Strip the alphabetic-only-comparison form to test small-words
        # membership.
        alpha = "".join(c for c in word if c.isalpha())
        lowered_alpha = alpha.lower()
        if 0 < i < len(words) - 1 and lowered_alpha in _SMALL_WORDS:
            out.append(word.lower())
            continue
        out.append(_capitalize_first_letter(word.lower()))
    return " ".join(out)


def _capitalize_first_letter(word: str) -> str:
    """Uppercase the first alphabetic character of *word*, leaving leading
    punctuation (``"laudato`` → ``"Laudato``) untouched.
    """
    for i, c in enumerate(word):
        if c.isalpha():
            return word[:i] + c.upper() + word[i + 1 :]
    return word


def _is_roman_numeral(word: str) -> bool:
    return bool(ROMAN_RE.match(word)) and word.upper() == word


_CHAPTER_WORDS = {
    "ONE": "I", "TWO": "II", "THREE": "III", "FOUR": "IV", "FIVE": "V",
    "SIX": "VI", "SEVEN": "VII", "EIGHT": "VIII", "NINE": "IX", "TEN": "X",
}  # fmt: skip


# ============================================================================
# Strategy heuristics — each maps to one Strategy field
# ============================================================================


def alignment(p: LexborNode) -> str | None:
    """The paragraph's horizontal alignment (``"center"``, ``"right"``, …) as
    the source declares it — either the legacy ``align`` attribute or an
    inline ``text-align`` style. ``None`` when undeclared."""
    attrs = p.attributes
    align = (attrs.get("align") or "").strip().lower()
    if align:
        return align
    m = _TEXT_ALIGN_RE.search(attrs.get("style") or "")
    return m.group(1).lower() if m else None


_TEXT_ALIGN_RE = re.compile(r"text-align\s*:\s*([a-z]+)", re.IGNORECASE)
_BLOCK_TAGS = frozenset(
    {"p", "div", "blockquote", "table", "hr", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6"}
)


def _has_ancestor(node: LexborNode, tag: str, stop: LexborNode | None = None) -> bool:
    parent = node.parent
    while parent is not None and parent != stop:
        if parent.tag == tag:
            return True
        parent = parent.parent
    return False


def _depth(node: LexborNode) -> int:
    depth = 0
    parent = node.parent
    while parent is not None:
        depth += 1
        parent = parent.parent
    return depth


def find_body_container(tree: LexborHTMLParser) -> LexborNode | None:
    """**Strategy.find_body** — the element holding the document's prose.

    Modern vatican.va pages wrap the text in ``div.vaticanrichtext`` —
    possibly several (abstract summary, empty container); the real body is
    whichever has the most ``<p>``s.

    Older templates (the ``roman_curia`` pages) have no such class: the text
    sits in a layout ``<td>``, split across Word-export ``div.WordSection1``s
    with the closing and footnotes trailing after them. There, take the
    deepest element that still holds nearly all of the page's paragraphs.
    """
    candidates = tree.css("div.vaticanrichtext")
    if candidates:
        return max(candidates, key=lambda node: len(node.css("p")))
    total = len(tree.css("p"))
    if total == 0:
        return None
    holders = [
        node
        for node in tree.css("td, div, body")
        if len(node.css("p")) >= BODY_CONTAINER_SHARE * total
    ]
    return max(holders, key=_depth, default=None)


def _is_navigation(p: LexborNode) -> bool:
    """A paragraph whose every word is a link — a language switcher or a
    table-of-contents line. Not part of the document's own text."""
    anchors = [a for a in p.css("a") if a.attributes.get("href")]
    if not anchors:
        return False
    linked = sum(len(a.text(deep=True, strip=True)) for a in anchors)
    unlinked = re.sub(r"[\s\[\]\-–|·]", "", p.text(deep=True))
    return len(unlinked) <= linked and _text_outside_links(p) == ""


def _text_outside_links(node: LexborNode) -> str:
    out: list[str] = []
    for child in node.iter(include_text=True):
        if child.tag == "-text":
            out.append(child.text() or "")
        elif child.tag == "a" and child.attributes.get("href"):
            continue
        else:
            out.append(_text_outside_links(child))
    return re.sub(r"[\s\[\]\-–|·\xa0]", "", "".join(out))


# Labels that open the body proper. ``BLESSING`` heads the papal greeting
# that follows John Paul II's title blocks.
_BODY_OPENERS = frozenset(
    {"INTRODUCTION", "PRESENTATION", "PREFACE", "INDEX", "CONTENTS", "BLESSING"}
)


def _opens_body(text: str) -> bool:
    """True for the first heading of the body proper — the point where a run
    of centered title-block paragraphs must stop."""
    plain = strip_inline_markup(text).strip().rstrip(".:").upper()
    return (
        plain in _BODY_OPENERS
        or chapter_preamble_numeral(plain) is not None
        or re.match(r"^[IVXLCDM]+\.\s", plain) is not None
    )


def find_title_block(tree: LexborHTMLParser, body: LexborNode) -> list[LexborNode]:
    """**Strategy.find_title** — the paragraph(s) forming the title block.

    In order of preference:

    1. The paragraph carrying the ``ENCYCLICAL LETTER`` rubric. It appears
       on every modern encyclical's title page, whether the block lives in
       the body container (Spe Salvi) or in a separate
       ``div.vaticanrichtext.abstract`` (Magnifica Humanitas). The match is
       case-sensitive: the rubric is always set in capitals, while
       citations ("Encyclical letter *Mirae caritatis*") are not.
    2. The first paragraph of a ``div.vaticanrichtext.abstract`` — the
       template's own title-block container (Redemptoris Mater).
    3. A run of consecutive centered paragraphs at the top of the body —
       curial documents spread issuer, title, subtitle and genre over
       several paragraphs (Una Caro). Leading navigation (the language
       switcher) is skipped; the run stops at the body's first heading.
    4. The first non-empty paragraph in the body.
    """
    for candidate in tree.css("div.vaticanrichtext p"):
        plain = candidate.text(deep=True, strip=True)
        if "ENCYCLICAL LETTER" in plain and len(plain) < TITLE_BLOCK_MAX_LEN:
            return [candidate]

    abstract = [p for p in tree.css("div.vaticanrichtext.abstract p") if not is_empty(p)]
    if abstract:
        return abstract[:1]

    content = [p for p in body.css("p") if not is_empty(p) and not _is_navigation(p)]
    start = next(
        (i for i, p in enumerate(content[:TITLE_RUN_SEARCH_DEPTH]) if alignment(p) == "center"),
        None,
    )
    if start is not None:
        run: list[LexborNode] = []
        for p in content[start:]:
            if alignment(p) != "center" or _opens_body(node_to_markdown(p)):
                break
            run.append(p)
        if len(run) > 1:
            return run
    return content[:1]


# Matches a pope name ending in a Roman numeral. Allows:
#   - one or two given-name tokens ("JOHN PAUL II", "BENEDICT XVI", "LEO XIV")
#   - an optional Latin "PP." papal abbreviation ("IOANNES PAULUS PP. II")
_POPE_ROMAN_RE = re.compile(r"^[A-Z][A-Za-z'’]*(?:\s+[A-Z][A-Za-z'’]*)?\s+(?:PP\.\s+)?[IVXLCDM]+$")

# The Latin regnal names vatican.va prints on John Paul II's title pages
# (``IOANNES PAULUS PP. II``), rendered in English like every other pope.
_LATIN_POPE_NAMES = {
    "IOANNES PAULUS": "John Paul",
    "IOANNES": "John",
    "PAULUS": "Paul",
    "BENEDICTUS": "Benedict",
    "FRANCISCUS": "Francis",
    "PIUS": "Pius",
    "LEO": "Leo",
}

_TITLE_GUILLEMET_RE = re.compile(r"^[«‹]\s*(.+?)\s*[»›]$")

# Curial bodies that issue documents in their own name.
_ISSUER_RE = re.compile(
    r"^(?:DICASTERY|CONGREGATION|PONTIFICAL\s+(?:COUNCIL|COMMISSION|ACADEMY)"
    r"|SECRETARIAT|INTERNATIONAL\s+THEOLOGICAL\s+COMMISSION)\b",
    re.IGNORECASE,
)

# A title-block line naming the document's genre, optionally followed by its
# author (Paul VI: "ENCYCLICAL OF POPE PAUL VI ON THE CHURCH") and/or its
# subject ("Doctrinal Note on the Value of Matrimony…"). Longest names first.
_DOCUMENT_TYPE_RE = re.compile(
    r"^(?P<genre>ENCYCLICAL\s+LETTER|POST-SYNODAL\s+APOSTOLIC\s+EXHORTATION"
    r"|APOSTOLIC\s+EXHORTATION|APOSTOLIC\s+LETTER|APOSTOLIC\s+CONSTITUTION"
    r"|DOCTRINAL\s+NOTE|DECLARATION|INSTRUCTION|ENCYCLICAL(?=\s+OF\s+POPE\b))"
    r"(?:\s+OF\s+POPE\s+(?P<pope>[A-Z][A-Za-z]*(?:\s+[A-Z][A-Za-z]*)?\s+[IVXLCDM]+))?"
    r"(?:\s+(?P<subject>(?:on|concerning|regarding)\s+.+))?$",
    re.IGNORECASE,
)

# Where the subject of an encyclical starts inside its salutation run:
# "…and to all People of Good Will | on the Value and Inviolability…".
_SUBJECT_START_RE = re.compile(r"(?:^|\s)((?:on|for)\s+\S.*)$", re.IGNORECASE)

PAPAL_AUTHOR_RUBRIC = "Of His Holiness"
DEFAULT_PAPAL_DOCUMENT_TYPE = "Encyclical Letter"
TITLE_BLOCK_DATE_MAX_LEN = 40


def _english_pope_name(name: str) -> str:
    """``IOANNES PAULUS PP. II`` → ``John Paul II``; English names pass through."""
    m = re.match(r"^(.+?)\s+(?:PP\.\s+)?([IVXLCDM]+)$", name.strip(), re.IGNORECASE)
    if m is None:
        return title_case(name)
    given = _LATIN_POPE_NAMES.get(m.group(1).upper(), m.group(1))
    return f"{title_case(given)} {m.group(2).upper()}"


def _is_rubric_label(upper: str) -> bool:
    return (
        upper.startswith("OF THE SUPREME PONTIFF")
        or upper.startswith("OF HIS HOLINESS")
        or upper.startswith("OF THE HOLY FATHER")
        or upper in {"HOLY FATHER", "SUPREME PONTIFF"}
    )


def _split_salutation(lines: list[str]) -> tuple[list[str], list[str]]:
    """Split a ``TO …`` salutation run from the subject that closes it.

    The subject starts at the first ``on …`` / ``for …`` (Evangelium Vitae:
    "…all People of Good Will on the Value and Inviolability of Human Life").
    Returns ``(salutation_lines, subject_lines)``.
    """
    for i, line in enumerate(lines):
        # Skip the run's own leading "TO " so it can't read as a subject.
        offset = len("TO ") if i == 0 else 0
        m = _SUBJECT_START_RE.search(line, offset)
        if m is not None:
            head = line[: m.start(1)].strip()
            return [*lines[:i], *([head] if head else [])], [line[m.start(1) :], *lines[i + 1 :]]
    # No explicit subject: the last line is it (the original heuristic).
    return lines[:-1], lines[-1:]


def parse_title_lines(lines: list[str]) -> TitleBlock:  # noqa: PLR0912, PLR0915
    """**Strategy.parse_title_lines** — extract title/subtitle/author/salutation,
    plus the document's genre and the rubric introducing its author.

    * Rubric labels (``OF HIS HOLINESS``, ``HOLY FATHER``…) and bare dates
      (``SEPTEMBER 15, 1966``) are skipped.
    * A genre line (``ENCYCLICAL LETTER``, ``Doctrinal Note on …``,
      ``ENCYCLICAL OF POPE PAUL VI ON …``) becomes
      :attr:`TitleBlock.document_type`; any author it names is the author,
      and any subject it carries (with its all-caps continuation lines)
      joins the subtitle on a line of its own.
    * A Roman-numeral-suffix line (``JOHN PAUL II``, ``IOANNES PAULUS PP.
      II``) is the pope wherever it appears, rendered in English; a curial
      issuer line (``DICASTERY FOR …``) is the author of a non-papal
      document. Guillemet-wrapped titles ``«…»`` are unwrapped.
    * After the title, a ``TO …`` run is the salutation; the subject that
      closes it (``on …`` / ``for …``) is the subtitle. Without a
      salutation, the remaining lines are the subtitle.
    * When no author line is recognised, fall back to the original order:
      first remaining line is the title, second the pope (catches mononymic
      popes like ``FRANCIS``).

    Papal documents get the ``Of His Holiness`` author rubric and, absent a
    genre line, are assumed to be encyclical letters — this project's home
    genre. Curial documents get neither: their genre must come from the
    source.
    """
    author = ""
    author_found = False
    is_papal = True
    document_type: str | None = None
    subjects: list[str] = []
    continuing_caps_subject = False
    other: list[str] = []

    for line in lines:
        text = strip_inline_markup(line)
        upper = text.upper()
        if continuing_caps_subject and text == upper and not parse_dateline_date(text):
            subjects[-1] = f"{subjects[-1]} {text}"
            continue
        continuing_caps_subject = False
        genre = _DOCUMENT_TYPE_RE.match(text)
        if genre is not None:
            document_type = document_type or title_case(genre.group("genre"))
            if genre.group("pope") and not author_found:
                author, author_found = _english_pope_name(genre.group("pope")), True
            if genre.group("subject"):
                subjects.append(genre.group("subject"))
                continuing_caps_subject = text == upper
            continue
        if _is_rubric_label(upper):
            continue
        if len(text) <= TITLE_BLOCK_DATE_MAX_LEN and parse_dateline_date(text):
            continue
        # Unwrap a guillemet-wrapped title here so downstream slot-assignment
        # sees the bare title text.
        m = _TITLE_GUILLEMET_RE.match(text)
        if m is not None:
            text = m.group(1)
        cleaned = re.sub(r"(?i)^pope\s+", "", text)
        if not author_found and _POPE_ROMAN_RE.match(cleaned):
            author, author_found = _english_pope_name(cleaned), True
            continue
        if not author_found and _ISSUER_RE.match(cleaned):
            author, author_found, is_papal = title_case(cleaned), True, False
            continue
        other.append(text)

    title = title_case(other.pop(0)) if other else ""
    if not author_found and other:
        # No author line detected — the line after the title is the pope.
        author = title_case(re.sub(r"(?i)^pope\s+", "", other.pop(0)))

    salutation = ""
    subtitle_lines: list[str] = []
    if any(line.upper().startswith("TO ") for line in other):
        to_at = next(i for i, line in enumerate(other) if line.upper().startswith("TO "))
        salutation_lines, subject_lines = _split_salutation(other[to_at:])
        salutation = ", ".join(title_case(s).rstrip(" ,;") for s in salutation_lines)
        subtitle_lines = [" ".join([*other[:to_at], *subject_lines])]
    elif other:
        subtitle_lines = [" ".join(other)]
    subtitle_lines += subjects
    subtitle = "\n".join(
        _capitalize_first_letter(title_case(s)) for s in subtitle_lines if s.strip()
    )

    if is_papal and document_type is None:
        document_type = DEFAULT_PAPAL_DOCUMENT_TYPE
    return TitleBlock(
        title=title,
        subtitle=subtitle or None,
        author=author,
        salutation=salutation,
        author_rubric=PAPAL_AUTHOR_RUBRIC if is_papal else None,
        document_type=document_type,
    )


_FOOTNOTE_DEF_ANCHOR_NAME_RE = re.compile(r"^_ftn\d+$")


def _is_footnote_def_paragraph(p: Paragraphish) -> bool:
    """A paragraph is a footnote definition if it contains an anchor with
    ``name="_ftn{N}"`` (the back-link target) — the marker that uniquely
    identifies definitions across every vatican.va layout we've seen.

    Body paragraphs cite footnotes via ``name="_ftnref{N}"`` (note the
    ``ref``), so that pattern does not match here.
    """
    for anchor in p.css("a"):
        name = anchor.attributes.get("name") or ""
        if _FOOTNOTE_DEF_ANCHOR_NAME_RE.match(name):
            return True
    return False


def _orphan_footnote_runs(container: LexborNode) -> list[InlineRun]:
    """Footnote definitions the source left outside any ``<p>``.

    Each starts at its ``<a name="_ftnN">`` anchor and runs over the
    following inline siblings up to the next block element.
    """
    runs: list[InlineRun] = []
    for anchor in container.css("a"):
        if not _FOOTNOTE_DEF_ANCHOR_NAME_RE.match(anchor.attributes.get("name") or ""):
            continue
        if _has_ancestor(anchor, "p", stop=container):
            continue
        nodes = [anchor]
        sibling = anchor.next
        while sibling is not None and sibling.tag not in _BLOCK_TAGS:
            nodes.append(sibling)
            sibling = sibling.next
        runs.append(InlineRun(tuple(nodes)))
    return runs


def split_body_and_footnotes(
    tree: LexborHTMLParser, container: LexborNode
) -> tuple[list[LexborNode], list[Paragraphish]]:
    """**Strategy.split_body_and_footnotes** — separate the encyclical body
    from its footnote definitions.

    Identifies footnote definitions by the ``<a name="_ftnN">`` back-link
    anchor each one carries. This works regardless of how the page wraps
    them: as direct children of the body container with an ``<hr/>``
    above (Spe Salvi), nested in ``<div id="ftnN">`` siblings (Laudato
    Si'), sitting in a ``p.MsoFootnoteText`` after an ``<hr/>`` buried
    inside a ``<font>`` (Magnifica Humanitas, Lumen Fidei), or as bare text
    in a ``<div>`` with no ``<p>`` at all (Una Caro's first footnote — see
    :class:`InlineRun`).

    Walks every ``<p>`` descendant of the container in document order.
    The first paragraph that matches the def signature ends the body
    section and starts the footnote section.
    """
    body: list[LexborNode] = []
    footnotes: list[Paragraphish] = []
    for p in container.css("p"):
        if _is_footnote_def_paragraph(p):
            footnotes.append(p)
        elif not footnotes:
            body.append(p)
        # If we've already entered the footnote section but encounter a
        # non-def paragraph (e.g. a blank separator), skip it.
    # If the container didn't carry the footnotes at all, fall back to the
    # whole document — some pages park them in a sibling div with the
    # class ``MsoFootnoteText``.
    if not footnotes:
        footnotes = [p for p in tree.css("p.MsoFootnoteText") if _is_footnote_def_paragraph(p)]
    orphans = _orphan_footnote_runs(container)
    if orphans:
        footnotes = sorted([*orphans, *footnotes], key=_first_def_number)
    return body, footnotes


def _first_def_number(p: Paragraphish) -> int:
    for anchor in p.css("a"):
        name = anchor.attributes.get("name") or ""
        if _FOOTNOTE_DEF_ANCHOR_NAME_RE.match(name):
            return int(name.removeprefix("_ftn"))
    return 0


def _is_toc_entry(p: LexborNode) -> bool:
    """A table-of-contents line: nothing but links to anchors on this page
    (``#_Toc…``, ``#CHAPTER_ONE``), footnote references aside."""
    if is_empty(p):
        return False
    internal = [
        a
        for a in p.css("a")
        if (a.attributes.get("href") or "").startswith("#")
        and not FOOTNOTE_BODY_HREF_RE.search(a.attributes.get("href") or "")
    ]
    return bool(internal) and _text_outside_links(p) == ""


def drop_table_of_contents(body_ps: list[LexborNode]) -> list[LexborNode]:
    """**Strategy.drop_preamble** — trim a leading table of contents.

    Recent documents prepend a table of contents whose entries are in-page
    links (Una Caro's ``#_Toc…`` index, Magnifica Humanitas's chapter
    links). Drop everything up to the last such entry before the first
    numbered paragraph. Unnumbered front matter after the TOC — Una
    Caro's *Presentation*, a papal greeting, Paul VI's unnumbered opening
    paragraph — is the document's own text and stays.
    """
    first_numbered = next(
        (
            i
            for i, p in enumerate(body_ps)
            if not is_empty(p) and PARAGRAPH_NUMBER_RE.match(p.text(deep=True, strip=True))
        ),
        len(body_ps),
    )
    last_toc = max(
        (i for i, p in enumerate(body_ps[:first_numbered]) if _is_toc_entry(p)),
        default=None,
    )
    return body_ps if last_toc is None else body_ps[last_toc + 1 :]


def keep_all(body_ps: list[LexborNode]) -> list[LexborNode]:
    """**Strategy.drop_preamble** alternative — keep every paragraph.

    Useful as a fallback when the default TOC heuristic would discard too
    much (e.g. an encyclical without numbered paragraphs).
    """
    return body_ps


def is_heading(p: LexborNode) -> bool:
    """**Strategy.is_heading** — True for a heading paragraph. Either:

    * it carries no top-level text node of its own (all text is inside
      ``<b>``/``<i>``/``<font>``/``<em>``/``<strong>`` wrappers) and is short
      enough to be a heading (:data:`HEADING_MAX_LEN`) rather than
      emphasised prose; or
    * it is a short label set in capitals with no closing punctuation —
      Fratelli Tutti's ``WITHOUT BORDERS`` / ``CHAPTER ONE``, which carry
      no emphasis markup at all.
    """
    text = p.text(deep=True, strip=True)
    if _is_caps_label(text):
        return True
    for child in p.iter(include_text=True):
        if child.tag == "-text" and (child.text() or "").strip(" \xa0\n\t"):
            return False
    return len(text) <= HEADING_MAX_LEN


CAPS_LABEL_MAX_LEN = 120


def is_caps_label(text: str) -> bool:
    """A short label set entirely in capitals with no closing punctuation —
    a heading even when it carries a number (Sacerdotalis Caelibatus's
    ``1. REASONS FOR PRIESTLY CELIBACY`` is a section, not paragraph 1)."""
    return _is_caps_label(strip_inline_markup(text))


def _is_caps_label(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    if len(letters) < 2 or len(text) > CAPS_LABEL_MAX_LEN:  # noqa: PLR2004
        return False
    if text.rstrip()[-1:] in ".,;:!?":
        return False
    return all(c.isupper() for c in letters)


def chapter_preamble_numeral(text: str) -> str | None:
    """**Strategy.chapter_preamble_numeral** — return the Roman-numeral form
    if *text* is a chapter preamble like ``CHAPTER ONE`` / ``CHAPTER 1`` /
    ``CHAPTER I`` / ``PART ONE``.
    """
    stripped = text.strip().rstrip(".:")
    upper = stripped.upper()
    for prefix in ("CHAPTER ", "PART "):
        if upper.startswith(prefix):
            rest = upper[len(prefix) :].strip()
            if rest in _CHAPTER_WORDS:
                return _CHAPTER_WORDS[rest]
            if ROMAN_RE.match(rest):
                return rest.rstrip(".")
            if rest.isdigit():
                return rest
    return None


def find_dateline_index(body_ps: list[LexborNode]) -> int | None:
    """**Strategy.find_dateline_index** — locate the closing italic dateline.

    Search from the end of the body backwards: the dateline is the last
    paragraph that begins ``Given in`` or ``Given at`` (the conventional
    Roman dating formula).
    """
    for i in range(len(body_ps) - 1, -1, -1):
        p = body_ps[i]
        if is_empty(p):
            continue
        text = p.text(deep=True, strip=True)
        if text.startswith("Given in") or text.startswith("Given at"):
            return i
    return None


def looks_like_signature(text: str) -> bool:
    """**Strategy.looks_like_signature** — True for a signatory block.

    Either a single short line that is predominantly uppercase
    (``BENEDICTUS PP. XVI``) or a Latin papal name (``Franciscus``), or two
    to :data:`SIGNATURE_MAX_LINES` short lines — a name over its office
    (``Víctor Manuel Card. Fernández`` / ``Prefect``). *text* is
    line-preserving Markdown (see ``node_to_markdown(keep_breaks=True)``).
    """
    lines = [strip_inline_markup(line).strip() for line in text.split(LINE_BREAK)]
    lines = [line for line in lines if line]
    if not lines or len(lines) > SIGNATURE_MAX_LINES:
        return False
    if any(len(line) > SIGNATURE_MAX_LEN for line in lines):
        return False
    if len(lines) > 1:
        return True
    if lines[0].split()[0].upper() in _LATIN_POPE_NAMES:
        return True
    letters = [c for c in lines[0] if c.isalpha()]
    if not letters:
        return False
    upper_ratio = sum(1 for c in letters if c.isupper()) / len(letters)
    return upper_ratio > SIGNATURE_UPPERCASE_RATIO


# The two lines of a papal salutation that vatican.va sets as body
# paragraphs: the addressees ("To His Venerable Brethren the Patriarchs…")
# and the greeting ("Venerable Brothers, Health and Apostolic Benediction").
_ADDRESSEE_RE = re.compile(
    r"^To\s.*\b(?:Bishops|Brethren|Brothers|Ordinaries|Clergy|Faithful|Priests)\b",
    re.IGNORECASE,
)
_GREETING_RE = re.compile(
    r"\b(?:Health|Greetings?)\b.*\bApostolic\s+(?:Blessing|Benediction)\b",
    re.IGNORECASE,
)
SALUTATION_MAX_LEN = 400
# The label JP2's pages set above the greeting; the salutation block itself
# says as much.
_SALUTATION_LABELS = frozenset({"BLESSING"})


def is_salutation(text: str) -> bool:
    """**Strategy.is_salutation** — True for a salutation line the source set
    in the body: an addressee line or the apostolic greeting. Only consulted
    before the body's first paragraph, where such lines open a letter."""
    plain = strip_inline_markup(text).strip()
    if len(plain) > SALUTATION_MAX_LEN:
        return False
    return _ADDRESSEE_RE.match(plain) is not None or _GREETING_RE.search(plain) is not None


def is_salutation_label(text: str) -> bool:
    """True for a label heading a salutation (JP2's ``Blessing``)."""
    return strip_inline_markup(text).strip().rstrip(".:").upper() in _SALUTATION_LABELS


_SECTION_BREAK_RE = re.compile(r"^(?:\*\s*){1,3}$|^⁂$")


def classify_block(p: LexborNode) -> BlockForm:
    """**Strategy.classify_block** — the typographic form of a body paragraph,
    decided before any heading or numbering logic looks at it.

    * ``section-break`` — a lone ``*`` / ``* * *`` / ``⁂`` separator.
    * ``verse`` — a paragraph inside a ``<blockquote>`` whose line breaks
      carry meaning (poetry, a prayer set line by line).
    * ``quote`` — any other paragraph inside a ``<blockquote>``.
    * ``signature`` — a short, right-aligned, multi-line block: a sign-off
      such as a prefect's name over his office closing a preface.
    * ``prose`` — everything else.
    """
    text = p.text(deep=True, strip=True)
    if _SECTION_BREAK_RE.match(text):
        return "section-break"
    if _has_ancestor(p, "blockquote"):
        lines = [line for line in split_on_breaks(p) if line.strip(" \xa0\n\t")]
        return "verse" if len(lines) > 1 else "quote"
    if alignment(p) == "right":
        md = node_to_markdown(p, keep_breaks=True)
        if LINE_BREAK in md and looks_like_signature(md):
            return "signature"
    return "prose"
