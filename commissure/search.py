"""Keyword and phrase search over current parsed text (FTS5).

Reads `extracted_text_fts` joined to `current_text`, so tombstoned and non-current
versions stay out. Hits point at a source location (locator, parser, page, offsets);
the snippet is display-only and is never an extraction input. Callers extract from
the item text using `start` and `end` as a pointer.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import asdict, dataclass
from typing import Any

from commissure.parse import PARSERS
from commissure.recipes import parsers_for

SNIPPET_CONTEXT = 80
DEFAULT_LIMIT = 20
DEFAULT_TEXT = ("ocr", "default")
# Noncharacter sentinels for FTS5 highlight() (avoid ASCII control chars that may appear
# in raw extracted text). Spans come from highlight() because FTS5 rejects offsets() here.
_HL_OPEN = "\ufdd0\ufdd1"
_HL_CLOSE = "\ufdd2\ufdd3"


class SearchUsageError(ValueError):
    """Empty query, unknown parser, bad limit, or FTS5 syntax error."""


class SearchFromWorker(RuntimeError):
    """`ctx.search` was called from a worker thread."""


@dataclass(frozen=True)
class Hit:
    locator: str
    source_id: int
    item_version_id: int
    parser: str
    page: int | None
    snippet: str
    start: int
    end: int
    via_ocr: bool
    confidence: float | None
    extracted_text_id: int
    stale: bool

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def phrase_query(query: str) -> str:
    """One FTS5 phrase: quotes doubled, the whole string wrapped in quotes."""
    return '"' + query.replace('"', '""') + '"'


def block_at(structure: dict[str, Any], offset: int) -> dict[str, Any] | None:
    """The block where start <= offset < end. Empty spans (start == end) contain nothing."""
    for block in structure.get("blocks") or ():
        start = block.get("start")
        end = block.get("end")
        if start is None or end is None:
            continue
        if start <= offset < end:
            return block
    return None


def snippet(text: str, start: int, end: int, *, context: int = SNIPPET_CONTEXT) -> str:
    """Display window around `[start, end)`. The match is included in full; context is bounded."""
    left = max(0, start - context)
    right = min(len(text), end + context)
    body = text[left:right]
    collapsed = re.sub(r"\s+", " ", body).strip()
    prefix = "…" if left > 0 else ""
    suffix = "…" if right < len(text) else ""
    return f"{prefix}{collapsed}{suffix}"


def _preferred_parser(locator: str, rows_by_parser: dict[str, sqlite3.Row]) -> str | None:
    preferred = parsers_for(DEFAULT_TEXT, locator)
    for name in preferred:
        row = rows_by_parser.get(name)
        if row is not None and not row["stale"]:
            return name
    for name in preferred:
        if name in rows_by_parser:
            return name
    return None


def _location(structure: dict[str, Any], start: int) -> tuple[int | None, bool, float | None]:
    block = block_at(structure, start)
    if block is None:
        return None, False, None
    flags = block.get("flags") or []
    return block.get("page"), "ocr" in flags, block.get("confidence")


def _spans_from_highlight(marked: str) -> list[tuple[int, int]]:
    """Character spans of highlighted terms, mapped back to the unmarked text."""
    spans: list[tuple[int, int]] = []
    i = 0
    orig = 0
    open_len = len(_HL_OPEN)
    close_len = len(_HL_CLOSE)
    while True:
        pos = marked.find(_HL_OPEN, i)
        if pos < 0:
            break
        orig += pos - i
        term_start = pos + open_len
        end = marked.find(_HL_CLOSE, term_start)
        if end < 0:
            break
        term_len = end - term_start
        spans.append((orig, orig + term_len))
        orig += term_len
        i = end + close_len
    return spans


def _hits_from_row(
    row: sqlite3.Row,
    *,
    phrase: bool,
    query: str,
    highlighted: str | None,
) -> list[Hit]:
    text = row["text"]
    structure = json.loads(row["structure"])
    if phrase:
        spans = [
            (m.start(), m.end()) for m in re.finditer(re.escape(query), text, flags=re.IGNORECASE)
        ]
    else:
        spans = _spans_from_highlight(highlighted or "")

    out: list[Hit] = []
    for start, end in spans:
        page, via_ocr, confidence = _location(structure, start)
        out.append(
            Hit(
                locator=row["locator"],
                source_id=row["source_id"],
                item_version_id=row["item_version_id"],
                parser=row["parser"],
                page=page,
                snippet=snippet(text, start, end),
                start=start,
                end=end,
                via_ocr=via_ocr,
                confidence=confidence,
                extracted_text_id=row["extracted_text_id"],
                stale=bool(row["stale"]),
            )
        )
    return out


def search(
    conn: sqlite3.Connection,
    query: str,
    *,
    parser: str | None = None,
    limit: int = DEFAULT_LIMIT,
    phrase: bool = True,
) -> list[Hit]:
    """Search current parsed text. Raises `SearchUsageError` on bad input or FTS syntax."""
    if not query or not query.strip():
        raise SearchUsageError("query must not be empty")
    if limit < 1:
        raise SearchUsageError("limit must be at least 1")
    if parser is not None and parser not in PARSERS:
        raise SearchUsageError(f"unknown parser {parser!r}")

    match = phrase_query(query) if phrase else query
    if phrase:
        select = (
            "SELECT ct.item_id, ct.source_id, ct.locator, ct.item_version_id,"
            " ct.extracted_text_id, ct.parser, ct.text, ct.structure, ct.stale"
        )
    else:
        select = (
            "SELECT ct.item_id, ct.source_id, ct.locator, ct.item_version_id,"
            " ct.extracted_text_id, ct.parser, ct.text, ct.structure, ct.stale,"
            " highlight(extracted_text_fts, 0, ?, ?) AS fts_highlight"
        )
    sql = (
        select + " FROM extracted_text_fts"
        " JOIN current_text ct ON ct.extracted_text_id = extracted_text_fts.rowid"
        " WHERE extracted_text_fts MATCH ?"
    )
    params: list[Any] = []
    if not phrase:
        params.extend([_HL_OPEN, _HL_CLOSE])
    params.append(match)
    if parser is not None:
        sql += " AND ct.parser = ?"
        params.append(parser)
    sql += " ORDER BY ct.extracted_text_id"

    # The query alone, against the index alone: FTS5 parses it even when the index is
    # empty, so an error here is the caller's input. Classifying the main query's errors
    # by message instead would report a core bug ("no such column: ct.stale") as one.
    try:
        conn.execute(
            "SELECT 1 FROM extracted_text_fts WHERE extracted_text_fts MATCH ? LIMIT 1",
            (match,),
        ).fetchall()
    except sqlite3.OperationalError as exc:
        raise SearchUsageError(f"invalid FTS query: {exc}") from exc
    # Stream matches in `extracted_text_id` order and stop as soon as `limit` hits are
    # collected, avoiding loading full text blobs for every matching document in the corpus.
    preferred_cache: dict[int, str | None] = {}
    hits: list[Hit] = []
    cursor = conn.execute(sql, params)
    try:
        for row in cursor:
            if parser is None:
                item_id = row["item_id"]
                if item_id not in preferred_cache:
                    # Keep the preferred parser's MATCH row only (selecting only parser/stale).
                    by_parser = {
                        r["parser"]: r
                        for r in conn.execute(
                            "SELECT parser, stale FROM current_text WHERE item_id = ?",
                            (item_id,),
                        )
                    }
                    preferred_cache[item_id] = _preferred_parser(row["locator"], by_parser)
                if row["parser"] != preferred_cache[item_id]:
                    continue
            highlighted = None if phrase else row["fts_highlight"]
            row_hits = _hits_from_row(row, phrase=phrase, query=query, highlighted=highlighted)
            row_hits.sort(key=lambda h: h.start)
            for hit in row_hits:
                hits.append(hit)
                if len(hits) >= limit:
                    return hits
    finally:
        cursor.close()
    return hits
