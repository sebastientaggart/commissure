"""HTML parser: content root, dropped chrome, block structure, tables, decoding.

Each rule runs on its input and on a sibling it must leave alone.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from commissure.limits import LimitExceeded, Limits
from commissure.parse import DEFAULT_FOR, PARSERS
from commissure.parse.html import parse_html
from commissure.parse.step import judge_doc


def page(tmp_path: Path, body: str, *, head: str = "", name: str = "p.html",
         encoding: str = "utf-8", raw: bytes | None = None) -> Path:  # fmt: skip
    path = tmp_path / name
    doc = f"<!doctype html><html lang='en'><head>{head}</head><body>{body}</body></html>"
    path.write_bytes(raw if raw is not None else doc.encode(encoding))
    return path


def blocks(doc) -> list[tuple[str, str]]:
    return [(b.kind, doc.text[b.start : b.end]) for b in doc.blocks]


CHROME_PAGE = """
<header><div class="usa-banner">An official website of the United States government</div></header>
<nav><a href="/">Home</a> <a href="/policy">Policy</a></nav>
<main>
  <h1>Final Rule to Delay</h1>
  <p>Log Number: AGY-PI-24-07&nbsp;&nbsp;|&nbsp;&nbsp;Issuance Date: 11/06/2024</p>
  <script>var tracking = "ignore me";</script><style>p { color: red }</style>
  <h2>Instruction</h2>
  <p>On November 6, 2024, AGY <strong>published</strong> a final rule
     in the Federal Register.</p>
  <ul><li>First point</li><li>Second point<ul><li>Nested point</li></ul></li></ul>
  <p>U.S. Department<br>of Health and Human Services</p>
  <div hidden>Hidden text</div><span aria-hidden="true">Icon text</span>
  <pre>  keep   spacing
line two</pre>
  <aside>Related links</aside>
</main>
<footer>Footer &copy; HHS</footer>
"""


def test_main_is_the_content_and_chrome_is_dropped_and_counted(tmp_path):
    doc = parse_html(page(tmp_path, CHROME_PAGE, head="<title>PI-24-07 | Site</title>"))
    assert doc.metadata["content_root"] == "main"
    assert doc.metadata["title"] == "PI-24-07 | Site" and doc.metadata["lang"] == "en"
    dropped = doc.metadata["dropped"]
    assert (dropped["script"], dropped["style"], dropped["aside"], dropped["hidden"]) == (
        1,
        1,
        1,
        2,
    )
    for gone in ("official website", "Home", "ignore me", "color: red", "Hidden text",
                 "Icon text", "Related links", "Footer"):  # fmt: skip
        assert gone not in doc.text, gone
    assert blocks(doc) == [
        ("heading", "Final Rule to Delay"),
        ("paragraph", "Log Number: AGY-PI-24-07 | Issuance Date: 11/06/2024"),
        ("heading", "Instruction"),
        ("paragraph", "On November 6, 2024, AGY published a final rule in the Federal Register."),
        ("paragraph", "First point"),
        ("paragraph", "Second point"),
        ("paragraph", "Nested point"),
        ("paragraph", "U.S. Department\nof Health and Human Services"),
        ("paragraph", "  keep   spacing\nline two"),
    ]
    by_text = {doc.text[b.start : b.end]: b for b in doc.blocks}
    assert by_text["Instruction"].heading_path == ["Final Rule to Delay"]
    assert by_text["Nested point"].heading_path == ["Final Rule to Delay", "Instruction"]
    assert judge_doc(doc).outcome == "valid"


def test_without_main_a_single_article_is_the_root_and_otherwise_body_is_flagged(tmp_path):
    body = "<header>Site</header><article><header><h1>Kept</h1></header><p>Text</p></article>"
    one = parse_html(page(tmp_path, body, name="a.html"))
    assert one.metadata["content_root"] == "article"
    assert blocks(one) == [("heading", "Kept"), ("paragraph", "Text")]  # its own header stays
    assert judge_doc(one).outcome == "valid"

    two = parse_html(page(tmp_path, "<header>Site banner</header><article><p>One</p></article>"
                                    "<article><p>Two</p></article><footer>Foot</footer>",
                          name="b.html"))  # fmt: skip
    assert two.metadata["content_root"] == "body"
    assert [i["code"] for i in two.issues] == ["content_root_body"]
    assert "Site banner" not in two.text and "Foot" not in two.text  # body chrome dropped
    assert blocks(two) == [("paragraph", "One"), ("paragraph", "Two")]
    env = judge_doc(two)
    assert (env.outcome, env.reason_code) == ("warning", "content_root_body")


def test_unclosed_paragraphs_list_items_and_cells_close_the_way_browsers_close_them(tmp_path):
    doc = parse_html(page(tmp_path, "<main><p>one<p>two<div>three</div><ul><li>a<li>b</ul>"
                                    "<table><tr><td>x<td>y<tr><td>z</table></main>"))  # fmt: skip
    assert blocks(doc)[:5] == [("paragraph", "one"), ("paragraph", "two"), ("paragraph", "three"),
                               ("paragraph", "a"), ("paragraph", "b")]  # fmt: skip
    assert doc.tables[0]["rows"] == [["x", "y"], ["z", None]]


def test_tables_are_rectangular_tab_separated_and_keep_nested_tables_in_their_cell(tmp_path):
    doc = parse_html(
        page(
            tmp_path,
            """<main><h2>Costs</h2><table>
      <thead><tr><th colspan="2">Program</th><th>Cost</th></tr></thead>
      <tbody><tr><td>Program A</td><td>Preschool</td><td>$1&nbsp;000</td></tr>
      <tr><td>Program B</td><td><table><tr><td>inner</td></tr></table></td><td>2</td></tr></tbody>
    </table></main>""",
        )
    )
    [table] = doc.tables
    assert table["rows"] == [["Program", None, "Cost"], ["Program A", "Preschool", "$1 000"],
                             ["Program B", "inner", "2"]]  # fmt: skip
    assert table["heading_path"] == ["Costs"]
    [tb] = [b for b in doc.blocks if b.kind == "table"]
    assert (
        doc.text[tb.start : tb.end]
        == "Program\t\tCost\nProgram A\tPreschool\t$1 000\nProgram B\tinner\t2"
    )


def test_table_limits_are_enforced(tmp_path):
    rows = "".join(f"<tr><td>{i}</td></tr>" for i in range(5))
    path = page(tmp_path, f"<main><table>{rows}</table></main>")
    with pytest.raises(LimitExceeded) as err:
        parse_html(path, Limits(max_table_rows=4))
    assert err.value.code == "too_many_rows"
    assert len(parse_html(path, Limits(max_table_rows=5)).tables[0]["rows"]) == 5


def test_decoding_follows_bom_then_declared_charset_then_utf8_and_flags_a_fallback(tmp_path):
    head = '<meta charset="windows-1252">'
    declared = page(
        tmp_path, "<main><p>café — “quoted”</p></main>", head=head, encoding="cp1252", name="d.html"
    )
    doc = parse_html(declared)
    assert doc.metadata["encoding"] == "cp1252" and "café — “quoted”" in doc.text
    assert doc.issues == []

    undeclared = page(tmp_path, "<main><p>café</p></main>", encoding="cp1252", name="u.html")
    doc = parse_html(undeclared)
    assert doc.metadata["encoding"] == "cp1252" and "café" in doc.text
    assert [i["code"] for i in doc.issues] == ["encoding_fallback"]

    utf8 = page(tmp_path, "<main><p>café</p></main>", name="e.html")
    assert parse_html(utf8).issues == [] and "café" in parse_html(utf8).text

    bom = tmp_path / "bom.html"
    bom.write_bytes(b"\xef\xbb\xbf<main><p>caf\xc3\xa9</p></main>")
    assert parse_html(bom).text == "café"


def test_a_page_with_no_content_has_no_readable_text(tmp_path):
    doc = parse_html(page(tmp_path, "<nav>Only navigation</nav><main><script>x()</script></main>"))
    assert doc.text == ""
    assert judge_doc(doc).outcome == "quarantined"


def test_html_and_htm_parse_by_default():
    assert DEFAULT_FOR[".html"] == DEFAULT_FOR[".htm"] == "html"
    assert PARSERS["html"].extensions == {".html", ".htm"}


def test_source_line_breaks_are_spaces_in_containers_and_in_paragraphs(tmp_path):
    doc = parse_html(page(tmp_path, "<main><div>Text directly\n   in a container</div>"
                                    "<p>A paragraph\n    over two lines</p></main>"))  # fmt: skip
    assert blocks(doc) == [
        ("paragraph", "Text directly in a container"),
        ("paragraph", "A paragraph over two lines"),
    ]


def test_markup_nested_thousands_deep_is_read_like_any_other(tmp_path):
    """Elements that are never closed nest without end; reading must not depend on depth."""
    depth = 3000  # well past the interpreter's recursion limit
    body = (
        "<main>"
        + "".join(f"<font><p>Paragraph {i}.</p>" for i in range(depth))
        + "<h2>" + "<b>" * depth + "Deep heading" + "</b>" * depth + "</h2>"
        + "<div>" * depth + "Deep block." + "</div>" * depth
        + "</main>"
    )  # fmt: skip
    doc = parse_html(page(tmp_path, body))
    assert blocks(doc) == [
        *(("paragraph", f"Paragraph {i}.") for i in range(depth)),
        ("heading", "Deep heading"),
        ("paragraph", "Deep block."),
    ]
    assert doc.blocks[-1].heading_path == ["Deep heading"]


def test_html_colspan_limit_and_non_ascii_digit(tmp_path):
    from commissure.limits import LimitExceeded, Limits

    huge = tmp_path / "huge.html"
    huge.write_text("<main><table><tr><td colspan='100000000'>x</td></tr></table></main>")
    with pytest.raises(LimitExceeded) as exc:
        parse_html(huge, Limits(max_table_cells=50))
    assert exc.value.code == "too_many_cells"

    sup = tmp_path / "sup.html"
    sup.write_text("<main><table><tr><td colspan='²'>x</td></tr></table></main>")
    assert parse_html(sup).tables[0]["rows"] == [["x"]]


@pytest.mark.parametrize(
    "raw, expected_enc",
    [
        (b"\xff\xfe\x00\x00" + "<main><p>café</p></main>".encode("utf-32-le"), "utf-32-le"),
        (b"\x00\x00\xfe\xff" + "<main><p>café</p></main>".encode("utf-32-be"), "utf-32-be"),
        (b"\xff\xfe" + "<main><p>café</p></main>".encode("utf-16-le"), "utf-16-le"),
        (b"\xfe\xff" + "<main><p>café</p></main>".encode("utf-16-be"), "utf-16-be"),
    ],
)
def test_decoding_handles_utf32_and_utf16_boms(tmp_path, raw, expected_enc):
    path = tmp_path / f"{expected_enc}.html"
    path.write_bytes(raw)
    doc = parse_html(path)
    assert doc.text == "café"
    assert doc.metadata["encoding"] == expected_enc
    assert (
        doc.metadata["replacement_chars"],
        doc.metadata["control_chars"],
        doc.metadata["nul_chars"],
    ) == (0, 0, 0)
    assert judge_doc(doc).outcome == "valid"
    assert "commissure.probe.decoding" in PARSERS["html"].modules
    assert "commissure.probe.decoding" in PARSERS["text"].modules


def test_corrupt_bom_and_undefined_cp1252_bytes_warn(tmp_path):
    # Corrupt UTF-8 byte after UTF-8 BOM: replaced with U+FFFD and warned, not silent valid.
    bom_bad = tmp_path / "bom_bad.html"
    bom_bad.write_bytes(b"\xef\xbb\xbf<main><p>hello \xff world</p></main>")
    doc = parse_html(bom_bad)
    assert doc.text == "hello \ufffd world"
    assert doc.metadata["encoding"] == "utf-8"
    assert doc.metadata["replacement_chars"] == 1
    env = judge_doc(doc)
    assert (env.outcome, env.reason_code) == ("warning", "replacement_chars")
    assert env.diagnostics[0].detail["count"] == 1

    # Clean UTF-8 BOM sibling stays valid with zero replacement_chars.
    bom_ok = tmp_path / "bom_ok.html"
    bom_ok.write_bytes(b"\xef\xbb\xbf<main><p>hello world</p></main>")
    ok_doc = parse_html(bom_ok)
    assert ok_doc.metadata["replacement_chars"] == 0
    assert judge_doc(ok_doc).outcome == "valid"

    # Undefined Windows-1252 byte (0x81) under undeclared fallback emits both warnings.
    cp_bad = tmp_path / "cp_bad.html"
    cp_bad.write_bytes(b"<main><p>caf\xe9 \x81 end</p></main>")
    doc2 = parse_html(cp_bad)
    assert doc2.text == "café \ufffd end"
    assert doc2.metadata["encoding"] == "cp1252"
    assert doc2.metadata["replacement_chars"] == 1
    env2 = judge_doc(doc2)
    assert (env2.outcome, env2.reason_code) == ("warning", "encoding_fallback,replacement_chars")

    # Same undefined byte under declared windows-1252 charset also surfaces replacement_chars.
    cp_declared = tmp_path / "cp_declared.html"
    cp_declared.write_bytes(b'<meta charset="windows-1252"><main><p>caf\xe9 \x81 end</p></main>')
    doc3 = parse_html(cp_declared)
    assert doc3.text == "café \ufffd end"
    assert doc3.metadata["replacement_chars"] == 1
    assert (judge_doc(doc3).outcome, judge_doc(doc3).reason_code) == (
        "warning",
        "encoding_fallback,replacement_chars",
    )

    # Clean cp1252 fallback sibling emits only encoding_fallback.
    cp_clean = tmp_path / "cp_clean.html"
    cp_clean.write_bytes(b"<main><p>caf\xe9</p></main>")
    doc4 = parse_html(cp_clean)
    assert doc4.metadata["replacement_chars"] == 0
    assert (judge_doc(doc4).outcome, judge_doc(doc4).reason_code) == (
        "warning",
        "encoding_fallback",
    )


def test_replacement_and_control_char_diagnostics_on_extracted_text(tmp_path):
    # Literal U+FFFD in valid UTF-8 warns with replacement_chars.
    fffd = page(tmp_path, "<main><p>alpha \ufffd beta \ufffd</p></main>", name="fffd.html")
    fffd_doc = parse_html(fffd)
    assert fffd_doc.metadata["replacement_chars"] == 2
    assert (judge_doc(fffd_doc).outcome, judge_doc(fffd_doc).reason_code) == (
        "warning",
        "replacement_chars",
    )

    # Non-whitespace C0 (\x07), NUL (\x00), and C1 (\u0085) controls warn with control_chars.
    ctrl = page(
        tmp_path,
        "<main><p>ok\x07bell\x00nul\u0085nel</p></main>",
        name="ctrl.html",
    )
    ctrl_doc = parse_html(ctrl)
    assert (ctrl_doc.metadata["control_chars"], ctrl_doc.metadata["nul_chars"]) == (3, 1)
    env = judge_doc(ctrl_doc)
    assert (env.outcome, env.reason_code) == ("warning", "control_chars")
    assert env.diagnostics[0].detail["count"] == 3
    assert env.diagnostics[0].detail["nul_chars"] == 1

    # Form feed (\f) inside <pre> is allowed without a control_chars warning.
    ff = page(tmp_path, "<main><pre>Page one.\n\x0cPage two.</pre></main>", name="ff.html")
    ff_doc = parse_html(ff)
    assert "\x0c" in ff_doc.text
    assert (ff_doc.metadata["control_chars"], ff_doc.metadata["nul_chars"]) == (0, 0)
    assert judge_doc(ff_doc).outcome == "valid"

    # Replacement and control characters confined to dropped chrome do not warn on extracted text.
    chrome_only = page(
        tmp_path,
        "<nav>bad\x07\x00\ufffd</nav><main><script>var s='\x07\ufffd';</script><p>Clean</p></main>",
        name="chrome_only.html",
    )
    chrome_doc = parse_html(chrome_only)
    assert chrome_doc.text == "Clean"
    assert (
        chrome_doc.metadata["replacement_chars"],
        chrome_doc.metadata["control_chars"],
        chrome_doc.metadata["nul_chars"],
    ) == (0, 0, 0)
    assert judge_doc(chrome_doc).outcome == "valid"
