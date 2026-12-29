"""`commissure.testing`: public test fixtures and `Pipeline` helper for solution tests."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from types import MappingProxyType

from commissure.scaffold import scaffold_solution
from commissure.testing import Pipeline
from commissure.workspace import open_workspace

DEMO = Path(__file__).parent / "recipes" / "demo"


def test_example_solution_runs_with_pipeline_and_records_match_cli(tmp_path):
    sol = tmp_path / "example"
    scaffold_solution(sol, kind="example")

    run = Pipeline(tmp_path / "ws", sol / "recipe")
    ing = run.ingest(sol / "intake" / "comments", role="comment")
    assert ing.exit_code == 0 and ing["exit_code"] == 0
    assert ing["added"] == 23

    # Originals in sol/intake/comments were copied into tmp_path/intake before ingest,
    # so the workspace's stored source points at the staged copy, not the original folder.
    ws = open_workspace(run.workspace)
    try:
        stored_uris = [r["uri"] for r in ws.conn.execute("SELECT uri FROM sources")]
    finally:
        ws.close()
    assert all(
        not Path(uri).is_absolute() or not Path(uri).is_relative_to(sol / "intake")
        for uri in stored_uris
    )

    reports = run.steps("parse", "extract", "tally")
    assert [r.exit_code for r in reports.values()] == [0, 0, 0]

    # .records("tally") returns the exact payload the CLI wrote into current_records.
    tally_records = run.records("tally")
    assert list(tally_records) == ["run"]
    tally_rec = tally_records["run"]
    assert tally_rec.outcome == "valid" and tally_rec["outcome"] == "valid"
    assert tally_rec.reason is None and tally_rec.codes == []

    ws = open_workspace(run.workspace)
    try:
        raw_tally = json.loads(
            ws.conn.execute(
                "SELECT payload FROM current_records WHERE stage = 'recipe.tally'"
            ).fetchone()[0]
        )
    finally:
        ws.close()
    assert tally_rec.payload == tally_rec["payload"] == raw_tally
    assert (
        raw_tally["comments"],
        raw_tally["support"],
        raw_tally["oppose"],
        raw_tally["no_position"],
    ) == (21, 12, 8, 1)

    # .records("extract") reports valid, warning, quarantined, and the scan skipped at parse.
    extract_records = run.records("extract")
    assert len(extract_records) == 23

    # warning: c09.html has no position phrase
    c09 = extract_records["c09.html"]
    assert c09.outcome == "warning"
    assert c09.reason == "no_position_phrase"
    assert c09.codes == ["no_position_phrase"]
    assert c09.payload is not None and c09.payload["position"] is None

    # quarantined: c10.html has both support and opposition
    c10 = extract_records["c10.html"]
    assert c10.outcome == "quarantined"
    assert c10.reason == "conflicting_position"
    assert c10.codes == ["conflicting_position"]
    assert c10.payload is None

    # skipped (not missing!): c23-scan.pdf was quarantined at parse
    scan = extract_records["c23-scan.pdf"]
    assert scan.outcome == "skipped"
    assert scan.reason == "no_text"
    assert scan.codes == ["no_text"]
    assert scan.payload is None

    # parse outcomes are readable through .records("parse") too
    parse_records = run.records("parse")
    assert parse_records["c23-scan.pdf"].outcome == "quarantined"
    assert "no_readable_text" in (parse_records["c23-scan.pdf"].reason or "")
    assert "unreadable_pages" in parse_records["c23-scan.pdf"].codes


def test_group_records_and_review_subcommands(tmp_path, monkeypatch):
    monkeypatch.delenv("COMMISSURE_REVIEWER", raising=False)  # .review() must supply it
    src = tmp_path / "src"
    src.mkdir()
    (src / "good.json").write_text(json.dumps({"name": "good", "amount": 10}), encoding="utf-8")
    (src / "great.json").write_text(json.dumps({"name": "great", "amount": 5}), encoding="utf-8")
    (src / "bad.json").write_text(json.dumps({"name": "bad", "amount": -3}), encoding="utf-8")

    run = Pipeline(tmp_path / "workspace", DEMO, reviewer="alice")
    assert run.ingest(src).exit_code == 0
    assert run.parse().exit_code == 0
    assert run.stage("extract").exit_code == 0
    assert run.stage("by_initial").exit_code == 0

    ext = run.records("extract")
    assert ext["bad.json"] == {
        "outcome": "quarantined",
        "reason": "negative_amount",
        "codes": ["negative_amount"],
        "payload": None,
    }
    groups = run.records("by_initial")
    assert list(groups) == ["g"]
    assert groups["g"].outcome == "valid"
    assert groups["g"].payload == {"key": "g", "count": 2, "total": 15, "excluded": []}

    # .review() attaches --recipe and --reviewer only on the subcommands that accept them.
    checks = run.review("checks")
    assert checks.exit_code == 0
    assert any(c["id"] == "extract:/amount" for c in checks["checks"])

    sample = run.review("sample", "--check", "extract:/amount", "--n", "1", "--seed", "42")
    assert sample.exit_code == 0 and sample["n"] == 1

    nxt = run.review("next")
    assert nxt.exit_code == 0
    inst_id = nxt["instance"]["instance_id"]

    rec = run.review("record", str(inst_id), "correct", "--note", "verified")
    assert rec.exit_code == 0 and rec["instance_id"] == inst_id

    spot = run.review(
        "spot", "--check", "extract:/name", "--subject", "good.json", "--pointer", "/name"
    )
    assert spot.exit_code == 0 and spot["instance"]["pointer"] == "/name"

    rep = run.review("report")
    assert rep.exit_code == 0
    assert rep["samples"][0]["correct"] == 1
    assert rep["samples"][0]["reviewer"] == "alice"
    assert rep["samples"][0]["snapshot"]["status"] == "current"

    # After a rerun the sample is superseded; carry brings the verdict to a new sample.
    assert run.stage("extract").exit_code == 0
    assert run.review("report")["samples"][0]["snapshot"]["status"] == "superseded"
    census = run.review("sample", "--check", "extract:/amount", "--n", "2", "--seed", "1")
    carried = run.review("carry", str(census["sample_id"]))
    assert carried.exit_code == 0, carried
    assert (carried["carried"], carried["conflicting"]) == (1, 0)


def test_failing_stage_exit_code_reaches_the_test(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "only_bad.json").write_text(json.dumps({"name": "bad", "amount": -10}), encoding="utf-8")

    run = Pipeline(tmp_path / "workspace", DEMO)
    assert run.ingest(src).exit_code == 0
    assert run.parse().exit_code == 0

    # All items quarantined fails the run with exit code 1; Pipeline returns it without raising.
    failed = run.stage("extract")
    assert failed.exit_code == 1 and failed["exit_code"] == 1
    assert failed["status"] == "failed"
    assert failed["quarantined"] == 1

    # Usage error (unknown stage) returns exit code 2 without raising.
    usage = run.stage("no_such_stage")
    assert usage.exit_code == 2 and usage["exit_code"] == 2
    assert "no stage" in usage.stderr


def test_commissure_run_pytest_fixture_is_registered(commissure_run, tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "item.json").write_text(json.dumps({"name": "ok", "amount": 7}), encoding="utf-8")

    commissure_run.recipe = DEMO
    assert commissure_run.workspace.parent == tmp_path
    assert commissure_run.load().name == "demo"
    assert commissure_run.ingest(src).exit_code == 0
    reports = commissure_run.steps("parse", "extract")
    assert [r.exit_code for r in reports.values()] == [0, 0]
    assert commissure_run.records("extract")["item.json"].payload == {"name": "ok", "amount": 7}


def test_importing_commissure_and_api_does_not_import_pytest():
    code = (
        "import sys, commissure, commissure.api; "
        "assert 'pytest' not in sys.modules, list(sys.modules); "
        "assert 'commissure.testing' not in sys.modules"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr


def test_pipeline_render_reads_interface_without_server_or_writes(tmp_path):
    import pytest

    from commissure.api import page_external_resource_count
    from commissure.recipes import RecipeError

    sol = tmp_path / "example"
    scaffold_solution(sol, kind="example")

    run = Pipeline(tmp_path / "ws", sol / "recipe")
    # Before any run: empty state renders without creating workspace/ or state.db.
    empty_html = run.render("/")
    assert "No results yet" in empty_html
    assert page_external_resource_count(empty_html) == 0
    assert not run.workspace.exists()

    # After running the pipeline: full served page renders in-process.
    assert run.ingest(sol / "intake" / "comments", role="comment").exit_code == 0
    for report in run.steps("parse", "extract", "tally").values():
        assert report.exit_code == 0, report
    html = run.render()
    assert "Proposal 7 comments" in html
    assert "I am in favor" in html
    assert "Comments by topic" in html
    assert "/review/html/" in html
    assert "#page=2" in html
    assert page_external_resource_count(html) == 0

    # Synthetic repro (#31): a renamed/broken payload field in interface.py fails pytest directly.
    iface = sol / "recipe" / "interface.py"
    iface.write_text(
        iface.read_text(encoding="utf-8").replace("t.comments", "t.nonexistent_field"),
        encoding="utf-8",
    )
    with pytest.raises(AttributeError, match="nonexistent_field"):
        run.render("/")

    # Recipe without INTERFACE raises RecipeError; bad paths fail clearly.
    no_ui = Pipeline(tmp_path / "ws2", DEMO)
    with pytest.raises(RecipeError, match="INTERFACE"):
        no_ui.render("/")
    with pytest.raises(ValueError, match="must start with '/'"):
        run.render("no-leading-slash")
    with pytest.raises(ValueError, match="relative path"):
        run.render("//evil.example/foo")


def test_pipeline_render_supports_query_and_enforces_external_resource_guard(tmp_path):
    import pytest

    sol = tmp_path / "sol"
    recipe_dir = sol / "recipe"
    recipe_dir.mkdir(parents=True)
    (recipe_dir / "recipe.py").write_text(
        """from __future__ import annotations

from html import escape
from pydantic import BaseModel, ConfigDict

from commissure.api import Interface, InterfaceView, Item, RunContext, Stage


class Row(BaseModel):
    model_config = ConfigDict(extra="forbid")
    locator: str


def read_row(ctx: RunContext, item: Item) -> Row:
    return Row(locator=item.locator)


def render_ui(view: InterfaceView) -> str:
    q = view.query.get("q", "")
    if q == "cdn":
        return '<script src="https://cdn.example.com/bad.js"></script>'
    hits = [h.locator for h in view.search(q)] if q else []
    return f'<p id="q">q={escape(q)} hits={",".join(hits)}</p>'


STAGES = [Stage("read_row", read_row, schema=Row, text="default")]
INTERFACE = Interface(title="Search UI", render=render_ui)
""",
        encoding="utf-8",
    )
    src = tmp_path / "src"
    src.mkdir()
    (src / "alpha.json").write_text(json.dumps({"body": "signal phrase"}), encoding="utf-8")

    run = Pipeline(tmp_path / "ws", recipe_dir)
    assert run.ingest(src).exit_code == 0
    assert run.steps("parse", "read_row")["read_row"].exit_code == 0

    page = run.render("/", query={"q": "signal phrase"})
    assert "q=signal phrase hits=alpha.json" in page

    # Query string in path merges with `query=`, with `query=` winning on duplicate keys.
    page2 = run.render("/?q=ignored", query={"q": "signal"})
    assert "q=signal hits=alpha.json" in page2

    # External CDN URL is refused (HTTP 500 -> RuntimeError) and 404 fails too.
    with pytest.raises(RuntimeError, match="external resource URL"):
        run.render("/", query={"q": "cdn"})
    with pytest.raises(RuntimeError, match="HTTP 404"):
        run.render("/does-not-exist")


def test_interface_actions_testable_with_public_surface_only(tmp_path):
    """Solution tests cover INTERFACE.actions with commissure.api + Pipeline, no serve internals."""
    import pytest

    from commissure.api import ActionContext, ActionError, page_external_resource_count

    sol = tmp_path / "sol"
    recipe_dir = sol / "recipe"
    recipe_dir.mkdir(parents=True)
    comments = sol / "intake" / "comments"
    comments.mkdir(parents=True)
    (comments / "c1.json").write_text(json.dumps({"body": "hello world"}), encoding="utf-8")

    (recipe_dir / "recipe.py").write_text(
        """from __future__ import annotations

from collections.abc import Mapping
from html import escape
from pydantic import BaseModel, ConfigDict

from commissure.api import (
    ActionContext,
    ActionError,
    Interface,
    InterfaceView,
    Item,
    RunContext,
    Stage,
)


class Row(BaseModel):
    model_config = ConfigDict(extra="forbid")
    locator: str


def extract(ctx: RunContext, item: Item) -> Row:
    return Row(locator=item.locator)


def render_ui(view: InterfaceView) -> str:
    rows = [rec.payload.locator for rec in view.records("extract")]
    items = "".join(f"<li>{escape(r)}</li>" for r in rows) or "<li>No rows yet</li>"
    return (
        f'<form method="post" action="/actions/ingest_folder">'
        f'<input type="hidden" name="csrf_token" value="{escape(view.csrf_token)}">'
        '<input name="batch" type="text">'
        '<button type="submit">Ingest</button>'
        f"</form><ul>{items}</ul>"
    )


def ingest_folder(ctx: ActionContext, form: Mapping[str, str]) -> str:
    batch = form.get("batch", "").strip()
    if not batch or "/" in batch or ".." in batch:
        raise ActionError("Enter a folder name inside intake/.")
    ing = ctx.ingest(ctx.solution_dir / "intake" / batch, role="corpus")
    if form.get("run_now"):
        ctx.run_pipeline()
    return f"Ingested intake/{batch} ({ing.added} added)."


STAGES = [Stage("extract", extract, schema=Row, text="default")]
INTERFACE = Interface(title="Demo", render=render_ui, actions={"ingest_folder": ingest_folder})
""",
        encoding="utf-8",
    )

    run = Pipeline(sol / "workspace", recipe_dir)
    empty_html = run.render("/")
    assert 'action="/actions/ingest_folder"' in empty_html
    assert re.search(r'name="csrf_token"\s+value="[^"]+"', empty_html)
    assert "No rows yet" in empty_html
    assert page_external_resource_count(empty_html) == 0
    assert not run.workspace.exists()

    recipe = run.load()
    assert recipe.interface is not None
    action = recipe.interface.actions["ingest_folder"]
    ctx = ActionContext(run.workspace, recipe)

    with pytest.raises(ActionError, match="Enter a folder name inside intake/."):
        action(ctx, MappingProxyType({"batch": "../outside"}))
    assert not run.workspace.exists()

    msg = action(ctx, MappingProxyType({"batch": "comments", "run_now": "1"}))
    assert msg == "Ingested intake/comments (1 added)."
    assert list(run.records("extract")) == ["c1.json"]
    assert run.records("extract")["c1.json"].payload == {"locator": "c1.json"}
    assert "<li>c1.json</li>" in run.render("/")
