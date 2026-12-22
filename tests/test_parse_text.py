"""Plain-text (`.txt` and `.md`) parser and probe behaviour."""

from __future__ import annotations

import json
import textwrap

import pytest

from commissure.limits import LimitExceeded, Limits
from commissure.locate import Legibility, legibility, locate_offset
from commissure.parse import DEFAULT_FOR, PARSERS
from commissure.parse.step import execute_parse_local, judge_doc
from commissure.parse.text import parse_text
from commissure.probe import INSPECTED
from commissure.probe.text import decode_text, probe_text
from commissure.review_page import INLINE_TYPES
from commissure.search import search
from commissure.serve import InterfaceApp
from commissure.workspace import open_workspace, utc_now


def test_txt_and_md_parse_probe_and_review_inline_by_default():
    assert DEFAULT_FOR[".txt"] == DEFAULT_FOR[".md"] == "text"
    assert PARSERS["text"].extensions == {".txt", ".md"}
    assert INSPECTED[".txt"] == INSPECTED[".md"] == "text"
    assert INLINE_TYPES[".txt"] == INLINE_TYPES[".md"] == "text/plain; charset=utf-8"
    assert "python=" in PARSERS["text"].version and ";src=" in PARSERS["text"].version


@pytest.mark.parametrize(
    "raw, expected_text, expected_enc, expected_bom, expected_fallback",
    [
        ("café — plain".encode(), "café — plain", "utf-8", False, False),
        ("café".encode("utf-8-sig"), "café", "utf-8", True, False),
        ("café".encode("utf-16"), "café", "utf-16-le", True, False),
        (b"\xfe\xff" + "café".encode("utf-16-be"), "café", "utf-16-be", True, False),
        (b"\xff\xfe\x00\x00" + "café".encode("utf-32-le"), "café", "utf-32-le", True, False),
        (b"\x00\x00\xfe\xff" + "café".encode("utf-32-be"), "café", "utf-32-be", True, False),
        (
            "café — \u201cquoted\u201d".encode("cp1252"),
            "café — \u201cquoted\u201d",
            "cp1252",
            False,
            True,
        ),
    ],
)
def test_decoding_order_bom_utf8_and_cp1252_fallback(
    tmp_path, raw, expected_text, expected_enc, expected_bom, expected_fallback
):
    decoded = decode_text(raw)
    assert decoded.text == expected_text
    assert decoded.encoding == expected_enc
    assert decoded.bom is expected_bom
    assert decoded.fell_back is expected_fallback

    path = tmp_path / "sample.txt"
    path.write_bytes(raw)
    doc = parse_text(path)
    assert doc.text == expected_text
    assert doc.metadata["encoding"] == expected_enc
    assert doc.metadata["bom"] is expected_bom
    env = judge_doc(doc)
    if expected_fallback:
        assert (env.outcome, env.reason_code) == ("warning", "encoding_fallback")
    else:
        assert env.outcome == "valid"
        assert doc.issues == []


def test_corrupt_bom_and_undefined_cp1252_bytes_warn_instead_of_silent_replace(tmp_path):
    # Corrupt UTF-8 byte after UTF-8 BOM: replaced with U+FFFD and flagged.
    bom_bad = tmp_path / "bom_bad.txt"
    bom_bad.write_bytes(b"\xef\xbb\xbfhello \xff world\n")
    doc = parse_text(bom_bad)
    assert doc.text == "hello \ufffd world\n"
    assert doc.metadata["encoding"] == "utf-8" and doc.metadata["bom"] is True
    assert doc.metadata["replacement_chars"] == 1
    env = judge_doc(doc)
    assert (env.outcome, env.reason_code) == ("warning", "replacement_chars")

    # Undefined Windows-1252 byte (0x81) during cp1252 fallback emits both warnings.
    cp_bad = tmp_path / "cp_bad.txt"
    cp_bad.write_bytes(b"caf\xe9 \x81 end\n")
    doc2 = parse_text(cp_bad)
    assert doc2.text == "café \ufffd end\n"
    assert doc2.metadata["encoding"] == "cp1252"
    assert doc2.metadata["replacement_chars"] == 1
    env2 = judge_doc(doc2)
    assert (env2.outcome, env2.reason_code) == ("warning", "encoding_fallback,replacement_chars")


def test_verbatim_text_preserves_crlf_and_whitespace_with_single_document_block(tmp_path):
    raw_text = "  leading  spaces\tkept\r\nsecond line\nthird\rfourth\r\n"
    path = tmp_path / "exact.txt"
    path.write_bytes(raw_text.encode("utf-8"))

    doc = parse_text(path)
    assert doc.text == raw_text
    assert len(doc.blocks) == 1
    blk = doc.blocks[0]
    assert (blk.kind, blk.start, blk.end, blk.page) == ("document", 0, len(raw_text), None)
    assert doc.tables == []
    assert doc.metadata["line_endings"] == {"crlf": 2, "lf": 1, "cr": 1}
    assert doc.metadata["lines"] == 4
    assert judge_doc(doc).outcome == "valid"

    structure = doc.structure()
    loc = locate_offset(doc.text, structure, raw_text.index("second"))
    assert loc is not None
    assert (loc.kind, loc.page, loc.sheet, loc.heading_path, loc.via_ocr, loc.confidence) == (
        "document",
        None,
        None,
        None,
        False,
        None,
    )
    assert legibility(structure) == Legibility(None, 0, 0, None)


def test_empty_and_whitespace_only_files_are_quarantined_and_flagged(tmp_path):
    for name, raw in (("empty.txt", b""), ("spaces.txt", b"   \t\r\n  ")):
        path = tmp_path / name
        path.write_bytes(raw)
        doc = parse_text(path)
        assert doc.text == ""
        env = judge_doc(doc)
        assert (env.outcome, env.reason_code) == ("quarantined", "no_readable_text")
        probed = probe_text(path)
        assert "no_content" in probed["flags"]


def test_replacement_and_control_chars_diagnostics_and_form_feed_allowance(tmp_path):
    # Form feed (`\f`, standard `pdftotext` page break) is allowed without warning
    # and does not inflate line counts relative to `line_endings`.
    ff = tmp_path / "pdftotext.txt"
    ff.write_bytes(b"Page one.\n\x0cPage two.\n")
    ff_doc = parse_text(ff)
    assert ff_doc.text == "Page one.\n\x0cPage two.\n"
    assert ff_doc.metadata["control_chars"] == 0
    assert ff_doc.metadata["lines"] == 2
    assert judge_doc(ff_doc).outcome == "valid"
    assert probe_text(ff)["flags"] == []
    assert probe_text(ff)["lines"] == 2

    # Literal U+FFFD in valid UTF-8 warns with replacement_chars.
    fffd = tmp_path / "mangled.txt"
    fffd.write_text("alpha \ufffd beta \ufffd\n", encoding="utf-8")
    fffd_doc = parse_text(fffd)
    assert judge_doc(fffd_doc).outcome == "warning"
    assert judge_doc(fffd_doc).reason_code == "replacement_chars"
    assert fffd_doc.metadata["replacement_chars"] == 2
    assert "replacement_chars" in probe_text(fffd)["flags"]

    # Non-whitespace C0 control and NUL warn with control_chars and flag both in probe.
    ctrl = tmp_path / "binary_like.txt"
    ctrl.write_bytes(b"ok\x07bell\x00nul\n")
    ctrl_doc = parse_text(ctrl)
    env = judge_doc(ctrl_doc)
    assert (env.outcome, env.reason_code) == ("warning", "control_chars")
    assert (ctrl_doc.metadata["control_chars"], ctrl_doc.metadata["nul_chars"]) == (2, 1)
    probed = probe_text(ctrl)
    assert (probed["control_chars"], probed["nul_chars"]) == (2, 1)
    assert {"control_chars", "nul_bytes"} <= set(probed["flags"])


def test_probe_cli_json_and_human_output_for_txt_and_md(cli, tmp_path):
    src = tmp_path / "texts"
    src.mkdir()
    (src / "clean.md").write_bytes(b"# Title\r\nLine two.\r\n")
    (src / "mixed.txt").write_bytes(b"a\r\nb\nc\x00\x81")

    res_json = cli("probe", str(src), "--json")
    assert res_json.exit_code == 0, res_json.output
    data = json.loads(res_json.stdout)
    assert data["summary"]["inspected"] == 2
    assert data["summary"]["not_inspected"] == 0
    by_loc = {f["locator"]: f for f in data["files"]}

    clean = by_loc["clean.md"]["text"]
    assert clean["size_bytes"] == 20
    assert clean["encoding"] == "utf-8" and clean["bom"] is False
    assert clean["line_endings"] == {"crlf": 2, "lf": 0, "cr": 0}
    assert clean["flags"] == []

    mixed = by_loc["mixed.txt"]["text"]
    assert mixed["encoding"] == "cp1252"
    assert mixed["line_endings"] == {"crlf": 1, "lf": 1, "cr": 0}
    assert (mixed["replacement_chars"], mixed["control_chars"], mixed["nul_chars"]) == (1, 1, 1)
    assert mixed["flags"] == [
        "encoding_fallback",
        "mixed_line_endings",
        "replacement_chars",
        "control_chars",
        "nul_bytes",
    ]

    res_human = cli("probe", str(src))
    assert res_human.exit_code == 0
    assert "clean.md" in res_human.stdout
    assert "crlf=2" in res_human.stdout
    assert "U+FFFD=1" in res_human.stdout
    assert "NUL=1" in res_human.stdout
    assert "mixed_line_endings" in res_human.stdout


def test_text_limits_enforced(tmp_path):
    path = tmp_path / "big.txt"
    path.write_bytes(b"x" * 200)
    with pytest.raises(LimitExceeded) as err:
        probe_text(path, limits=Limits(max_file_bytes=100))
    assert err.value.code == "file_too_large"
    with pytest.raises(LimitExceeded) as err2:
        parse_text(path, limits=Limits(max_file_bytes=100))
    assert err2.value.code == "file_too_large"
    env = execute_parse_local("text", path, Limits(max_extracted_bytes=100))
    assert (env.outcome, env.reason_code) == ("quarantined", "extracted_output_too_large")


def test_end_to_end_repro_evidence_span_search_and_review(cli, ws_root, tmp_path):
    """Issue #28 synthetic repro end to end: ingest, parse, Evidence.span, search, /review."""
    src = tmp_path / "intake" / "batch"
    src.mkdir(parents=True)
    raw_txt = b"Participants receive $20 per visit.\r\nSecond line.\r\n"
    raw_md = b"# Stipend\r\nParticipants receive $35 per visit.\r\n"
    (src / "a.txt").write_bytes(raw_txt)
    (src / "b.md").write_bytes(raw_md)

    code, _ = cli.ingest(ws_root, src)
    assert code == 0

    parsed = cli("run", "--step", "parse", "--workspace", str(ws_root), "--json")
    assert parsed.exit_code == 0, parsed.output
    parse_report = json.loads(parsed.stdout)
    assert (parse_report["status"], parse_report["valid"], parse_report["skipped"]) == (
        "succeeded",
        2,
        0,
    )

    recipe = tmp_path / "recipe"
    recipe.mkdir()
    (recipe / "recipe.py").write_text(
        textwrap.dedent(
            """
            import re
            from pydantic import BaseModel, ConfigDict
            from commissure.api import Check, Evidence, Interface, Stage

            AMOUNT = re.compile(r"\\$\\d+")

            class Stipend(BaseModel):
                model_config = ConfigDict(extra="forbid")
                amount: str
                evidence: Evidence

            def extract(ctx, item):
                m = AMOUNT.search(item.text or "")
                assert m is not None
                return Stipend(
                    amount=m.group(0),
                    evidence=Evidence.span(item, m.start(), m.end(), kind="stipend"),
                )

            STAGES = [
                Stage(
                    "extract",
                    extract,
                    schema=Stipend,
                    text="default",
                    checks=(Check("/evidence", "Does this state the stipend?"),),
                )
            ]
            INTERFACE = Interface(title="Test", render=lambda view: "<p>ok</p>")
            """
        ),
        encoding="utf-8",
    )

    ext = cli(
        "run",
        "--step",
        "extract",
        "--workspace",
        str(ws_root),
        "--recipe",
        str(recipe),
        "--json",
    )
    assert ext.exit_code == 0, ext.output
    assert json.loads(ext.stdout)["valid"] == 2

    ws = open_workspace(ws_root)
    try:
        texts = {
            r["locator"]: r["text"]
            for r in ws.conn.execute("SELECT locator, text FROM current_text")
        }
        assert texts == {"a.txt": raw_txt.decode("utf-8"), "b.md": raw_md.decode("utf-8")}

        ev = {
            r["locator"]: dict(r)
            for r in ws.conn.execute(
                "SELECT locator, span_start, span_end, span_text, page, via_ocr"
                " FROM evidence_review ORDER BY locator"
            )
        }
        assert ev["a.txt"]["span_text"] == "$20"
        assert (
            ev["a.txt"]["span_start"],
            ev["a.txt"]["span_end"],
            ev["a.txt"]["page"],
            ev["a.txt"]["via_ocr"],
        ) == (21, 24, None, 0)
        assert ev["b.md"]["span_text"] == "$35"
        assert ev["b.md"]["span_start"] == raw_md.decode("utf-8").index("$35")

        hits = search(ws.conn, "Participants receive", phrase=True)
        assert {h.locator for h in hits} == {"a.txt", "b.md"}
        assert all(h.parser == "text" and h.page is None for h in hits)

        versions = {
            r["locator"]: r["item_version_id"]
            for r in ws.conn.execute("SELECT locator, item_version_id FROM current_items")
        }
    finally:
        ws.close()

    # `/review/original/<version>` serves both `.txt` and `.md` inline under CSP sandbox.
    ui = InterfaceApp(ws_root, recipe)
    try:
        for loc, raw in (("a.txt", raw_txt), ("b.md", raw_md)):
            resp = ui._review._original(versions[loc])
            assert resp.status == 200
            assert resp.headers["Content-Type"] == "text/plain; charset=utf-8"
            assert resp.headers["Content-Disposition"].startswith("inline;")
            assert resp.headers["Content-Security-Policy"] == "sandbox"
            assert resp.file is not None and resp.file.read_bytes() == raw
    finally:
        ui.shutdown()


def test_previously_skipped_txt_parses_without_reparsing_other_formats(cli, ws_root, tmp_path):
    """Upgrading a workspace where `.txt` was previously skipped parses `.txt` cleanly
    without re-parsing already-parsed siblings."""
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.json").write_text('{"k": "v"}', encoding="utf-8")
    (src / "b.txt").write_text("hello plain text\n", encoding="utf-8")

    assert cli.ingest(ws_root, src)[0] == 0
    res_json = cli("run", "--step", "parse", "--parser", "json", "--workspace", str(ws_root))
    assert res_json.exit_code == 0

    ws = open_workspace(ws_root)
    try:
        json_text_id = ws.conn.execute("SELECT id FROM extracted_text").fetchone()[0]
        row = ws.conn.execute(
            "SELECT item_id, item_version_id, bytes_hash FROM current_items WHERE locator = 'b.txt'"
        ).fetchone()
        run_id = ws.conn.execute("SELECT max(id) FROM runs").fetchone()[0]
        # Record a historical pre-upgrade skip outcome for b.txt under stage='parse'.
        ws.conn.execute(
            "INSERT INTO outcomes (run_id, stage, subject_kind, subject_key, item_version_id,"
            " input_fp, stage_fp, params, outcome, reason_code, diagnostics, created_at)"
            " VALUES (?, 'parse', 'item', ?, ?, ?, '', '{}', 'skipped', 'no_parser',"
            ' \'[{"code":"no_parser","detail":{"extension":".txt"}}]\', ?)',
            (
                run_id,
                f"item:{row['item_id']}",
                row["item_version_id"],
                row["bytes_hash"],
                utc_now(),
            ),
        )
        ws.conn.commit()
    finally:
        ws.close()

    res = cli("run", "--step", "parse", "--workspace", str(ws_root), "--json")
    assert res.exit_code == 0, res.output
    rep = json.loads(res.stdout)
    assert (rep["status"], rep["valid"], rep["unchanged"]) == ("succeeded", 1, 1)

    ws = open_workspace(ws_root)
    try:
        rows = [
            dict(r)
            for r in ws.conn.execute(
                "SELECT extracted_text_id, locator, parser FROM current_text ORDER BY locator"
            )
        ]
        assert rows[0]["locator"] == "a.json" and rows[0]["extracted_text_id"] == json_text_id
        assert rows[1]["locator"] == "b.txt" and rows[1]["parser"] == "text"
    finally:
        ws.close()
