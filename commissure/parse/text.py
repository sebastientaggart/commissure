"""Plain-text parser: `.txt` and `.md` items as one verbatim `document` block.

Decoding follows byte-order mark (UTF-8, UTF-32, UTF-16), then strict UTF-8, then
Windows-1252 with an `encoding_fallback` diagnostic. Decoded characters are kept verbatim,
including CR/LF and whitespace, so `Evidence.span` offsets index the original characters
without drift. No pages are emitted.

Mangled or binary-like content surfaces as warning diagnostics (`replacement_chars` for
U+FFFD, including bytes replaced during decoding, and `control_chars` for C0/C1 control
characters other than tab, LF, CR, and form feed) without dropping text or blocking stages.
"""

from __future__ import annotations

from pathlib import Path

from commissure.limits import DEFAULT_LIMITS, Limits, check_file_bytes
from commissure.parse.model import DocBuilder, ParsedDoc
from commissure.probe.text import decode_text, text_stats


def parse_text(path: Path, limits: Limits = DEFAULT_LIMITS) -> ParsedDoc:
    check_file_bytes(path, limits)
    raw = path.read_bytes()
    decoded = decode_text(raw)
    stats = text_stats(decoded.text)

    b = DocBuilder()
    b.block("document", decoded.text)
    b.metadata = {
        "encoding": decoded.encoding,
        "bom": decoded.bom,
        **stats,
    }
    if decoded.fell_back:
        b.issue(
            "encoding_fallback",
            detail="bytes did not decode as UTF-8; read as Windows-1252",
        )
    if stats["replacement_chars"]:
        b.issue(
            "replacement_chars",
            count=stats["replacement_chars"],
            detail="text contains U+FFFD replacement characters",
        )
    if stats["control_chars"]:
        b.issue(
            "control_chars",
            count=stats["control_chars"],
            nul_chars=stats["nul_chars"],
            detail="text contains non-whitespace control characters",
        )
    return b.build()
