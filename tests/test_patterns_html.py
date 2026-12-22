"""Tests for `commissure.patterns.html` (`quote_html`, `bar_list`, `review_summary_html`)."""

from __future__ import annotations

import pytest

from commissure.api import Evidence, count_external_resource_urls
from commissure.patterns import bar_list, quote_html, review_summary_html


def test_quote_html_handles_spans_pages_whole_items_links_ocr_and_escaping():
    span_ev = Evidence(
        kind="position",
        item_version_id=12,
        locator="letter.pdf",
        page=2,
        text="We support <Proposal 7> & url(https://cdn.example.com/a.css) @import",
        via_ocr=False,
    )
    plain = quote_html(span_ev)
    assert "&ldquo;" in plain and "&rdquo;" in plain
    assert "&lt;Proposal 7&gt;" in plain
    assert "<script>" not in plain
    assert "letter.pdf, page 2" in plain
    assert "badge-ocr" not in plain
    assert "<a href=" not in plain
    # Untrusted text containing CSS url(...) / @import must never trip the offline guard.
    assert count_external_resource_urls(plain) == 0

    linked = quote_html(span_ev, url="/review/original/12#page=2")
    assert '<a href="/review/original/12#page=2">letter.pdf, page 2</a>' in linked

    # Page-only and whole-item evidence have no quote text and emit no empty quotes.
    page_ev = Evidence(
        kind="scan", item_version_id=4, locator="scan.pdf", page=3, via_ocr=True, confidence=87.4
    )
    ocr_html = quote_html(page_ev)
    assert "&ldquo;" not in ocr_html
    assert "scan.pdf, page 3" in ocr_html
    assert '<span class="badge badge-ocr">OCR 87%</span>' in ocr_html
    assert "badge-ocr" not in quote_html(page_ev, show_ocr=False)

    ocr_no_conf = Evidence(kind="scan", item_version_id=5, locator="scan2.pdf", via_ocr=True)
    assert '<span class="badge badge-ocr">OCR</span>' in quote_html(ocr_no_conf)

    whole_ev = Evidence(kind="whole", item_version_id=9, locator=None)
    assert "item version 9" in quote_html(whole_ev)

    with pytest.raises(ValueError, match="URL scheme"):
        quote_html(span_ev, url="javascript:alert(1)")


def test_bar_list_scales_escapes_and_handles_empty_or_zero():
    html = bar_list([("Budget <1>", 20), ("Noise", 10, "10 (33%)"), ("Zero", 0)])
    assert '<ul class="chart-bars">' in html
    assert "Budget &lt;1&gt;" in html
    assert 'style="width: 100.0%"' in html
    assert 'style="width: 50.0%"' in html
    assert 'style="width: 0.0%"' in html
    assert '<span class="chart-bar-value">10 &#40;33%)</span>' in html
    assert count_external_resource_urls(html) == 0

    # Custom max_value caps width at 100%.
    capped = bar_list([("A", 5)], max_value=10)
    assert 'style="width: 50.0%"' in capped

    # All-zero values never divide by zero.
    zeros = bar_list([("A", 0), ("B", 0)])
    assert 'style="width: 0.0%"' in zeros

    # Empty state is honest and configurable.
    assert bar_list([]) == '<p class="muted">None</p>'
    assert bar_list([], empty="No topics") == '<p class="muted">No topics</p>'
    assert bar_list([], empty="") == ""

    with pytest.raises(ValueError, match="expected"):
        bar_list([("bad",)])  # type: ignore[list-item]
    with pytest.raises(ValueError, match="finite"):
        bar_list([("bad", float("nan"))])
    with pytest.raises(ValueError, match="finite"):
        bar_list([("ok", 1)], max_value=float("inf"))


def test_review_summary_html_rates_empty_superseded_and_spot_checks():
    empty_html = review_summary_html(
        {"samples": [], "spot_checks": [], "lines": []}, review_url="/review"
    )
    assert "No review samples recorded yet." in empty_html
    assert '<a href="/review">/review</a>' in empty_html

    report = {
        "samples": [
            {
                "id": 1,
                "check_id": "extract:/position_evidence",
                "question": "Does the quote state the position?",
                "seed": 7,
                "n": 20,
                "population": 100,
                "correct": 18,
                "wrong": 2,
                "unclear": 0,
                "pending": 0,
                "rate": 0.1,
                "interval_95": [0.028, 0.301],
                "snapshot": {"status": "current"},
            },
            {
                "id": 2,
                "check_id": "extract:/topics",
                "question": "Are topics accurate?",
                "seed": 9,
                "n": 10,
                "population": 10,
                "correct": 0,
                "wrong": 0,
                "unclear": 0,
                "pending": 10,
                "rate": None,
                "interval_95": None,
                "snapshot": {"status": "current"},
            },
            {
                "id": 3,
                "check_id": "extract:/position_evidence",
                "question": "Old sample",
                "seed": 1,
                "n": 5,
                "population": 50,
                "correct": 5,
                "wrong": 0,
                "unclear": 0,
                "pending": 0,
                "rate": 0.0,
                "interval_95": [0.0, 0.434],
                "snapshot": {"status": "superseded"},
            },
        ],
        "spot_checks": [
            {"check_id": "extract:/position_evidence", "correct": 3, "wrong": 1, "unclear": 0}
        ],
        "lines": [],
    }

    current_only = review_summary_html(report)
    assert "10.0%" in current_only
    assert "2/20" in current_only
    assert "2.8%&ndash;30.1%" in current_only
    assert "all 10, 10 pending" in current_only
    assert "Not yet judged" in current_only
    assert "Old sample" not in current_only
    assert "1 superseded sample(s) from earlier runs omitted." in current_only
    assert "Spot checks (not rated):" in current_only
    assert "3 correct, 1 wrong, 0 unclear (not rated)" in current_only
    assert count_external_resource_urls(current_only) == 0

    with_superseded = review_summary_html(report, include_superseded=True)
    assert "Old sample" in with_superseded
    assert "badge-warn" in with_superseded
    assert "superseded" in with_superseded

    # Only superseded samples exist: honest message when include_superseded=False.
    only_sup = review_summary_html({"samples": [report["samples"][2]], "spot_checks": []})
    assert "No current review samples" in only_sup
    assert "1 superseded" in only_sup

    # Untrusted seed strings are escaped, and unsafe review_url schemes are rejected.
    weird_seed = review_summary_html(
        {
            "samples": [{**report["samples"][0], "seed": "<script>x()</script>"}],
            "spot_checks": [],
        }
    )
    assert "<script>" not in weird_seed
    assert "&lt;script&gt;x&#40;)&lt;/script&gt;" in weird_seed
    with pytest.raises(ValueError, match="URL scheme"):
        review_summary_html({"samples": [], "spot_checks": []}, review_url="javascript:alert(1)")
