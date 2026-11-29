"""What will go stale and what a rerun does to review work, before it surprises anyone.

A copy of the demo recipe (so its files can be edited) over six JSON items, driven through
`commissure run`, `inspect`, and `review`. A comment-only edit to `extract.py` changes the
stage fingerprint (bytes, not behaviour), which is the 0.4.1 import-order incident in
miniature: `inspect` must say so before any run, name the file, and count the verdicts a
rerun supersedes; a rerun must say which samples it superseded; and `review carry` must
bring identical judged instances forward from the terminal.
"""

import json
import shutil
from pathlib import Path

import pytest

from commissure.recipes import load_recipe
from commissure.review import client_summary
from commissure.staleness import describe_change, manifest_diff
from commissure.workspace import MIGRATIONS, open_workspace

DEMO = Path(__file__).parent / "recipes" / "demo"
NAMES = ("alpha", "bravo", "charlie", "delta", "echo", "foxtrot")


@pytest.fixture
def recipe(tmp_path):
    folder = tmp_path / "demo"
    shutil.copytree(DEMO, folder, ignore=shutil.ignore_patterns("__pycache__"))
    return folder


@pytest.fixture
def src(tmp_path):
    folder = tmp_path / "src"
    folder.mkdir()
    for i, name in enumerate(NAMES, start=1):
        (folder / f"{name}.json").write_text(json.dumps({"name": name, "amount": i * 10}))
    return folder


@pytest.fixture
def extracted(cli, ws_root, src, recipe):
    assert cli.ingest(ws_root, src)[0] == 0
    assert cli("run", "--step", "parse", "--workspace", str(ws_root)).exit_code == 0
    extract(cli, ws_root, recipe)
    return ws_root


def extract(cli, ws_root, recipe, *flags):
    res = cli(
        "run", "--step", "extract", "--workspace", str(ws_root), "--recipe", str(recipe),
        *flags, "--json",
    )  # fmt: skip
    assert res.exit_code == 0, res.output
    return json.loads(res.stdout)


def review(cli, ws_root, recipe, *args):
    extra = ["--workspace", str(ws_root), "--json"]
    if args[0] in ("checks", "sample", "next", "report"):
        extra += ["--recipe", str(recipe)]
    if args[0] in ("sample", "record", "carry"):
        extra += ["--reviewer", "Pat Reviewer"]
    return cli("review", *args, *extra)


def ok(res):
    assert res.exit_code == 0, res.output
    return json.loads(res.stdout)


def judge(cli, ws_root, recipe, sample_id, answer="correct", k=None):
    """Record `answer` on the first `k` pending instances of `sample_id` (all by default)."""
    ws = open_workspace(ws_root)
    try:
        ids = [
            r[0]
            for r in ws.conn.execute(
                "SELECT id FROM review_instances WHERE sample_id = ? ORDER BY position",
                (sample_id,),
            )
        ]
    finally:
        ws.close()
    for instance in ids[:k]:
        ok(review(cli, ws_root, recipe, "record", str(instance), answer))
    return len(ids[:k])


def inspect(cli, ws_root, *flags):
    res = cli("inspect", "--workspace", str(ws_root), *flags, "--json")
    assert res.exit_code == 0, res.output
    [ws] = json.loads(res.stdout)["workspaces"]
    return ws


def exposure(ws, stage="demo.extract"):
    return next(r for r in ws["review_exposure"] if r["stage"] == stage)


def touch_comment(recipe, name="extract.py"):
    path = recipe / name
    path.write_text(path.read_text() + "\n# reformatted: bytes differ, behaviour does not\n")


# --- manifests -----------------------------------------------------------------------


def test_the_manifest_names_each_part_the_fingerprint_covers(recipe):
    before = load_recipe(recipe)
    manifest = before.stage_manifests["extract"]
    assert {"extract.py", "schema.py"} <= set(manifest["files"])
    assert "summarize.py" not in manifest["files"]  # not in extract's import closure

    touch_comment(recipe)
    after = load_recipe(recipe)
    assert after.stage_fps["extract"] != before.stage_fps["extract"]
    assert after.stage_fps["score"] == before.stage_fps["score"]  # no import of extract.py
    diff = manifest_diff(manifest, after.stage_manifests["extract"])
    assert diff == {
        "declaration": False, "inline": False, "changed": ["extract.py"], "added": [],
        "removed": [],
    }  # fmt: skip
    assert describe_change(diff, "demo") == "demo/extract.py changed"

    recipe_py = recipe / "recipe.py"
    recipe_py.write_text(recipe_py.read_text().replace('text="default",', 'text=("default",),', 1))
    declared = load_recipe(recipe).stage_manifests["extract"]
    diff = manifest_diff(after.stage_manifests["extract"], declared)
    assert diff["declaration"] and diff["changed"] == []
    assert describe_change(diff) == "Stage declaration or schema changed"
    assert describe_change(None) == "not recorded for this run"


def test_a_recipe_run_records_its_manifest_and_core_steps_do_not(cli, extracted, recipe):
    ws = open_workspace(extracted)
    try:
        rows = {r["step"]: r["stage_manifest"] for r in ws.conn.execute("SELECT * FROM runs")}
    finally:
        ws.close()
    assert rows["ingest"] is None and rows["parse"] is None
    assert json.loads(rows["demo.extract"]) == load_recipe(recipe).stage_manifests["extract"]


# --- before a run: inspect and review name what is stale and why ---------------------


def test_inspect_sees_a_recipe_edit_before_any_run(cli, extracted, recipe, monkeypatch):
    monkeypatch.setenv("COLUMNS", "250")  # rich tables wrap at the runner's default width
    sample = ok(review(cli, extracted, recipe, "sample", "--check", "extract:/amount", "--n", "3"))
    judge(cli, extracted, recipe, sample["sample_id"], k=2)
    touch_comment(recipe)

    ws = inspect(cli, extracted, "--recipe", str(recipe))
    [valid] = [r for r in ws["outcomes"] if r["stage"] == "demo.extract"]
    assert valid["code_stale"] == valid["n"] == 6
    row = exposure(ws)
    assert (row["stale"], row["by_cause"]["code"], row["compared_with"]) == (6, 6, "recipe")
    assert row["code_change"]["changed"] == ["extract.py"]
    assert row["causes"] == "code 6 (demo/extract.py changed)"
    [state] = row["samples"]
    assert (state["sample_id"], state["status"], state["judged"]) == (1, "stale", 2)
    assert state["stale_causes"] == ["code"]
    assert row["judged_on_current"] == 2  # what the next run of extract supersedes

    human = cli("inspect", "--workspace", str(extracted), "--recipe", str(recipe))
    assert "Review exposure" in human.stdout and "demo/extract.py changed" in human.stdout

    # review report compares the same way: stale against the recipe, current without it.
    [s] = ok(review(cli, extracted, recipe, "report"))["samples"]
    assert (s["snapshot"]["status"], s["snapshot"]["stale_causes"]) == ("stale", ["code"])
    [s] = ok(cli("review", "report", "--workspace", str(extracted), "--json"))["samples"]
    assert s["snapshot"]["status"] == "current"

    # Without the recipe, inspect reports the registry, as before, and says what it compared.
    blind = exposure(inspect(cli, extracted))
    assert (blind["stale"], blind["compared_with"]) == (0, "last registered run")


def test_sampling_a_stale_stage_names_each_cause(cli, extracted, recipe, src):
    # A quarantined item has an outcome but no record; the message counts records only.
    (src / "golf.json").write_text(json.dumps({"name": "golf", "amount": -1}))
    assert cli.ingest(extracted, src)[0] == 0
    assert cli("run", "--step", "parse", "--workspace", str(extracted)).exit_code == 0
    extract(cli, extracted, recipe)
    touch_comment(recipe)
    (src / "alpha.json").write_text(json.dumps({"name": "alpha", "amount": 11}))
    assert cli.ingest(extracted, src)[0] == 0
    res = review(cli, extracted, recipe, "sample", "--check", "extract:/amount", "--n", "3")
    assert res.exit_code == 2
    assert (
        "6 of 6 current records of extract are stale: version 1, code 6"
        " (demo/extract.py changed), input 1; rerun --step extract before sampling" in res.output
    )


def test_a_run_without_a_manifest_says_the_change_is_not_recorded(cli, extracted, recipe):
    """Runs before migration 11 have no manifest; the cause is still named, the file not."""
    ws = open_workspace(extracted)
    try:
        with ws.conn:
            ws.conn.execute("UPDATE runs SET stage_manifest = NULL WHERE step = 'demo.extract'")
        run_id = ws.conn.execute("SELECT id FROM runs WHERE step = 'demo.extract'").fetchone()[0]
    finally:
        ws.close()
    touch_comment(recipe)
    row = exposure(inspect(cli, extracted, "--recipe", str(recipe)))
    assert row["code_change"] is None
    assert row["causes"] == f"code 6 (not recorded for run {run_id})"


# --- after a run: what it superseded, and carrying judged work forward ---------------


def test_a_rerun_says_which_samples_it_superseded(cli, extracted, recipe, monkeypatch):
    monkeypatch.setenv("COLUMNS", "250")
    sample = ok(review(cli, extracted, recipe, "sample", "--check", "extract:/amount", "--n", "6"))
    judge(cli, extracted, recipe, sample["sample_id"], k=4)
    ws = open_workspace(extracted)
    try:
        lines_before = client_summary(ws.conn)["lines"]
    finally:
        ws.close()

    first = extract(cli, extracted, recipe, "--limit", "2")  # a partial rerun
    assert first["superseded_samples"] == [
        {"sample_id": 1, "check_id": "extract:/amount", "superseded": 2, "instances": 6,
         "judged": 4},
    ]  # fmt: skip
    rest = extract(cli, extracted, recipe)
    assert rest["superseded_samples"][0]["superseded"] == 4
    human = cli("run", "--step", "extract", "--workspace", str(extracted), "--recipe", str(recipe))
    assert "superseded: sample 1 (extract:/amount): this run replaced 6 of its 6" in human.stdout
    assert "commissure review carry" in human.stdout

    [s] = ok(review(cli, extracted, recipe, "report"))["samples"]
    assert s["snapshot"]["status"] == "superseded"
    assert s["snapshot"]["superseded"] == 6
    assert s["snapshot"]["superseded_by_run"] == max(
        r["id"] for r in inspect(cli, extracted)["runs"] if r["step"] == "demo.extract"
    )
    assert s["rate"] == 0.0  # still the rate of the run it was drawn from
    report = cli("review", "report", "--workspace", str(extracted), "--recipe", str(recipe))
    assert "superseded by run" in report.stdout

    # What a deliverable publishes carries the state; the lines stay as they were.
    ws = open_workspace(extracted)
    try:
        summary = client_summary(ws.conn)
    finally:
        ws.close()
    assert summary["samples"][0]["snapshot"]["status"] == "superseded"
    assert summary["lines"] == lines_before


def test_ingest_reports_no_superseded_samples(cli, ws_root, src):
    res = cli(
        "run", "--step", "ingest", "--workspace", str(ws_root), "--source", str(src), "--json"
    )
    assert res.exit_code == 0, res.output
    assert "superseded_samples" not in json.loads(res.stdout)


def test_review_carry_brings_agreeing_verdicts_forward_and_leaves_conflicts(cli, extracted, recipe):
    one = ok(review(cli, extracted, recipe, "sample", "--check", "extract:/amount", "--n", "6"))
    judge(cli, extracted, recipe, one["sample_id"])  # all six correct
    extract(cli, extracted, recipe)
    two = ok(review(cli, extracted, recipe, "sample", "--check", "extract:/amount", "--n", "6"))
    assert ok(review(cli, extracted, recipe, "carry", str(two["sample_id"]))) == {
        "sample_id": two["sample_id"], "carried": 6, "conflicting": 0,
    }  # fmt: skip
    [*_, carried] = ok(review(cli, extracted, recipe, "report"))["samples"]
    assert (carried["correct"], carried["pending"], carried["snapshot"]["status"]) == (
        6,
        0,
        "current",
    )

    # One instance judged differently in a later sample: the next carry leaves it pending.
    extract(cli, extracted, recipe)
    three = ok(review(cli, extracted, recipe, "sample", "--check", "extract:/amount", "--n", "6"))
    judge(cli, extracted, recipe, three["sample_id"], answer="wrong", k=1)
    extract(cli, extracted, recipe)
    four = ok(review(cli, extracted, recipe, "sample", "--check", "extract:/amount", "--n", "6"))
    out = ok(review(cli, extracted, recipe, "carry", str(four["sample_id"])))
    assert (out["carried"], out["conflicting"]) == (5, 1)

    missing = review(cli, extracted, recipe, "carry", "999")
    assert missing.exit_code == 2 and "no sample 999" in missing.output


def test_prune_dry_run_migrates_an_older_workspace_and_changes_nothing_else(cli, extracted):
    """What the read-only tools tell a person to run after an upgrade adds a migration.
    Migration 11 is undone by hand; a later migration that this undo leaves behind would
    need undoing here too."""
    ws = open_workspace(extracted)
    try:
        with ws.conn:
            ws.conn.execute("ALTER TABLE runs DROP COLUMN stage_manifest")
            ws.conn.execute("PRAGMA user_version = 10")
        outcomes = ws.conn.execute("SELECT count(*) FROM outcomes").fetchone()[0]
    finally:
        ws.close()
    refused = cli("review", "report", "--workspace", str(extracted))
    assert refused.exit_code == 2
    assert "commissure prune --dry-run" in refused.output.replace("\n", " ")
    assert cli("prune", "--dry-run", "--workspace", str(extracted)).exit_code == 0
    ws = open_workspace(extracted)
    try:
        assert ws.conn.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS)
        assert ws.conn.execute("SELECT count(*) FROM outcomes").fetchone()[0] == outcomes
    finally:
        ws.close()
    assert inspect(cli, extracted)["schema_version"] == len(MIGRATIONS)
