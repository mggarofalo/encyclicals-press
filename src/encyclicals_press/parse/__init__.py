"""HTML → :class:`Encyclical` parser with pluggable strategies.

The vatican.va HTML is loose and varies across pontificates: no semantic
headings, no reliable CSS classes, title block in unpredictable places,
footnote definitions sometimes in nested ``<div>``s. Rather than write
per-document parsers, we factor every decision a parser has to make into
a :class:`Strategy` field and try strategies in sequence until validation
passes — the **self-healing** layer.

Public entry points
-------------------

* :func:`parse` — read HTML, run the strategy chain, apply per-document
  overrides, validate, return the resulting :class:`Encyclical`.
* :class:`Strategy` (re-exported) — the bundle of replaceable heuristics.
* :data:`DEFAULT_STRATEGY`, :data:`PERMISSIVE_STRATEGY`,
  :data:`DEFAULT_CHAIN` — the named strategies that ship by default.
* :class:`ParseWarning` — what validation reports.
* :class:`ParseWarningCategory` — the Python warning category used to
  surface non-fatal issues. Filter with :mod:`warnings` as usual.

Extending
---------

To customize behavior for a particular document layout::

    from encyclicals_press.parse import DEFAULT_STRATEGY, register
    my_strategy = DEFAULT_STRATEGY.replace(
        name="my-doc",
        drop_preamble=my_custom_toc_skipper,
    )
    register(my_strategy)

Then reference it from ``URL_MAP``::

    URL_MAP["my-doc"] = DocConfig(url="...", strategy="my-doc")

To patch a specific field without writing a custom strategy, use
``DocConfig.overrides``::

    URL_MAP["weird-doc"] = DocConfig(
        url="...",
        overrides={"author": "Leo XIV", "incipit": "Magnifica humanitas"},
    )
"""

from __future__ import annotations

import re as _re
import warnings as _warnings
from collections.abc import Iterable
from dataclasses import dataclass

from selectolax.lexbor import LexborHTMLParser, LexborNode

from .._overrides import config_for
from ..schema import Encyclical, Footnote, Paragraph
from .heuristics import (
    LINE_BREAK,
    clean_heading_text,
    extract_paragraph_number,
    is_caps_label,
    is_empty,
    is_salutation_label,
    node_to_markdown,
    parse_dateline_date,
    slugify,
    split_on_breaks,
    title_case,
)
from .strategies import (
    DEFAULT_CHAIN,
    DEFAULT_STRATEGY,
    PERMISSIVE_STRATEGY,
    Strategy,
    register,
)
from .strategies import (
    get as get_strategy,
)
from .validate import ParseWarning, has_errors, validate

__all__ = [
    "DEFAULT_CHAIN",
    "DEFAULT_STRATEGY",
    "PERMISSIVE_STRATEGY",
    "ParseAttempt",
    "ParseWarning",
    "ParseWarningCategory",
    "Strategy",
    "get_strategy",
    "parse",
    "register",
]


class ParseWarningCategory(UserWarning):
    """:func:`warnings.warn` category used to surface non-fatal parse issues."""


@dataclass
class ParseAttempt:
    """Result of a single strategy attempt."""

    strategy_name: str
    encyclical: Encyclical | None
    warnings: list[ParseWarning]


# ============================================================================
# Public API
# ============================================================================


def parse(
    html_source: str,
    slug: str,
    source_url: str | None = None,
    *,
    strategy: Strategy | None = None,
    strategies: Iterable[Strategy] | None = None,
    emit_warnings: bool = True,
) -> Encyclical:
    """Parse *html_source* into an :class:`Encyclical`.

    Strategy resolution order:

    1. *strategy* argument — explicit override; the chain becomes that one
       strategy.
    2. *strategies* argument — explicit chain to walk.
    3. ``DocConfig.strategy`` named in the URL_MAP — single strategy.
    4. :data:`DEFAULT_CHAIN`.

    Each strategy in the resolved chain is executed in turn. The first
    attempt whose validation finds no errors is returned. If every
    strategy fails validation, the last attempt is returned anyway (the
    user can still inspect the partial result and the warnings).

    Per-document field overrides from ``DocConfig.overrides`` are applied
    *after* strategy execution but *before* warnings are emitted, so an
    override can suppress a warning by patching the offending field.

    :param emit_warnings: if True (default), warnings are sent through
        :func:`warnings.warn` with category :class:`ParseWarningCategory`.
        Set False to retrieve them programmatically — they are still
        attached to the returned encyclical via the surrounding context
        if needed; see :func:`parse_with_attempts` for that.
    """
    attempts = parse_with_attempts(
        html_source, slug, source_url, strategy=strategy, strategies=strategies
    )
    winning = _pick_attempt(attempts)
    if winning.encyclical is None:
        # Every strategy threw before producing a partial result.
        raise RuntimeError(
            f"all strategies failed for {slug!r}: "
            + "; ".join(f"{a.strategy_name}: {a.warnings[0].message}" for a in attempts)
        )
    encyclical = _apply_overrides(winning.encyclical, slug)
    if emit_warnings:
        for w in winning.warnings:
            _warnings.warn(str(w), ParseWarningCategory, stacklevel=2)
    return encyclical


def parse_with_attempts(
    html_source: str,
    slug: str,
    source_url: str | None = None,
    *,
    strategy: Strategy | None = None,
    strategies: Iterable[Strategy] | None = None,
) -> list[ParseAttempt]:
    """Run the strategy chain and return every attempt, in order.

    Useful for debugging, tests, and tooling that wants to inspect *why*
    the parser ended up with a particular result. The first attempt
    without validation errors is the one :func:`parse` would have
    returned.
    """
    chain = _resolve_chain(slug, strategy, strategies)
    out: list[ParseAttempt] = []
    for strat in chain:
        attempt = _try(html_source, slug, source_url, strat)
        out.append(attempt)
        if attempt.encyclical is not None and not has_errors(attempt.warnings):
            break
    return out


# ============================================================================
# Internals
# ============================================================================


def _resolve_chain(
    slug: str,
    strategy: Strategy | None,
    strategies: Iterable[Strategy] | None,
) -> tuple[Strategy, ...]:
    if strategy is not None:
        return (strategy,)
    if strategies is not None:
        return tuple(strategies)
    cfg = config_for(slug)
    if cfg is not None and cfg.strategy is not None:
        return (get_strategy(cfg.strategy),)
    return DEFAULT_CHAIN


def _try(html_source: str, slug: str, source_url: str | None, strat: Strategy) -> ParseAttempt:
    try:
        encyclical = _execute(html_source, slug, source_url, strat)
    except Exception as exc:  # noqa: BLE001
        return ParseAttempt(
            strategy_name=strat.name,
            encyclical=None,
            warnings=[
                ParseWarning(
                    code="strategy-crashed",
                    message=f"{strat.name}: {exc}",
                    severity="error",
                )
            ],
        )
    warnings_list = validate(encyclical)
    return ParseAttempt(strategy_name=strat.name, encyclical=encyclical, warnings=warnings_list)


def _pick_attempt(attempts: list[ParseAttempt]) -> ParseAttempt:
    for attempt in attempts:
        if attempt.encyclical is not None and not has_errors(attempt.warnings):
            return attempt
    return attempts[-1]


def _apply_overrides(encyclical: Encyclical, slug: str) -> Encyclical:
    cfg = config_for(slug)
    if cfg is None or not cfg.overrides:
        return encyclical
    patched = encyclical.model_copy(update=cfg.overrides)
    # Overrides commonly patch ``author`` for documents whose title block the
    # parser can't decode. Re-derive author_slug from the patched value so
    # the corpus filename matches the corrected name.
    if "author" in cfg.overrides and "author_slug" not in cfg.overrides:
        patched = patched.model_copy(update={"author_slug": slugify(patched.author)})
    return patched


# Pre-modern encyclicals sometimes emit chapter dividers inline as a
# single ``I. INHERITANCE`` heading rather than a ``CHAPTER ONE`` preamble
# with a separate title. Match those headings here so they don't get
# overwritten by the subsection-number heading that follows.
_ROMAN_HEADING_RE = _re.compile(r"^([IVXLCDM]+)\.\s+(.+)$")

_BOLD_MARKER_RE = _re.compile(r"\*\*([^*]+)\*\*")
_EMPHASIS_MARKER_RE = _re.compile(r"\*+")

_CANONICAL_LINK_RE = _re.compile(
    r'<link\b[^>]*rel="canonical"[^>]*href="([^"]+)"',
    _re.IGNORECASE,
)
_CANONICAL_LINK_REV_RE = _re.compile(
    r'<link\b[^>]*href="([^"]+)"[^>]*rel="canonical"',
    _re.IGNORECASE,
)
_OG_URL_RE = _re.compile(
    r'<meta\b[^>]*property="og:url"[^>]*content="([^"]+)"',
    _re.IGNORECASE,
)
# Older roman_curia pages carry neither tag, but their language switcher
# links to every translation — the ``EN`` entry is this page itself.
_SELF_LANGUAGE_LINK_RE = _re.compile(
    r'<a\b[^>]*href="(https?://[^"]+_en\.html?)"[^>]*>\s*EN\s*</a>',
    _re.IGNORECASE,
)


def _extract_source_url(html_source: str) -> str:
    """Pull the document's canonical URL out of its own ``<head>``.

    Modern vatican.va pages emit ``<link rel="canonical">`` and
    ``<meta property="og:url">``; either is good enough. Older roman_curia
    pages have neither, so fall back to the English entry of their
    language switcher. Returns an empty string if nothing matches.
    """
    for pattern in (
        _CANONICAL_LINK_RE,
        _CANONICAL_LINK_REV_RE,
        _OG_URL_RE,
        _SELF_LANGUAGE_LINK_RE,
    ):
        m = pattern.search(html_source)
        if m is not None:
            return m.group(1)
    return ""


# ---- the actual strategy execution -------------------------------------


def _execute(html_source: str, slug: str, source_url: str | None, strat: Strategy) -> Encyclical:
    tree = LexborHTMLParser(html_source)

    container = strat.find_body(tree)
    if container is None:
        raise ValueError("body container not found")

    title_ps = strat.find_title(tree, container)
    if not title_ps:
        raise ValueError("title paragraph not found")
    title_block = strat.parse_title_lines(_title_lines(title_ps))

    body_ps, footnote_ps = strat.split_body_and_footnotes(tree, container)
    body_ps = _after_title_block(body_ps, title_ps)
    if not body_ps:
        raise ValueError("no body paragraphs found")
    body_ps = strat.drop_preamble(body_ps)

    paragraphs, closing, promulgated, opening_salutation = _parse_body(body_ps, strat)
    salutation = LINE_BREAK.join(
        line for line in (title_block.salutation, *opening_salutation) if line
    )

    footnotes = _parse_footnotes(footnote_ps)

    incipit = _extract_incipit(paragraphs, title_block.title)

    paragraphs.extend(closing)

    return Encyclical(
        title_slug=slug,
        author_slug=slugify(title_block.author) if title_block.author else "",
        publication_date_slug=promulgated.isoformat(),
        title=title_block.title,
        subtitle=title_block.subtitle,
        author=title_block.author,
        author_rubric=title_block.author_rubric,
        document_type=title_block.document_type,
        promulgated=promulgated,
        incipit=incipit,
        salutation=salutation,
        paragraphs=paragraphs,
        footnotes=footnotes,
        source_url=source_url or _extract_source_url(html_source),
    )


def _title_lines(title_ps: list[LexborNode]) -> list[str]:
    """The title block as a list of logical lines.

    Fields are separated by ``<br>`` or by paragraph. A line that starts in
    lower case is a wrapped continuation of the one above (Una Caro's
    "Doctrinal Note on the Value of Matrimony<br>as an Exclusive Union…").
    """
    lines: list[str] = []
    for p in title_ps:
        for raw in split_on_breaks(p):
            line = " ".join(raw.replace("\xa0", " ").split())
            if not line:
                continue
            if lines and line[0].islower():
                lines[-1] = f"{lines[-1]} {line}"
            else:
                lines.append(line)
    return lines


def _after_title_block(body_ps: list[LexborNode], title_ps: list[LexborNode]) -> list[LexborNode]:
    """Drop the title block, and anything above it, from the body.

    Only applies when the title block sits inside the body container,
    above the first numbered paragraph; when it lives elsewhere (an
    abstract div) the body is left alone.
    Selectolax nodes are fresh wrappers on each access, so compare with
    ``==`` (same underlying node), never ``is``.
    """
    last = title_ps[-1]
    for i, p in enumerate(body_ps):
        if p == last:
            return body_ps[i + 1 :]
        if extract_paragraph_number(p.text(deep=True, strip=True))[0] is not None:
            break
    return body_ps


def _parse_body(  # noqa: PLR0912, PLR0915
    body_ps: list[LexborNode], strat: Strategy
):
    """Walk the body paragraphs and build the paragraph list.

    Uses ``strat.is_heading``, ``strat.chapter_preamble_numeral``,
    ``strat.find_dateline_index``, and ``strat.looks_like_signature``.
    Salutation lines the source sets before the first paragraph (Paul VI's
    addressees and greeting) are returned separately — they belong to the
    salutation block, not the body. Pending-chapter logic combines
    ``CHAPTER ONE`` preamble paragraphs with the one or more title
    paragraphs that follow into a single ``"I. Title"`` section name —
    :mod:`encyclicals_press.render` then emits these as
    ``#chapter-divider`` blocks.
    """
    paragraphs: list[Paragraph] = []
    current_chapter: str | None = None
    current_section: str | None = None
    pending_chapter: str | None = None
    pending_chapter_titles: list[str] = []
    pending_paragraph_number: int | None = None
    closing: list[Paragraph] = []
    opening_salutation: list[str] = []
    # Once chapters arrive as ``CHAPTER ONE`` preambles, a Roman-numbered
    # heading is a subsection inside one (Laudato Si' "I. POLLUTION AND
    # CLIMATE CHANGE"), not a chapter of its own.
    chapters_from_preambles = False

    def stack_section(heading: str | None) -> str | None:
        # Headings stacked with no prose between them (a section title over
        # its first subsection) are all kept, outermost first — the flat
        # schema would otherwise let the innermost overwrite the rest.
        if heading is None:
            return current_section
        bare = current_section is not None and (
            not paragraphs or paragraphs[-1].section != current_section
        )
        return f"{current_section}{LINE_BREAK}{heading}" if bare else heading

    def flush_chapter() -> str | None:
        nonlocal pending_chapter, pending_chapter_titles
        if pending_chapter is None:
            return None
        title_text = " ".join(pending_chapter_titles).strip()
        out = f"{pending_chapter}. {title_text}" if title_text else f"{pending_chapter}."
        pending_chapter = None
        pending_chapter_titles = []
        return out

    dateline_idx = strat.find_dateline_index(body_ps)
    body_range = body_ps[:dateline_idx] if dateline_idx is not None else body_ps

    for p in body_range:
        if is_empty(p):
            continue
        if not paragraphs:
            opening_md = node_to_markdown(p)
            if strat.is_salutation(opening_md):
                # The renderer sets the salutation in italics itself.
                opening_salutation.append(_EMPHASIS_MARKER_RE.sub("", opening_md).strip())
                continue
            if is_salutation_label(opening_md):
                continue
        form = strat.classify_block(p)
        if form != "prose":
            # Set-off blocks (quotations, verse, separators, sign-offs) belong
            # to the passage they sit in but never carry a paragraph number
            # or open a heading.
            text = "" if form == "section-break" else node_to_markdown(p, keep_breaks=True)
            if form == "quote":
                text = text.replace(LINE_BREAK, " ")
            paragraphs.append(
                Paragraph(
                    kind=form,
                    number=None,
                    chapter=current_chapter,
                    section=current_section,
                    text=_BOLD_MARKER_RE.sub(r"\1", text) if form == "signature" else text,
                )
            )
            continue
        md = node_to_markdown(p)
        if not md.strip():
            continue
        number, body_text = extract_paragraph_number(md)
        if number is not None and not is_caps_label(md):
            chapter_section = flush_chapter()
            if chapter_section is not None:
                current_chapter = chapter_section
                current_section = None
            paragraphs.append(
                Paragraph(
                    number=number,
                    chapter=current_chapter,
                    section=current_section,
                    text=body_text,
                )
            )
            pending_paragraph_number = None
            continue
        if strat.is_heading(p):
            heading_text = clean_heading_text(md)
            chapter_numeral = strat.chapter_preamble_numeral(heading_text)
            if chapter_numeral is not None:
                chapter_section = flush_chapter()
                if chapter_section is not None:
                    current_chapter = chapter_section
                    current_section = None
                pending_chapter = chapter_numeral
                chapters_from_preambles = True
                continue
            if pending_chapter is not None:
                pending_chapter_titles.append(title_case(heading_text).rstrip("."))
                continue
            roman_heading = _ROMAN_HEADING_RE.match(heading_text)
            if roman_heading is not None and not chapters_from_preambles:
                # Direct ``I. INHERITANCE`` / ``I. Prayer as a school of hope``
                # chapter heading (JP2-era + Benedict-era), as opposed to a
                # ``CHAPTER ONE`` preamble + separate title pair. The chapter
                # title casing comes verbatim from the source — the renderer
                # normalises to small caps at display time.
                chapter_section = flush_chapter()
                if chapter_section is not None:
                    current_chapter = chapter_section
                numeral = roman_heading.group(1)
                title_text = roman_heading.group(2).strip().rstrip(".")
                current_chapter = f"{numeral}. {title_text}" if title_text else f"{numeral}."
                current_section = None
                continue
            heading_number, heading_remainder = extract_paragraph_number(heading_text)
            if heading_number is not None and not is_caps_label(heading_text):
                # Pre-modern JP2 layout: each paragraph is introduced by a
                # bolded "N. Subsection title" heading, and the prose that
                # follows is unnumbered. Treat the heading as both the
                # paragraph number for the next prose block and the section
                # name.
                pending_paragraph_number = heading_number
                current_section = stack_section(heading_remainder or None)
            else:
                current_section = stack_section(heading_text)
            continue
        chapter_section = flush_chapter()
        if chapter_section is not None:
            current_chapter = chapter_section
            current_section = None
        paragraphs.append(
            Paragraph(
                number=pending_paragraph_number,
                chapter=current_chapter,
                section=current_section,
                text=md,
            )
        )
        pending_paragraph_number = None

    promulgated = None
    if dateline_idx is not None:
        dateline_p = body_ps[dateline_idx]
        dateline_md = node_to_markdown(dateline_p).strip()
        promulgated = parse_dateline_date(dateline_md)
        closing.append(Paragraph(kind="dateline", number=None, section=None, text=dateline_md))
        # One or more signatory blocks follow — a pope alone, or a prefect
        # and secretary followed by the papal approval (curial documents).
        for sig_p in body_ps[dateline_idx + 1 :]:
            if is_empty(sig_p):
                continue
            sig_md = node_to_markdown(sig_p, keep_breaks=True)
            if not strat.looks_like_signature(sig_md):
                break
            if len(closing) > 1 and LINE_BREAK not in sig_md.strip():
                # Further signatories are name-over-office blocks; a lone
                # caps line after the first (Paul VI's "NOTES") is a label.
                break
            # The renderer styles signatures itself; drop the source's
            # ``<b>`` so the block isn't doubly emphasised.
            sig_md = _BOLD_MARKER_RE.sub(r"\1", sig_md)
            closing.append(Paragraph(kind="signature", number=None, section=None, text=sig_md))

    if promulgated is None:
        raise ValueError("could not extract promulgation date from body")

    paragraphs = _repair_dropped_digits(_number_unmarked_opening(paragraphs))
    return paragraphs, closing, promulgated, opening_salutation


def _number_unmarked_opening(paragraphs: list[Paragraph]) -> list[Paragraph]:
    """Give §1 to an opening paragraph the source left unnumbered.

    Paul VI's vatican.va pages print "2." onwards but not "1."; the prose
    before §2 is §1. Only applies when numbering starts at exactly 2.
    """
    first = next((i for i, p in enumerate(paragraphs) if p.number is not None), None)
    if first is None or paragraphs[first].number != 2:  # noqa: PLR2004
        return paragraphs
    for i, p in enumerate(paragraphs[:first]):
        if p.kind == "prose":
            return [*paragraphs[:i], p.model_copy(update={"number": 1}), *paragraphs[i + 1 :]]
    return paragraphs


def _repair_dropped_digits(paragraphs: list[Paragraph]) -> list[Paragraph]:
    """Fix a paragraph number that lost its leading digit(s) in the source.

    Ecclesiam Suam runs "62., 3., 64.": when a number breaks an otherwise
    contiguous run and the expected number ends with it, it's a typo.
    """
    numbered = [i for i, p in enumerate(paragraphs) if p.number is not None]
    out = list(paragraphs)
    for prev, cur, nxt in zip(numbered, numbered[1:], numbered[2:], strict=False):
        before, here, after = out[prev].number, out[cur].number, out[nxt].number
        expected = before + 1
        if here != expected and after == expected + 1 and str(expected).endswith(str(here)):
            out[cur] = out[cur].model_copy(update={"number": expected})
    return out


_FOOTNOTE_DEF_HEAD_RE = _re.compile(r"\[(\d+)\]")
_FOOTNOTE_DEF_BARE_HEAD_RE = _re.compile(r"(\d+)\]")
_FTN_ANCHOR_NAME_RE = _re.compile(r"^_ftn(\d+)$")


def _parse_footnotes(footnote_ps: list[LexborNode]) -> list[Footnote]:  # noqa: PLR0912
    """Recover footnote definitions from the paragraphs the strategy gave us.

    Resilient to two vatican.va quirks observed in the wild:

    * **Malformed visible label.** Some pages emit ``<a name="_ftn86"></a>86]``
      — empty anchor followed by a half-bracketed ``86]`` literal that
      doesn't match the canonical ``[N]`` pattern. Fall back to the anchor's
      ``name="_ftn{N}"`` attribute, which never lies about the number.

    * **Multiple footnotes in one ``<p>``.** Fratelli Tutti packs ftn 118
      and 119 into a single paragraph: ``<a name="_ftn118">[118]</a> body...
      <a name="_ftn119">[119]</a> body...``. Split on each
      ``<a name="_ftnN">`` anchor and emit one footnote per segment.
    """
    footnotes: list[Footnote] = []
    for p in footnote_ps:
        if is_empty(p):
            continue
        anchor_numbers = _collect_def_anchor_numbers(p)
        md = node_to_markdown(p)

        if len(anchor_numbers) <= 1:
            number = _extract_footnote_number(md, anchor_numbers)
            if number is None:
                continue
            footnotes.append(Footnote(number=number, text=_strip_leading_marker(md)))
            continue

        # Multiple footnotes packed into one paragraph: split on the [N]
        # marker corresponding to each anchor, in order.
        segments = _split_packed_footnotes(md, anchor_numbers)
        for number, text in segments:
            footnotes.append(Footnote(number=number, text=text))
    return footnotes


def _collect_def_anchor_numbers(p: LexborNode) -> list[int]:
    numbers: list[int] = []
    for anchor in p.css("a"):
        name = anchor.attributes.get("name") or ""
        m = _FTN_ANCHOR_NAME_RE.match(name)
        if m is not None:
            numbers.append(int(m.group(1)))
    return numbers


def _extract_footnote_number(md: str, anchor_numbers: list[int]) -> int | None:
    """Number from ``[N]`` if present, else from the def anchor, else None."""
    m = _FOOTNOTE_DEF_HEAD_RE.search(md[:20])
    if m is not None:
        return int(m.group(1))
    if anchor_numbers:
        return anchor_numbers[0]
    return None


def _strip_leading_marker(md: str) -> str:
    """Drop the leading ``[N]`` / ``N]`` marker from a definition's body."""
    md = md.lstrip()
    m = _FOOTNOTE_DEF_HEAD_RE.match(md)
    if m is not None:
        return md[m.end() :].strip()
    m = _FOOTNOTE_DEF_BARE_HEAD_RE.match(md)
    if m is not None:
        return md[m.end() :].strip()
    return md


def _split_packed_footnotes(md: str, anchor_numbers: list[int]) -> list[tuple[int, str]]:
    """Slice *md* at each ``[N]`` matching one of *anchor_numbers*, in order."""
    out: list[tuple[int, str]] = []
    cursor = 0
    pending: int | None = None
    for n in anchor_numbers:
        pattern = _re.compile(r"\b" + str(n) + r"\]")
        match = pattern.search(md, cursor)
        if match is None:
            continue
        if pending is not None:
            out.append((pending, md[cursor : match.start()].strip().rstrip("[").strip()))
        pending = n
        cursor = match.end()
    if pending is not None:
        out.append((pending, md[cursor:].strip()))
    return out


def _extract_incipit(paragraphs: list[Paragraph], title: str) -> str | None:
    """The Latin opening words used as the title-page incipit, or ``None``
    when the document has none distinct from its title.

    Look for the first italic span in paragraph 1. Use it only if it
    contains the title's first word — that filters out scripture-citation
    italics like ``*1 Jn*`` / ``*Rom*`` / ``*Jn*`` that open paragraph 1 in
    many encyclicals — and only if it says more than the title does (Spe
    Salvi's *Spe salvi facti sumus*). An incipit that merely repeats the
    title (*Una caro*, *“Fratelli tutti”*) would print it twice.
    """
    candidate = _first_italic_echoing_title(paragraphs, title)
    if candidate is None or _words(candidate) == _words(title):
        return None
    return title_case(candidate)


def _first_italic_echoing_title(paragraphs: list[Paragraph], title: str) -> str | None:
    title_first = title.split(maxsplit=1)[0].lower() if title.split() else ""
    paragraph_one = next((p for p in paragraphs if p.number == 1), None)
    if paragraph_one is None or not title_first:
        return None
    for m in _re.finditer(r"\*([^*]+)\*", paragraph_one.text):
        candidate = m.group(1).strip().rstrip(",.;")
        words = _words(candidate)
        if title_first not in words:
            continue
        # A single-word italic that just echoes the title's first word
        # (``*caritas*`` in *Caritas in Veritate* §1) is no incipit.
        if len(words) == 1 and len(title.split()) > 1:
            return None
        return candidate
    return None


def _words(text: str) -> list[str]:
    """Case- and punctuation-insensitive word list, for comparing phrases."""
    return _re.sub(r"[^\w]+", " ", text).casefold().split()
