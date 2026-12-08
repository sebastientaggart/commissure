"""`commissure.patterns.graph_view`: rows to the nodes and edges `graph.js` draws."""

from __future__ import annotations

import json
import re

from commissure.evidence import Evidence
from commissure.graph import EdgeRow, EntityRow
from commissure.patterns.graph_view import graph_elements, graph_html


def _entity(kind, key, *, stage="r.a", stale=False, **attributes) -> EntityRow:
    return EntityRow(
        entity_id=0,
        kind=kind,
        key=key,
        attributes=attributes,
        item_version_ids=(1,),
        stage=stage,
        subject_key="item:1",
        outcome_id=1,
        run_id=1,
        stale=stale,
    )


def _edge(
    kind, *, source, target=None, unresolved=None, evidence=None, stale=False, backed_by=()
) -> EdgeRow:
    def entity(value):
        return value if isinstance(value, tuple) else None

    def item(value):
        return value if isinstance(value, str) else None

    return EdgeRow(
        edge_id=0,
        kind=kind,
        source_entity_key=entity(source),
        source_item_key=item(source),
        target_entity_key=entity(target),
        target_item_key=item(target),
        target_unresolved=unresolved,
        weight=None,
        evidence=evidence,
        item_version_ids=(1,),
        stage="r.a",
        subject_key="item:1",
        outcome_id=1,
        run_id=1,
        stale=stale,
        backed_by=backed_by,
    )


def test_rows_become_one_node_per_identity_and_one_edge_per_link():
    entities = [
        _entity("topic", "budget", name="Budget"),
        _entity("topic", "budget", stage="r.b", stale=True, name="ignored", owner="x"),
    ]
    edges = [
        _edge("about", source="item:1", target=("topic", "budget"), evidence="the levy"),
        _edge("about", source="item:1", target=("topic", "budget"), evidence="the levy"),
        _edge("about", source="item:1", target=("topic", "budget"), evidence="taxes", stale=True),
        _edge("cites", source="item:1", unresolved="ref 12(b)"),
        _edge("about", source="item:2", target=("topic", "parking")),  # filtered out above
    ]
    out = graph_elements(entities, edges, labels={"item:1": "c01.html"}, links={"item:1": "/x"})
    nodes = {n["id"]: n for n in out["nodes"]}

    budget = next(n for n in out["nodes"] if n["kind"] == "topic" and n["label"] == "Budget")
    assert budget["stale"] is True  # one stale row makes the node stale
    assert budget["stages"] == ["r.a", "r.b"]
    assert budget["attributes"] == {"name": "Budget", "owner": "x"}  # first value wins

    assert nodes["i:item:1"]["label"] == "c01.html" and nodes["i:item:1"]["url"] == "/x"
    assert nodes["i:item:2"]["label"] == "item:2"  # no label given: the key
    assert nodes["u:ref 12(b)"]["group"] == "unresolved"
    parking = next(n for n in out["nodes"] if n["label"] == "parking")
    assert parking["group"] == "entity" and parking["kind"] == "topic"

    about = [e for e in out["edges"] if e["source"] == "i:item:1" and e["kind"] == "about"]
    assert len(about) == 1
    assert about[0]["count"] == 3
    assert about[0]["evidence"] == ["the levy", "taxes"]
    assert about[0]["stale"] is True
    assert len(out["edges"]) == 3
    ids = set(nodes)
    assert all(e["source"] in ids and e["target"] in ids for e in out["edges"])


def test_an_entity_key_that_looks_like_another_kind_stays_its_own_node():
    out = graph_elements(
        [_entity("item", "1"), _entity("topic", "item:1")],
        [_edge("about", source="item:1", target=("topic", "item:1"))],
    )
    assert len(out["nodes"]) == 3


def test_graph_html_keeps_hostile_labels_inside_the_data():
    label = "</script><script>alert(1)</script><!--"
    elements = graph_elements([_entity("topic", "t", name=label)], [])
    html = graph_html(elements, element_id="g", max_nodes=50)
    assert html.count("</script>") == 1
    assert "<!--" not in html
    payload = re.search(r'id="g-data">(.*)</script>$', html).group(1)
    assert json.loads(payload) == elements
    assert 'data-max-nodes="50"' in html and 'data-graph="g-data"' in html


def _cited(text, locator, page=None, *, version=7):
    return Evidence(
        kind="quote",
        item_version_id=version,
        extracted_text_id=1,
        start=0,
        end=len(text),
        text=text,
        page=page,
        locator=locator,
        via_ocr=locator.endswith(".pdf"),
    )


def test_checked_evidence_becomes_citations_linked_only_when_asked():
    pdf, html = _cited("the levy", "c21.pdf", 2), _cited("staff", "c04.html", version=8)
    rows = [
        _edge("about", source="item:1", target=("topic", "t"), backed_by=(pdf,)),
        _edge("about", source="item:1", target=("topic", "t"), backed_by=(pdf, html)),
    ]
    [edge] = graph_elements([], rows)["edges"]
    assert edge["cites"] == [
        {"text": "the levy", "locator": "c21.pdf", "page": 2, "ocr": True, "url": None},
        {"text": "staff", "locator": "c04.html", "page": None, "ocr": False, "url": None},
    ]
    [linked] = graph_elements([], rows, original_links=True)["edges"]
    assert [c["url"] for c in linked["cites"]] == [
        "/review/original/7#page=2",
        "/review/html/8",
    ]
