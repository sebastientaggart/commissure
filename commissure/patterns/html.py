"""HTML fragment helpers for `INTERFACE` pages and `render_page` deliverables.

Every function returns a plain ``str`` of HTML built on core's ``report.css`` classes:
concatenate it into an interface fragment, or pass it through ``| safe`` in a Jinja
template (``str + Markup`` would escape the other side). All untrusted text is HTML-escaped
and made inert against CSS resource-URL patterns (``(`` and ``@`` encoded) so corpus quotes
cannot inject markup or trip ``page_external_resource_count``.
"""

from __future__ import annotations

import math
import urllib.parse
from collections.abc import Iterable, Mapping
from html import escape
from typing import Any

from commissure.evidence import Evidence


def _inert(text: str) -> str:
    """Escape HTML and encode `(` and `@` so corpus text cannot trip the offline URL guard."""
    return escape(text, quote=True).replace("(", "&#40;").replace("@", "&#64;")


def _safe_href(url: str) -> str:
    """Validate that `url` is relative or http(s), then HTML-escape it for an `href` attribute."""
    scheme = urllib.parse.urlsplit(url.strip()).scheme.lower()
    if scheme and scheme not in ("http", "https"):
        raise ValueError(f"unsupported URL scheme {scheme!r} in {url!r}")
    return escape(url, quote=True)


def quote_html(
    evidence: Evidence,
    *,
    url: str | None = None,
    show_ocr: bool = True,
) -> str:
    """Format a checked ``Evidence`` pointer as an HTML citation fragment.

    Pass ``url=view.original_url(evidence)`` on a served ``INTERFACE`` page to link to the
    original; omit ``url`` (default ``None``) in standalone offline ``outputs/`` files.
    """
    locator = evidence.locator or f"item version {evidence.item_version_id}"
    page = f", page {evidence.page}" if evidence.page is not None else ""
    where_text = _inert(f"{locator}{page}")
    where_inner = f'<a href="{_safe_href(url)}">{where_text}</a>' if url else where_text
    where_html = f'<small class="muted">{where_inner}</small>'

    ocr_html = ""
    if show_ocr and evidence.via_ocr:
        ocr_label = f"OCR {evidence.confidence:.0f}%" if evidence.confidence is not None else "OCR"
        ocr_html = f' <span class="badge badge-ocr">{ocr_label}</span>'

    if evidence.text is not None:
        return f"&ldquo;{_inert(evidence.text)}&rdquo; {where_html}{ocr_html}"
    return f"{where_html}{ocr_html}"


def bar_list(
    items: Iterable[tuple[str, int | float] | tuple[str, int | float, str]],
    *,
    max_value: float | None = None,
    empty: str = "None",
) -> str:
    """Render ranked values as a ``<ul class="chart-bars">`` fragment.

    Each item is ``(label, value)`` or ``(label, value, display)``. When ``items`` is empty,
    renders an honest muted empty state (or ``""`` if ``empty`` is empty).
    """
    rows: list[tuple[str, float, str]] = []
    for entry in items:
        if len(entry) == 2:
            label, value = entry
            display = (
                str(value)
                if isinstance(value, int) and not isinstance(value, bool)
                else (f"{float(value):g}")
            )
        elif len(entry) == 3:
            label, value, display = entry
        else:
            raise ValueError(f"expected (label, value) or (label, value, display), got {entry!r}")
        num = float(value)
        if not math.isfinite(num):
            raise ValueError(f"bar_list value must be finite, got {value!r}")
        rows.append((str(label), num, str(display)))

    if not rows:
        return f'<p class="muted">{_inert(empty)}</p>' if empty else ""

    if max_value is not None:
        top = float(max_value)
        if not math.isfinite(top):
            raise ValueError(f"max_value must be finite, got {max_value!r}")
    else:
        top = max((v for _, v, _ in rows), default=0.0)
    parts: list[str] = []
    for label, value, display in rows:
        pct = 0.0 if top <= 0 or value <= 0 else min(100.0, 100.0 * value / top)
        parts.append(
            f'<li><span class="chart-bar-label">{_inert(label)}</span>'
            f'<span class="chart-bar-track"><span class="chart-bar" '
            f'style="width: {pct:.1f}%"></span></span>'
            f'<span class="chart-bar-value">{_inert(display)}</span></li>'
        )
    return '<ul class="chart-bars">' + "".join(parts) + "</ul>"


def review_summary_html(
    report: Mapping[str, Any],
    *,
    review_url: str | None = None,
    include_superseded: bool = False,
) -> str:
    """Render a ``ctx.review_report()`` or ``view.review_report()`` snapshot as HTML.

    Publishes each random sample with its ``n``, error rate, and Wilson 95% interval, keeps
    spot checks explicitly unrated, and renders an honest empty state when no review exists.
    By default filters out superseded samples while noting how many earlier samples exist;
    pass ``include_superseded=True`` to list them with a ``superseded`` badge.
    """
    all_samples = list(report.get("samples") or ())
    spot_checks = list(report.get("spot_checks") or ())

    superseded_count = 0
    shown_samples: list[Mapping[str, Any]] = []
    for sample in all_samples:
        status = (sample.get("snapshot") or {}).get("status")
        if status == "superseded":
            superseded_count += 1
            if not include_superseded:
                continue
        shown_samples.append(sample)

    parts: list[str] = []
    if shown_samples:
        body_rows: list[str] = []
        for s in shown_samples:
            check_id = _inert(str(s.get("check_id", "")))
            seed = s.get("seed")
            seed_html = (
                f' <small class="muted">seed {_inert(str(seed))}</small>'
                if seed is not None
                else ""
            )
            question = _inert(str(s.get("question", "")))
            n = int(s.get("n") or 0)
            pop = int(s.get("population") or 0)
            sample_bits = [f"all {pop}" if pop and n == pop else f"{n} of {pop}"]
            pending = int(s.get("pending") or 0)
            unclear = int(s.get("unclear") or 0)
            if unclear:
                sample_bits.append(f"{unclear} unclear")
            if pending:
                sample_bits.append(f"{pending} pending")
            sample_text = ", ".join(sample_bits)

            correct = int(s.get("correct") or 0)
            wrong = int(s.get("wrong") or 0)
            judged = correct + wrong
            rate = s.get("rate")
            ci = s.get("interval_95")
            if judged > 0 and rate is not None and ci and len(ci) == 2:
                rate_html = (
                    f"<strong>{float(rate):.1%}</strong> "
                    f"({wrong}/{judged}; 95% CI {float(ci[0]):.1%}&ndash;{float(ci[1]):.1%})"
                )
            else:
                rate_html = '<span class="muted">Not yet judged</span>'

            status = str((s.get("snapshot") or {}).get("status") or "current")
            badge_cls = "badge-ok" if status == "current" else "badge-warn"
            status_html = f'<span class="badge {badge_cls}">{_inert(status)}</span>'

            body_rows.append(
                f"<tr><td>{check_id}{seed_html}</td><td>{question}</td>"
                f"<td>{_inert(sample_text)}</td><td>{rate_html}</td><td>{status_html}</td></tr>"
            )
        parts.append(
            "<table><thead><tr><th>Check</th><th>Question</th><th>Sample</th>"
            "<th>Error rate (95% CI)</th><th>Status</th></tr></thead><tbody>"
            + "".join(body_rows)
            + "</tbody></table>"
        )
        if not include_superseded and superseded_count:
            parts.append(
                f'<p class="muted">{superseded_count} superseded sample(s) from earlier runs'
                " omitted.</p>"
            )
    else:
        if superseded_count:
            msg = (
                f"No current review samples ({superseded_count} superseded sample(s) from"
                " earlier runs)."
            )
        else:
            msg = "No review samples recorded yet."
        parts.append(f'<p class="muted">{_inert(msg)}</p>')

    if spot_checks:
        spot_items = "".join(
            f"<li>{_inert(str(sc.get('check_id', '')))}: "
            f"{int(sc.get('correct') or 0)} correct, "
            f"{int(sc.get('wrong') or 0)} wrong, "
            f"{int(sc.get('unclear') or 0)} unclear (not rated)</li>"
            for sc in spot_checks
        )
        parts.append(f'<p class="muted">Spot checks (not rated):</p><ul>{spot_items}</ul>')

    if review_url:
        href = _safe_href(review_url)
        parts.append(
            f'<p class="muted">Grade samples against the originals at '
            f'<a href="{href}">{_inert(review_url)}</a>.</p>'
        )

    return "".join(parts)
