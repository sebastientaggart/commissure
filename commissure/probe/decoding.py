"""Shared BOM decoding and extracted-text quality checks for raw-byte parsers and probes.

Lives under `commissure/probe/` (stdlib only, no imports from `commissure/parse/`) so both
probes and parsers can share it without circular imports or coupling parser versions to
unrelated format-specific probe code.
"""

from __future__ import annotations

import codecs
import unicodedata
from collections.abc import Mapping
from typing import Any

# Check UTF-32 BOMs before UTF-16: `BOM_UTF32_LE` (`ff fe 00 00`) starts with `BOM_UTF16_LE`
# (`ff fe`), so checking UTF-16 first would misdecode UTF-32-LE as UTF-16-LE with leading NULs.
BOMS: tuple[tuple[bytes, str], ...] = (
    (codecs.BOM_UTF8, "utf-8"),
    (codecs.BOM_UTF32_LE, "utf-32-le"),
    (codecs.BOM_UTF32_BE, "utf-32-be"),
    (codecs.BOM_UTF16_LE, "utf-16-le"),
    (codecs.BOM_UTF16_BE, "utf-16-be"),
)

# Standard text whitespace controls: tab, LF, CR, and form feed (`\f`, which PDF-to-text
# extractors such as `pdftotext` emit between pages). Any other `Cc` control character
# (including NUL) flags binary or mangled input.
ALLOWED_CONTROLS = frozenset("\t\n\r\f")


def decode_bom(raw: bytes) -> tuple[str, str] | None:
    """Decode `raw` if it starts with a UTF BOM, returning `(text, encoding)` or `None`."""
    for bom, enc in BOMS:
        if raw.startswith(bom):
            return raw[len(bom) :].decode(enc, errors="replace"), enc
    return None


def text_quality_counts(text: str) -> dict[str, int]:
    """Count `U+FFFD` replacement characters, non-whitespace C0/C1 controls, and NULs."""
    return {
        "replacement_chars": text.count("\ufffd"),
        "control_chars": sum(
            1 for ch in text if unicodedata.category(ch) == "Cc" and ch not in ALLOWED_CONTROLS
        ),
        "nul_chars": text.count("\x00"),
    }


def text_quality_issues(counts: Mapping[str, int]) -> list[dict[str, Any]]:
    """Canonical parser issues for non-zero replacement or non-whitespace control counts."""
    issues: list[dict[str, Any]] = []
    if counts["replacement_chars"]:
        issues.append(
            {
                "code": "replacement_chars",
                "count": counts["replacement_chars"],
                "detail": "text contains U+FFFD replacement characters",
            }
        )
    if counts["control_chars"]:
        issues.append(
            {
                "code": "control_chars",
                "count": counts["control_chars"],
                "nul_chars": counts["nul_chars"],
                "detail": "text contains non-whitespace control characters",
            }
        )
    return issues
