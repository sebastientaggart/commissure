"""The graph: entities and edges emitted beside payloads, indexed per outcome.

A synthetic recipe written into `tmp_path` and driven through `commissure run`:
`tag` (item stage) emits a topic entity per item, an item -> topic edge, and an edge
whose target stays unresolved; `cluster` (group stage) emits one entity owning every
member and an edge to each member item; `bucket` (group stage, one group per item) emits
one entity per group; `summary` (run stage) reads the current graph mid-run and emits
entity -> entity and item -> item edges; `linked` (run stage) builds its rows with
`patterns.currency.graph_rows`. Each `mode` param breaks or varies one thing on purpose.
"""

import json
import sqlite3
import textwrap

import pytest
from pydantic import ValidationError

from commissure.api import EdgeSpec, EntitySpec, GraphFromWorker, RecordEnvelope, RunContext
from commissure.graph import edges, entities
from commissure.workspace import open_workspace

RECIPE = textwrap.dedent(
    """
    from pydantic import BaseModel, ConfigDict

    from commissure.api import EdgeSpec, EntitySpec, Group, Item, RecordEnvelope, RunContext, Stage
    from commissure.patterns.currency import Link, Node, graph_rows


    class Tagged(BaseModel):
        model_config = ConfigDict(extra="forbid")
        locator: str


    class Cluster(BaseModel):
        model_config = ConfigDict(extra="forbid")
        size: int


    class Summary(BaseModel):
        model_config = ConfigDict(extra="forbid")
        topics_seen: list[str]
        about_seen: int


    def tag(ctx: RunContext, item: Item):
        mode = ctx.params["mode"]
        stem = item.locator.rsplit(".", 1)[0]
        if mode == "quarantine_a" and stem == "a":
            return RecordEnvelope.quarantined("bad_input")
        if mode == "bare":
            return RecordEnvelope.valid(Tagged(locator=item.locator))
        key = "shared" if mode == "shared" else f"{stem}-{ctx.params['suffix']}"
        topic = ("topic", key)
        prov = (item.item_version_id + 1000,) if mode == "bad_prov" else ()
        target = ("topic", "nowhere") if mode == "dangling" else topic
        entity = EntitySpec(kind=topic[0], key=topic[1], attributes={"stem": stem},
                            item_version_ids=prov)
        graph = dict(
            entities=[entity, entity] if mode == "dup" else [entity],
            edges=[
                EdgeSpec(kind="about", source_item_key=item.key, target_entity_key=target),
                EdgeSpec(kind="cites", source_item_key=item.key,
                         target_unresolved=f"ref {stem}", weight=0.5, evidence="footnote 1"),
            ],
        )
        if mode == "warn":
            return RecordEnvelope.warning(Tagged(locator=item.locator), "odd", **graph)
        return RecordEnvelope.valid(Tagged(locator=item.locator), **graph)


    def bucket(ctx: RunContext, group: Group):
        return RecordEnvelope.valid(
            Cluster(size=len(group.items)),
            entities=[EntitySpec(kind="bucket", key=f"{group.key}-{ctx.params['suffix']}",
                                 item_version_ids=tuple(i.item_version_id for i in group.items))],
        )


    def summary(ctx: RunContext, group: Group):
        mode = ctx.params["mode"]
        items = sorted(group.items, key=lambda i: i.locator)
        owned = () if mode == "no_prov" else tuple(i.item_version_id for i in items)
        first, second = items[0], items[1]
        return RecordEnvelope.valid(
            # Read the current graph from inside a real run (main thread: one run subject).
            Summary(topics_seen=sorted(e.key for e in ctx.entities(kind="topic")),
                    about_seen=len(ctx.edges(kind="about"))),
            entities=[EntitySpec(kind="corpus", key="all", item_version_ids=owned),
                      EntitySpec(kind="hub", key="x", item_version_ids=owned)],
            edges=[
                EdgeSpec(kind="includes", source_entity_key=("corpus", "all"),
                         target_entity_key=("hub", "x"), item_version_ids=owned),
                EdgeSpec(kind="next",
                         source_item_key="item:9999" if mode == "bad_source" else first.key,
                         target_item_key=second.key,
                         item_version_ids=(first.item_version_id,)),
            ],
        )


    def linked(ctx: RunContext, group: Group):
        items = {i.locator: i for i in group.items}
        nodes = [Node("R-1", "rule", ("a.txt",)), Node("doc:b", None, ("b.txt",))]
        links = [Link("amends", "doc:b", "R-1", True, ("b.txt",), "amends R-1"),
                 Link("cites", "R-1", "R-9", False, ("a.txt",))]
        entities, edges = graph_rows(nodes, links, items)
        return RecordEnvelope.valid(Cluster(size=len(items)), entities=entities, edges=edges)


    def cluster(ctx: RunContext, group: Group):
        owned = tuple(i.item_version_id for i in group.items)
        mode = ctx.params["mode"]
        if mode == "bad_prov":
            owned += (max(owned) + 1000,)
        return RecordEnvelope.valid(
            Cluster(size=len(group.items)),
            entities=[EntitySpec(kind="cluster", key=group.key,
                                 item_version_ids=() if mode == "no_entity_prov" else owned)],
            edges=[
                EdgeSpec(kind="contains", source_entity_key=("cluster", group.key),
                         target_item_key=i.key,
                         item_version_ids=() if mode == "no_edge_prov" else (i.item_version_id,))
                for i in group.items
            ],
        )


    STAGES = [
        Stage("tag", tag, schema=Tagged, params={"mode": "ok", "suffix": "v1"}),
        Stage("cluster", cluster, schema=Cluster, subject="group", needs=("tag",),
              group_by=lambda item: "all", params={"mode": "ok"}),
        Stage("bucket", bucket, schema=Cluster, subject="group", needs=("tag",),
              group_by=lambda item: item.locator.rsplit(".", 1)[0], params={"suffix": "v1"}),
        Stage("summary", summary, schema=Summary, subject="run", needs=("tag",),
              params={"mode": "ok"}),
        Stage("linked", linked, schema=Cluster, subject="run", needs=("tag",)),
    ]
    """
)


@pytest.fixture
def recipe(tmp_path):
    folder = tmp_path / "graphrecipe"
    folder.mkdir()
    (folder / "recipe.py").write_text(RECIPE, encoding="utf-8")
    return folder


@pytest.fixture
def ingested(cli, ws_root, tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    for stem in ("a", "b"):
        (src / f"{stem}.txt").write_text(f"text of {stem}", encoding="utf-8")
    assert cli.ingest(ws_root, src)[0] == 0
    return src


def run(cli, ws_root, recipe, step, *params):
    """`commissure run --step`; `key=value` arguments are params, anything else a flag."""
    args = ["run", "--step", step, "--workspace", str(ws_root), "--recipe", str(recipe)]
    for p in params:
        args += ["--param", p] if "=" in p else [p]
    return cli(*args, "--json")


def q(ws_root, sql, *params):
    ws = open_workspace(ws_root)
    try:
        return [dict(r) for r in ws.conn.execute(sql, params)]
    finally:
        ws.close()


def current(ws_root):
    ws = open_workspace(ws_root)
    try:
        return entities(ws.conn), edges(ws.conn)
    finally:
        ws.close()


def item_ids(ws_root):
    return {
        r["locator"]: (r["item_id"], r["item_version_id"])
        for r in q(ws_root, "SELECT item_id, item_version_id, locator FROM current_items")
    }


# --- specs and envelopes -------------------------------------------------------------


@pytest.mark.parametrize(
    "kwargs",
    [
        {"target_unresolved": "x"},  # no source
        {"source_item_key": "item:1", "source_entity_key": ("t", "k"), "target_unresolved": "x"},
        {"source_item_key": "item:1"},  # no target
        {"source_item_key": "item:1", "target_item_key": "item:2", "target_unresolved": "x"},
        {"source_item_key": "item:1", "target_entity_key": ("t", "k"), "target_item_key": "item:2"},
        {"source_item_key": "1", "target_unresolved": "x"},  # not an item key
        {"source_item_key": "item:1", "target_unresolved": ""},
        {"source_item_key": "item:1", "target_unresolved": "x", "weight": float("nan")},
    ],
)
def test_edge_endpoints_mirror_the_table_checks(kwargs):
    with pytest.raises(ValidationError):
        EdgeSpec(kind="k", **kwargs)


def test_entity_key_is_reserved_and_attributes_must_be_json():
    with pytest.raises(ValidationError, match="reserved"):
        EntitySpec(kind="t", key="k", attributes={"key": "other"})
    with pytest.raises(ValidationError, match="JSON-serializable"):
        EntitySpec(kind="t", key="k", attributes={"when": object()})
    assert EntitySpec(kind="t", key="k", attributes={"n": 1}).attributes == {"n": 1}


def test_only_usable_outcomes_carry_a_graph():
    entity = EntitySpec(kind="t", key="k")
    assert RecordEnvelope.valid({"x": 1}, entities=[entity]).entities == (entity,)
    assert RecordEnvelope.warning({"x": 1}, "odd", entities=[entity]).entities == (entity,)
    for outcome in ("quarantined", "skipped"):
        with pytest.raises(ValidationError, match="no entities or edges"):
            RecordEnvelope(outcome=outcome, reason_code="r", entities=(entity,))


# --- indexing through real runs ------------------------------------------------------


def test_item_and_group_stages_populate_tables_provenance_and_current_views(
    cli, ws_root, recipe, ingested
):
    assert run(cli, ws_root, recipe, "tag").exit_code == 0
    assert run(cli, ws_root, recipe, "cluster").exit_code == 0
    ids = item_ids(ws_root)
    (a_item, a_ver), (b_item, b_ver) = ids["a.txt"], ids["b.txt"]

    assert q(ws_root, "SELECT count(*) AS n FROM entities")[0]["n"] == 3
    assert q(ws_root, "SELECT count(*) AS n FROM edges")[0]["n"] == 6
    # Every row is tied to the outcome that emitted it.
    assert q(ws_root, "SELECT count(*) AS n FROM entities WHERE outcome_id IS NULL")[0]["n"] == 0
    assert q(ws_root, "SELECT count(*) AS n FROM edges WHERE outcome_id IS NULL")[0]["n"] == 0

    ents, eds = current(ws_root)
    by_key = {(e.kind, e.key): e for e in ents}
    assert set(by_key) == {("topic", "a-v1"), ("topic", "b-v1"), ("cluster", "all")}
    assert by_key[("topic", "a-v1")].attributes == {"stem": "a"}
    assert by_key[("topic", "a-v1")].item_version_ids == (a_ver,)  # item-stage default
    assert by_key[("topic", "a-v1")].stage == "graphrecipe.tag"
    assert by_key[("topic", "a-v1")].subject_key == f"item:{a_item}"
    assert by_key[("cluster", "all")].item_version_ids == tuple(sorted((a_ver, b_ver)))
    assert by_key[("cluster", "all")].subject_key == "group:all"

    about = [e for e in eds if e.kind == "about"]
    assert {(e.source_item_key, e.target_entity_key) for e in about} == {
        (f"item:{a_item}", ("topic", "a-v1")),
        (f"item:{b_item}", ("topic", "b-v1")),
    }
    [cites_a] = [e for e in eds if e.kind == "cites" and e.source_item_key == f"item:{a_item}"]
    assert cites_a.target_unresolved == "ref a"
    assert cites_a.target_entity_key is None and cites_a.target_item_key is None
    assert (cites_a.weight, cites_a.evidence) == (0.5, "footnote 1")
    contains = [e for e in eds if e.kind == "contains"]
    assert {e.target_item_key for e in contains} == {f"item:{a_item}", f"item:{b_item}"}
    assert all(e.source_entity_key == ("cluster", "all") for e in contains)
    assert {e.item_version_ids for e in contains} == {(a_ver,), (b_ver,)}

    # Raw provenance tables agree with what the queries report.
    prov = q(ws_root, "SELECT item_version_id FROM entity_provenance ORDER BY item_version_id")
    assert [r["item_version_id"] for r in prov] == sorted([a_ver, b_ver, a_ver, b_ver])
    assert q(ws_root, "SELECT count(*) AS n FROM edge_provenance")[0]["n"] == 6

    # Filters.
    ws = open_workspace(ws_root)
    try:
        assert [e.key for e in entities(ws.conn, kind="topic", key="b-v1")] == ["b-v1"]
        assert entities(ws.conn, kind="cluster", key="b-v1") == []
        assert [e.kind for e in edges(ws.conn, source_key=("cluster", "all"))] == ["contains"] * 2
        assert [e.kind for e in edges(ws.conn, target_key=f"item:{a_item}")] == ["contains"]
        assert [e.source_item_key for e in edges(ws.conn, target_unresolved="ref b")] == [
            f"item:{b_item}"
        ]
        assert len(edges(ws.conn, kind="about", target_key=("topic", "a-v1"))) == 1
        with pytest.raises(ValueError, match="item:<id>"):
            edges(ws.conn, source_key="topic:a-v1")
    finally:
        ws.close()


def test_a_rerun_supersedes_the_previous_graph(cli, ws_root, recipe, ingested):
    assert run(cli, ws_root, recipe, "tag").exit_code == 0
    assert run(cli, ws_root, recipe, "cluster").exit_code == 0
    assert run(cli, ws_root, recipe, "tag", "suffix=v2").exit_code == 0

    ents, eds = current(ws_root)
    topics = sorted(e.key for e in ents if e.kind == "topic")
    assert topics == ["a-v2", "b-v2"]  # v1 rows are stored but no longer current
    assert q(ws_root, "SELECT count(*) AS n FROM entities WHERE kind = 'topic'")[0]["n"] == 4
    assert {e.target_entity_key[1] for e in eds if e.kind == "about"} == {"a-v2", "b-v2"}
    # The group stage did not rerun, so its graph stays current; the payloads it consumed
    # are unchanged (the rerun only renamed topics), so it is not input-stale either.
    [cluster] = [e for e in ents if e.kind == "cluster"]
    assert not cluster.stale

    # A subject whose latest outcome produced no payload has no current graph at all.
    assert run(cli, ws_root, recipe, "tag", "mode=quarantine_a", "suffix=v3").exit_code == 0
    ents, eds = current(ws_root)
    assert sorted(e.key for e in ents if e.kind == "topic") == ["b-v3"]
    a_item = item_ids(ws_root)["a.txt"][0]
    assert [e for e in eds if e.source_item_key == f"item:{a_item}"] == []


def test_a_group_rerun_supersedes_its_snapshot(cli, ws_root, recipe, ingested):
    assert run(cli, ws_root, recipe, "tag").exit_code == 0
    assert run(cli, ws_root, recipe, "cluster").exit_code == 0
    first = current(ws_root)[0]
    assert run(cli, ws_root, recipe, "cluster", "mode=again").exit_code == 0
    [cluster] = [e for e in current(ws_root)[0] if e.kind == "cluster"]
    [old] = [e for e in first if e.kind == "cluster"]
    assert cluster.outcome_id != old.outcome_id
    assert q(ws_root, "SELECT count(*) AS n FROM entities WHERE kind = 'cluster'")[0]["n"] == 2


@pytest.mark.parametrize(
    ("step", "mode", "message"),
    [
        ("tag", "bad_prov", "does not own"),
        ("tag", "dangling", "names no entity in this envelope"),
        ("cluster", "bad_prov", "does not own"),
        ("cluster", "no_entity_prov", "entity ('cluster', 'all') names no item version"),
        ("cluster", "no_edge_prov", "edge 'contains' names no item version"),
    ],
)
def test_unowned_provenance_and_dangling_endpoints_fail_closed(
    cli, ws_root, recipe, ingested, step, mode, message
):
    if step == "cluster":
        assert run(cli, ws_root, recipe, "tag").exit_code == 0
    before = q(ws_root, "SELECT count(*) AS n FROM entities")[0]["n"]
    res = run(cli, ws_root, recipe, step, f"mode={mode}")
    assert res.exit_code == 1, res.output
    [failed] = q(ws_root, "SELECT * FROM runs WHERE step = ?", f"graphrecipe.{step}")[-1:]
    assert failed["status"] == "failed"
    assert message in failed["error"]
    # Nothing from the failing subject was kept: no graph rows, no outcome, no record.
    assert q(ws_root, "SELECT count(*) AS n FROM entities")[0]["n"] == before
    assert q(ws_root, "SELECT count(*) AS n FROM outcomes WHERE run_id = ?", failed["id"]) == [
        {"n": 0}
    ]


def test_an_edge_to_an_unknown_item_fails_closed(cli, ws_root, recipe, ingested):
    (recipe / "recipe.py").write_text(
        RECIPE.replace("target_item_key=i.key,", "target_item_key='item:9999',"),
        encoding="utf-8",
    )
    assert run(cli, ws_root, recipe, "tag").exit_code == 0
    res = run(cli, ws_root, recipe, "cluster")
    assert res.exit_code == 1
    [failed] = q(ws_root, "SELECT error FROM runs WHERE step = 'graphrecipe.cluster'")
    assert "names no item in this workspace" in failed["error"]


def test_graph_queries_from_a_worker_raise(cli, ws_root, recipe, ingested):
    assert run(cli, ws_root, recipe, "tag").exit_code == 0
    ws = open_workspace(ws_root)
    try:
        ctx = RunContext(0, "test", {}, workers=2, conn=ws.conn)
        assert len(ctx.entities(kind="topic")) == 2
        assert len(ctx.edges(kind="cites")) == 2
        with pytest.raises(GraphFromWorker):
            ctx.map(lambda _: ctx.entities(), [1, 2])
        with pytest.raises(GraphFromWorker):
            ctx.map(lambda _: ctx.edges(), [1, 2])
    finally:
        ws.close()


def test_inspect_reports_the_current_graph(cli, ws_root, recipe, ingested):
    assert run(cli, ws_root, recipe, "tag").exit_code == 0
    assert run(cli, ws_root, recipe, "tag", "suffix=v2").exit_code == 0
    res = cli("inspect", "--workspace", str(ws_root), "--json")
    assert res.exit_code == 0, res.stderr
    [report] = json.loads(res.stdout)["workspaces"]
    assert report["counts"]["entities"] == 4
    assert report["counts"]["current_entities"] == 2
    assert report["counts"]["current_edges"] == 4
    assert report["graph"] == [
        {"stage": "graphrecipe.tag", "table": "entity", "kind": "topic", "n": 2,
         "unresolved": None, "backed": None, "stale": 0},
        {"stage": "graphrecipe.tag", "table": "edge", "kind": "about", "n": 2,
         "unresolved": 0, "backed": 0, "stale": 0},
        {"stage": "graphrecipe.tag", "table": "edge", "kind": "cites", "n": 2,
         "unresolved": 2, "backed": 0, "stale": 0},
    ]  # fmt: skip
    human = cli("inspect", "--workspace", str(ws_root))
    assert "Current graph (3)" in human.stdout


# --- endpoints and provenance beyond item -> entity ----------------------------------


def test_a_run_stage_emits_entity_and_item_edges_and_reads_the_graph_mid_run(
    cli, ws_root, recipe, ingested
):
    assert run(cli, ws_root, recipe, "tag").exit_code == 0
    assert run(cli, ws_root, recipe, "summary").exit_code == 0
    ids = item_ids(ws_root)
    (a_item, a_ver), (b_item, b_ver) = ids["a.txt"], ids["b.txt"]

    ents, eds = current(ws_root)
    corpus = {(e.kind, e.key): e for e in ents}[("corpus", "all")]
    assert (corpus.subject_key, corpus.item_version_ids) == ("run", tuple(sorted((a_ver, b_ver))))
    [includes] = [e for e in eds if e.kind == "includes"]
    assert (includes.source_entity_key, includes.target_entity_key) == (
        ("corpus", "all"),
        ("hub", "x"),
    )
    assert includes.source_item_key is includes.target_item_key is None
    [nxt] = [e for e in eds if e.kind == "next"]
    assert (nxt.source_item_key, nxt.target_item_key) == (f"item:{a_item}", f"item:{b_item}")
    assert nxt.source_entity_key is nxt.target_entity_key is None
    assert nxt.item_version_ids == (a_ver,)

    # The stage read the upstream stage's current graph through ctx while it ran.
    [payload] = q(
        ws_root,
        "SELECT r.payload FROM current_outcomes co JOIN records r ON r.id = co.record_id"
        " WHERE co.stage = 'graphrecipe.summary'",
    )
    assert json.loads(payload["payload"]) == {"topics_seen": ["a-v1", "b-v1"], "about_seen": 2}


@pytest.mark.parametrize(
    ("step", "mode", "message"),
    [
        ("summary", "no_prov", "entity ('corpus', 'all') names no item version"),
        ("summary", "bad_source", "edge source item:9999 names no item in this workspace"),
        ("tag", "dup", "appears twice in one envelope"),
    ],
)
def test_run_stage_provenance_unknown_sources_and_duplicates_fail_closed(
    cli, ws_root, recipe, ingested, step, mode, message
):
    if step == "summary":
        assert run(cli, ws_root, recipe, "tag").exit_code == 0
    before = q(ws_root, "SELECT count(*) AS n FROM entities")[0]["n"]
    res = run(cli, ws_root, recipe, step, f"mode={mode}")
    assert res.exit_code == 1, res.output
    [failed] = q(ws_root, "SELECT * FROM runs WHERE step = ?", f"graphrecipe.{step}")[-1:]
    assert failed["status"] == "failed"
    assert message in failed["error"]
    assert q(ws_root, "SELECT count(*) AS n FROM entities")[0]["n"] == before


def test_a_warning_outcome_keeps_its_graph(cli, ws_root, recipe, ingested):
    assert run(cli, ws_root, recipe, "tag", "mode=warn").exit_code == 0
    ents, eds = current(ws_root)
    assert sorted(e.key for e in ents) == ["a-v1", "b-v1"]
    assert len(eds) == 4
    outcomes = q(
        ws_root,
        "SELECT DISTINCT co.outcome FROM current_entities ce"
        " JOIN current_outcomes co ON co.outcome_id = ce.outcome_id",
    )
    assert outcomes == [{"outcome": "warning"}]


def test_currency_graph_rows_pass_core_indexing(cli, ws_root, recipe, ingested):
    """`patterns.currency.graph_rows` output is what core accepts from a run stage."""
    assert run(cli, ws_root, recipe, "tag").exit_code == 0
    assert run(cli, ws_root, recipe, "linked").exit_code == 0, "core refused graph_rows output"
    ids = item_ids(ws_root)
    (_, a_ver), (b_item, b_ver) = ids["a.txt"], ids["b.txt"]
    ws = open_workspace(ws_root)
    try:
        [rule] = entities(ws.conn, kind="rule")
        [amends] = edges(ws.conn, kind="amends")
        [cites] = edges(ws.conn, kind="cites", source_key=("rule", "R-1"))
    finally:
        ws.close()
    assert (rule.key, rule.item_version_ids, rule.subject_key) == ("R-1", (a_ver,), "run")
    assert (amends.source_item_key, amends.target_entity_key) == (f"item:{b_item}", ("rule", "R-1"))
    assert (amends.item_version_ids, amends.evidence) == ((b_ver,), "amends R-1")
    assert (cites.target_unresolved, cites.item_version_ids) == ("R-9", (a_ver,))


# --- supersession and staleness ------------------------------------------------------


def test_subjects_sharing_a_natural_key_keep_their_own_rows(cli, ws_root, recipe, ingested):
    assert run(cli, ws_root, recipe, "tag", "mode=shared").exit_code == 0
    a_item, b_item = item_ids(ws_root)["a.txt"][0], item_ids(ws_root)["b.txt"][0]
    ws = open_workspace(ws_root)
    try:
        shared = entities(ws.conn, kind="topic", key="shared")
        assert sorted(e.subject_key for e in shared) == [f"item:{a_item}", f"item:{b_item}"]
        assert len(edges(ws.conn, kind="about", target_key=("topic", "shared"))) == 2
    finally:
        ws.close()
    before = {e.subject_key: e.outcome_id for e in shared}

    # A run cut to one subject replaces that subject's row only; the other stays current.
    res = run(cli, ws_root, recipe, "tag", "mode=shared", "--limit", "1")
    assert res.exit_code == 0, res.output
    after = {e.subject_key: e.outcome_id for e in current(ws_root)[0]}
    assert set(after) == set(before)
    assert sorted(after[k] == before[k] for k in after) == [False, True]


def test_a_rerun_with_an_empty_graph_clears_the_previous_one(cli, ws_root, recipe, ingested):
    assert run(cli, ws_root, recipe, "tag").exit_code == 0
    assert current(ws_root) != ([], [])
    assert run(cli, ws_root, recipe, "tag", "mode=bare").exit_code == 0
    assert current(ws_root) == ([], [])
    # The payloads are still current: only the graph went away.
    assert len(q(ws_root, "SELECT 1 FROM current_outcomes WHERE stage = 'graphrecipe.tag'")) == 2


def test_graph_rows_report_version_and_code_staleness(cli, ws_root, recipe, ingested):
    assert run(cli, ws_root, recipe, "tag").exit_code == 0
    a_item = item_ids(ws_root)["a.txt"][0]

    # A changed original, not yet rerun: a's rows describe a version that is gone.
    (ingested / "a.txt").write_text("changed text of a", encoding="utf-8")
    assert cli.ingest(ws_root, ingested)[0] == 0
    ents, eds = current(ws_root)
    assert {e.key: e.stale for e in ents} == {"a-v1": True, "b-v1": False}
    assert {e.stale for e in eds if e.source_item_key == f"item:{a_item}"} == {True}
    assert {e.stale for e in eds if e.source_item_key != f"item:{a_item}"} == {False}

    # Changed stage code: every row the old code emitted is stale once the stage is known.
    assert run(cli, ws_root, recipe, "tag").exit_code == 0
    assert not any(e.stale for e in current(ws_root)[0])
    (recipe / "recipe.py").write_text(
        RECIPE.replace('"stem": stem}', '"stem": stem, "v": 2}'), encoding="utf-8"
    )
    assert run(cli, ws_root, recipe, "bucket").exit_code == 0  # registers the new tag code
    assert {e.stale for e in current(ws_root)[0] if e.kind == "topic"} == {True}


def test_a_removed_original_drops_its_graph_and_stales_what_consumed_it(
    cli, ws_root, recipe, ingested
):
    assert run(cli, ws_root, recipe, "tag").exit_code == 0
    assert run(cli, ws_root, recipe, "cluster").exit_code == 0
    a_item = item_ids(ws_root)["a.txt"][0]
    (ingested / "a.txt").unlink()
    assert cli.ingest(ws_root, ingested)[0] == 0

    ents, eds = current(ws_root)
    assert sorted(e.key for e in ents if e.kind == "topic") == ["b-v1"]
    assert [e for e in eds if e.source_item_key == f"item:{a_item}"] == []
    # The group snapshot still names the removed item, and says it is out of date.
    [cluster] = [e for e in ents if e.kind == "cluster"]
    assert cluster.stale
    assert {e.stale for e in eds if e.kind == "contains"} == {True}


def test_an_unfinished_group_run_does_not_replace_the_current_graph(cli, ws_root, recipe, ingested):
    assert run(cli, ws_root, recipe, "tag").exit_code == 0
    assert run(cli, ws_root, recipe, "bucket").exit_code == 0

    def buckets():
        return sorted(e.key for e in current(ws_root)[0] if e.kind == "bucket")

    assert buckets() == ["a-v1", "b-v1"]
    res = run(cli, ws_root, recipe, "bucket", "suffix=v2", "--limit", "1")
    assert res.exit_code == 0, res.output
    assert json.loads(res.stdout)["remaining"] == 1
    assert buckets() == ["a-v1", "b-v1"]  # a half-written snapshot is not the current one
    res = run(cli, ws_root, recipe, "bucket", "suffix=v2")
    assert json.loads(res.stdout)["resumed_run_id"] is not None
    assert buckets() == ["a-v2", "b-v2"]


# --- backed_by: edges linked to the payload's checked evidence ------------------------

BACKED = textwrap.dedent(
    """
    from pydantic import BaseModel, ConfigDict

    from commissure.api import EdgeSpec, EntitySpec, Evidence, Group, Item, RecordEnvelope, Stage


    class Quote(BaseModel):
        model_config = ConfigDict(extra="forbid")
        evidence: Evidence


    class Quotes(BaseModel):
        model_config = ConfigDict(extra="forbid")
        quotes: list[Evidence]


    def quote(ctx, item: Item):
        start = item.text.index("of")
        ev = Evidence.span(item, start, start + 2, kind="word")
        backing = ev
        if ctx.params["mode"] == "elsewhere":  # a checkable span, but not the payload's
            backing = Evidence.span(item, 0, 4, kind="word")
        return RecordEnvelope.valid(
            Quote(evidence=ev),
            entities=[EntitySpec(kind="word", key="of")],
            edges=[EdgeSpec(kind="uses", source_item_key=item.key,
                            target_entity_key=("word", "of"), backed_by=(backing, ev))],
        )


    def gather(ctx, group: Group):
        # Evidence copied unchanged from upstream records backs a run stage's edges.
        items = sorted(group.items, key=lambda i: i.locator)
        quotes = [i.upstream["quote"].evidence for i in items]
        owned = tuple(i.item_version_id for i in group.items)
        return RecordEnvelope.valid(
            Quotes(quotes=quotes),
            entities=[EntitySpec(kind="corpus", key="all", item_version_ids=owned)],
            edges=[EdgeSpec(kind="quotes", source_entity_key=("corpus", "all"),
                            target_item_key=i.key, item_version_ids=(i.item_version_id,),
                            backed_by=(i.upstream["quote"].evidence,))
                   for i in group.items],
        )


    STAGES = [
        Stage("quote", quote, schema=Quote, text="default", params={"mode": "ok"}),
        Stage("gather", gather, schema=Quotes, subject="run", needs=("quote",)),
    ]
    """
)


@pytest.fixture
def backed(tmp_path, cli, ws_root):
    src = tmp_path / "pages"
    src.mkdir()
    for stem in ("a", "b"):
        (src / f"{stem}.html").write_text(f"<p>text of {stem}</p>", encoding="utf-8")
    assert cli.ingest(ws_root, src)[0] == 0
    assert cli("run", "--step", "parse", "--workspace", str(ws_root)).exit_code == 0
    folder = tmp_path / "backedrecipe"
    folder.mkdir()
    (folder / "recipe.py").write_text(BACKED, encoding="utf-8")
    return folder


def test_an_edge_backed_by_payload_evidence_reads_back_checked_and_resolved(cli, ws_root, backed):
    assert run(cli, ws_root, backed, "quote").exit_code == 0
    assert run(cli, ws_root, backed, "gather").exit_code == 0
    ids = item_ids(ws_root)
    _, uses = current(ws_root)
    by_source = {e.source_item_key: e for e in uses if e.kind == "uses"}
    for locator, (item_id, version) in ids.items():
        [ev] = by_source[f"item:{item_id}"].backed_by  # the duplicate is one link
        assert (ev.text, ev.locator, ev.item_version_id, ev.via_ocr) == (
            "of",
            locator,
            version,
            False,
        )
    quotes = [e for e in uses if e.kind == "quotes"]
    assert len(quotes) == 2
    assert {e.backed_by[0].locator for e in quotes} == set(ids)
    # The link points at the record's own evidence row; nothing is copied.
    assert q(ws_root, "SELECT count(*) AS n FROM edge_evidence")[0]["n"] == 4
    [report] = json.loads(cli("inspect", "--workspace", str(ws_root), "--json").stdout)[
        "workspaces"
    ]
    assert {r["kind"]: r["backed"] for r in report["graph"] if r["table"] == "edge"} == {
        "uses": 2,
        "quotes": 2,
    }
    ws = open_workspace(ws_root)
    try:
        with pytest.raises(sqlite3.IntegrityError, match="never modified"):
            ws.conn.execute("UPDATE edge_evidence SET evidence_id = evidence_id")
    finally:
        ws.close()


def test_backing_an_edge_with_evidence_the_payload_lacks_fails_the_run(cli, ws_root, backed):
    res = run(cli, ws_root, backed, "quote", "mode=elsewhere")
    assert res.exit_code == 1, res.output
    [failed] = q(ws_root, "SELECT error FROM runs WHERE step = 'backedrecipe.quote'")
    assert "backed_by evidence the payload does not carry" in failed["error"]
    assert q(ws_root, "SELECT count(*) AS n FROM edges")[0]["n"] == 0
