"""Batch fetch every document listed in ``docs/ENCYCLICALS.md``.

Drives :func:`encyclicals_press.fetch.fetch_encyclical` in a single process so
the 1 req/sec throttle is honored across all URLs. The slug comes from the
table's first column, so abbreviated vatican.va filenames still land on the
documented slug. Already-cached documents are skipped unless ``--refetch``.

Usage::

    uv run python scripts/batch_fetch.py [--refetch] [SLUG ...]
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

from encyclicals_press.fetch import fetch_encyclical, input_path

DOC_LIST = Path(__file__).resolve().parents[1] / "docs" / "ENCYCLICALS.md"
_ROW_RE = re.compile(r"^\|\s*`([^`]+)`\s*\|.*<(https?://[^>]+)>\s*\|\s*$")


def documented_urls(doc_list: Path = DOC_LIST) -> list[tuple[str, str]]:
    """Return ``(slug, url)`` for every table row in *doc_list*."""
    rows: list[tuple[str, str]] = []
    for line in doc_list.read_text(encoding="utf-8").splitlines():
        m = _ROW_RE.match(line)
        if m is not None:
            rows.append((m.group(1), m.group(2)))
    return rows


def main(argv: list[str]) -> int:
    refetch = "--refetch" in argv
    wanted = {a for a in argv if not a.startswith("--")}
    rows = [(s, u) for s, u in documented_urls() if not wanted or s in wanted]
    failures: list[tuple[str, str]] = []
    for i, (slug, url) in enumerate(rows, 1):
        tag = f"[{i:>2}/{len(rows)}]"
        if input_path(slug).exists() and not refetch:
            print(f"{tag} --  {slug} (cached)")
            continue
        try:
            fetch_encyclical(url, slug=slug)
            print(f"{tag} OK  {slug}")
        except Exception as exc:  # noqa: BLE001
            print(f"{tag} ERR {slug} -> {exc}", file=sys.stderr)
            failures.append((slug, str(exc)))
    if failures:
        print(f"\n{len(failures)} failure(s):", file=sys.stderr)
        for slug, err in failures:
            print(f"  {slug}: {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
