"""The example solution (`commissure new --example`), end to end against this checkout.

What a developer's first five minutes run: scaffold, ingest, parse, both stages, the
interface, and a review sample. The example's own tests run here too, so a core change that
breaks them fails in core first. A broken evidence span must fail the run: the example's
point is that every result is checked against its original.
"""

import json
import re
import subprocess
import sys
import threading
import urllib.request
from contextlib import contextmanager

import pytest

from commissure.serve import InterfaceApp, make_server
from commissure.testing import Pipeline

STEPS = [
    ("ingest", "--source", "intake/comments", "--role", "comment"),
    ("parse",),
    ("extract",),
    ("tally",),
]


@pytest.fixture
def example(cli, tmp_path, monkeypatch):
    sol = tmp_path / "example"
    assert cli("new", str(sol), "--example").exit_code == 0
    monkeypatch.delenv("COMMISSURE_WORKSPACE", raising=False)
    monkeypatch.delenv("COMMISSURE_RECIPE", raising=False)
    monkeypatch.chdir(sol)  # solution-dir defaults: recipe/ and workspace/, as a person runs it
    return sol


def _run_all(cli) -> dict[str, dict]:
    reports = {}
    for step, *rest in STEPS:
        result = cli("run", "--step", step, *rest, "--json")
        reports[step] = {"exit": result.exit_code, **json.loads(result.stdout or "{}")}
        if result.exit_code:
            break
    return reports


@contextmanager
def _serving(app: InterfaceApp):
    server = make_server(app, host="127.0.0.1", port=0)
    host, port = server.server_address[:2]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://{host}:{port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        app.wait_for_idle(timeout=5)


def test_example_runs_offline_and_serves_its_results(cli, example):
    reports = _run_all(cli)
    assert [r["exit"] for r in reports.values()] == [0, 0, 0, 0]
    ex = reports["extract"]
    assert (ex["valid"], ex["warning"], ex["quarantined"], ex["skipped"]) == (20, 1, 1, 1)

    with _serving(InterfaceApp(example / "workspace", example / "recipe")) as url:
        page = urllib.request.urlopen(url + "/").read().decode()
    assert "Proposal 7 comments" in page
    assert "I am in favor" in page  # a quote, not just a count
    assert "c23-scan.pdf" in page  # what was set aside is named
    assert "//cdn" not in page and "https://" not in page.split("<body", 1)[1]

    # Every topic is also a graph row, mirroring a Mention whose evidence core checked.
    mentions = sum(
        len(r.payload["topics"])
        for r in Pipeline(example / "workspace", example / "recipe").records("extract").values()
        if r.payload is not None
    )
    graph = {
        (g["table"], g["kind"]): g
        for g in json.loads(cli("inspect", "--json").stdout)["workspaces"][0]["graph"]
    }
    records = list(Pipeline(example / "workspace", example / "recipe").records("extract").values())
    positions = sum(1 for r in records if r.payload is not None and r.payload["position"])
    assert set(graph) == {
        ("entity", "topic"),
        ("edge", "about"),
        ("entity", "position"),
        ("edge", "states"),
    }
    assert mentions > 0 and positions > 0
    assert graph["entity", "topic"]["n"] == graph["edge", "about"]["n"] == mentions
    assert graph["entity", "position"]["n"] == graph["edge", "states"]["n"] == positions
    assert graph["edge", "about"]["unresolved"] == graph["edge", "about"]["stale"] == 0
    assert graph["edge", "about"]["backed"] == mentions
    assert graph["edge", "states"]["backed"] == positions

    # The page draws that graph: Cytoscape and graph.js load, and the inline data names
    # every comment with a record by file name.
    assert '<script src="/static/graph.js">' in page
    data = re.search(r'id="comment-graph-data">(.*?)</script>', page)
    assert data is not None
    drawn = json.loads(data.group(1))
    labels = {n["label"] for n in drawn["nodes"] if n["group"] == "item"}
    # Every link rests on the checked quote its payload field carries, opened on /review.
    assert drawn["edges"] and all(
        e["cites"] and all(c["text"] and c["url"].startswith("/review/") for c in e["cites"])
        for e in drawn["edges"]
    )
    cited = {
        ev["locator"]
        for r in records
        if r.payload is not None
        for ev in [r.payload["position_evidence"], *(m["evidence"] for m in r.payload["topics"])]
        if ev is not None
    }
    assert labels == cited

    # The interface reads the graph back: each topic lists the comments whose edge points at
    # it, and that agrees with the checked Mentions in the payloads.
    raised: dict[str, list[str]] = {}
    for r in Pipeline(example / "workspace", example / "recipe").records("extract").values():
        for m in (r.payload or {}).get("topics", []):
            raised.setdefault(m["topic"], []).append(m["evidence"]["locator"])
    section = page.split("<h2>Comments by topic</h2>", 1)[1].split("</table>", 1)[0]
    shown = {
        topic: sorted(filter(None, locs.split(", ")))
        for topic, locs in re.findall(r"<td><strong>([^<]+)</strong></td><td>([^<]*)</td>", section)
    }
    assert shown == {topic: sorted(locs) for topic, locs in raised.items()}

    checks = json.loads(cli("review", "checks", "--json").stdout)["checks"]
    ids = {c["id"] for c in checks}
    assert {"extract:/position_evidence", "extract:/topics/*/evidence"} <= ids
    sample = cli(
        "review",
        "sample",
        "--check",
        "extract:/position_evidence",
        "--n",
        "10",
        "--seed",
        "7",
        "--reviewer",
        "tester",
        "--json",
    )
    assert sample.exit_code == 0, sample.output

    with _serving(InterfaceApp(example / "workspace", example / "recipe")) as url:
        inst = urllib.request.urlopen(url + "/review/instance/1").read().decode()
        [frame_src] = re.findall(r'<iframe[^>]*src="([^"]+)"', inst)
        assert frame_src.startswith("/review/html/")
        sanitized = urllib.request.urlopen(url + frame_src).read().decode()
        assert "Sanitized view:" in sanitized and "Proposal 7" in sanitized


def test_example_shows_an_empty_state_before_any_run(example):
    with _serving(InterfaceApp(example / "workspace", example / "recipe")) as url:
        page = urllib.request.urlopen(url + "/").read().decode()
    assert "No results yet" in page


def test_a_broken_evidence_span_fails_the_run(cli, example):
    """The check can fail: an off-by-one quote is a recipe bug, and core refuses the record."""
    extract = example / "recipe" / "extract.py"
    text = extract.read_text()
    broken = text.replace(
        'Evidence.span(item, *first.span(), kind="position_phrase")',
        'Evidence.span(item, *first.span(), kind="position_phrase").model_copy('
        'update={"text": first.group(0).upper()})',
    )
    assert broken != text
    extract.write_text(broken)
    reports = _run_all(cli)
    assert reports["extract"]["exit"] == 1
    assert "evidence" in (reports["extract"]["error"] or "").lower(), reports["extract"]


def test_the_examples_own_tests_pass_against_this_checkout(example):
    out = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "no:xdist"],
        cwd=example,
        capture_output=True,
        text=True,
    )
    assert out.returncode == 0, out.stdout[-3000:] + out.stderr[-2000:]
    assert "3 passed" in out.stdout
