"""Plain-text decoding and reconnaissance for `.txt` and `.md` files.

Decoding follows byte-order mark (UTF-8, UTF-32, UTF-16), then strict UTF-8, then
Windows-1252 fallback (`fell_back=True`). Raw bytes are decoded without universal-newline
translation or whitespace collapsing so downstream parsers and `Evidence.span` offsets stay
exact against the original characters.
"""

from __future__ import annotations

import codecs
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from commissure.limits import DEFAULT_LIMITS, Limits, check_file_bytes

# Check UTF-32 BOMs before UTF-16: `BOM_UTF32_LE` (`ff fe 00 00`) starts with `BOM_UTF16_LE`
# (`ff fe`), so checking UTF-16 first would misdecode UTF-32-LE as UTF-16-LE with leading NULs.
_BOMS: tuple[tuple[bytes, str], ...] = (
    (codecs.BOM_UTF8, "utf-8"),
    (codecs.BOM_UTF32_LE, "utf-32-le"),
    (codecs.BOM_UTF32_BE, "utf-32-be"),
    (codecs.BOM_UTF16_LE, "utf-16-le"),
    (codecs.BOM_UTF16_BE, "utf-16-be"),
)

# Standard text whitespace controls: tab, LF, CR, and form feed (`\f`, which PDF-to-text
# extractors such as `pdftotext` emit between pages). Any other `Cc` control character
# (including NUL) flags binary or mangled input.
_ALLOWED_CONTROLS = frozenset("\t\n\r\f")


@dataclass(frozen=True)
class DecodedText:
    text: str
    encoding: str
    bom: bool
    fell_back: bool


def decode_text(raw: bytes) -> DecodedText:
    """Decode `raw` by BOM, then strict UTF-8, then Windows-1252 fallback."""
    for bom, enc in _BOMS:
        if raw.startswith(bom):
            return DecodedText(
                text=raw[len(bom) :].decode(enc, errors="replace"),
                encoding=enc,
                bom=True,
                fell_back=False,
            )
    try:
        return DecodedText(text=raw.decode("utf-8"), encoding="utf-8", bom=False, fell_back=False)
    except UnicodeDecodeError:
        # Windows-1252 decodes every byte except five (0x81, 0x8D, 0x8F, 0x90, 0x9D);
        # those five become U+FFFD and are counted in `replacement_chars`.
        return DecodedText(
            text=raw.decode("cp1252", errors="replace"),
            encoding="cp1252",
            bom=False,
            fell_back=True,
        )


def text_stats(text: str) -> dict[str, Any]:
    """Counts of characters, lines, line-ending mix, U+FFFD, and non-whitespace controls."""
    crlf = text.count("\r\n")
    lf = text.count("\n") - crlf
    cr = text.count("\r") - crlf
    replacement_chars = text.count("\ufffd")
    control_chars = sum(
        1 for ch in text if unicodedata.category(ch) == "Cc" and ch not in _ALLOWED_CONTROLS
    )
    nul_chars = text.count("\x00")
    return {
        "chars": len(text),
        "lines": len(text.splitlines()),
        "line_endings": {"crlf": crlf, "lf": lf, "cr": cr},
        "replacement_chars": replacement_chars,
        "control_chars": control_chars,
        "nul_chars": nul_chars,
    }


def probe_text(path: Path, *, limits: Limits = DEFAULT_LIMITS) -> dict[str, Any]:
    """Inspect a plain-text file without modifying it."""
    check_file_bytes(path, limits)
    raw = path.read_bytes()
    decoded = decode_text(raw)
    stats = text_stats(decoded.text)
    endings = stats["line_endings"]

    flags: list[str] = []
    if decoded.fell_back:
        flags.append("encoding_fallback")
    if sum(count > 0 for count in endings.values()) > 1:
        flags.append("mixed_line_endings")
    if stats["replacement_chars"]:
        flags.append("replacement_chars")
    if stats["control_chars"]:
        flags.append("control_chars")
    if stats["nul_chars"]:
        flags.append("nul_bytes")
    if not decoded.text.strip():
        flags.append("no_content")

    return {
        "size_bytes": len(raw),
        "encoding": decoded.encoding,
        "bom": decoded.bom,
        **stats,
        "flags": flags,
    }
