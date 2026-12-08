"""Draw the current graph: entity and edge rows to an interactive Cytoscape view.

``graph_elements`` turns the rows ``ctx.entities()`` / ``ctx.edges()`` (or ``view.*`` in an
``INTERFACE``) return into JSON-safe nodes and edges. ``graph_html`` wraps them in the
markup ``static/graph.js`` draws. Load the scripts with
``render_page(..., scripts=("cytoscape.min.js",))`` in a deliverable or
``Interface(..., scripts=("cytoscape.min.js",))`` in an interface; ``graph.js`` comes with it.

    rows = graph_elements(ctx.entities(), ctx.edges(), labels={item.key: item.locator ...})
    body = graph_html(rows, element_id="authorities")

Rules:

- A node is an entity ``(kind, key)``, an item ``"item:<id>"``, or an unresolved target (its
  raw text). An entity emitted by several outcomes is one node; an edge endpoint the caller
  filtered out of ``entities`` still gets a node, so no edge dangles.
- Rows with the same source, target, and kind are one edge with a ``count``; their evidence
  strings are kept, distinct, up to ``evidence_limit``.
- An entity or edge is stale when any row behind it is stale. Items and unresolved targets
  have no rows of their own; their edges carry the staleness.
- ``labels`` and ``links`` are keyed like the query API: ``(kind, key)`` or ``"item:<id>"``.
  An entity without a label uses its ``label``, ``name``, or ``title`` attribute, then its key;
  an item uses its key. A link is shown as given: pass only URLs the page can open.
- An edge's ``backed_by`` evidence (checked by core, in the payload) becomes its
  ``cites``: quote, file, page, OCR flag, distinct, up to ``evidence_limit``. With
  ``original_links``, each one links to its original on ``commissure serve``'s ``/review``
  pages; leave it off for a file opened without the server.
- Edge ``evidence`` is the recipe's free text, not a checked ``Evidence``; the view says so.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from html import escape
from typing import Any

from commissure.graph import EdgeRow, EntityRow
from commissure.review_page import original_url

NodeKey = tuple[str, str] | str

_LABEL_ATTRIBUTES = ("label", "name", "title")


def _entity_id(kind: str, key: str) -> str:
    return f"e:{json.dumps([kind, key], ensure_ascii=False)}"


def _item_id(key: str) -> str:
    return f"i:{key}"


def _unresolved_id(text: str) -> str:
    return f"u:{text}"


def _entity_label(kind: str, key: str, attributes: Mapping[str, Any]) -> str:
    for name in _LABEL_ATTRIBUTES:
        value = attributes.get(name)
        if isinstance(value, str) and value.strip():
            return value
    return key


def graph_elements(
    entities: Iterable[EntityRow],
    edges: Iterable[EdgeRow],
    *,
    labels: Mapping[NodeKey, str] | None = None,
    links: Mapping[NodeKey, str] | None = None,
    evidence_limit: int = 5,
    original_links: bool = False,
) -> dict[str, Any]:
    """Nodes and edges for ``graph_html``, in first-seen order."""
    labels = labels or {}
    links = links or {}
    nodes: dict[str, dict[str, Any]] = {}

    def entity_node(kind: str, key: str) -> dict[str, Any]:
        node_id = _entity_id(kind, key)
        if node_id not in nodes:
            nodes[node_id] = {
                "id": node_id,
                "label": labels.get((kind, key), key),
                "kind": kind,
                "group": "entity",
                "stale": False,
                "stages": [],
                "attributes": {},
                "url": links.get((kind, key)),
            }
        return nodes[node_id]

    def item_node(key: str) -> dict[str, Any]:
        node_id = _item_id(key)
        if node_id not in nodes:
            nodes[node_id] = {
                "id": node_id,
                "label": labels.get(key, key),
                "kind": "document",
                "group": "item",
                "stale": False,
                "stages": [],
                "attributes": {},
                "url": links.get(key),
            }
        return nodes[node_id]

    def unresolved_node(text: str) -> dict[str, Any]:
        node_id = _unresolved_id(text)
        if node_id not in nodes:
            nodes[node_id] = {
                "id": node_id,
                "label": text,
                "kind": "unresolved",
                "group": "unresolved",
                "stale": False,
                "stages": [],
                "attributes": {},
                "url": None,
            }
        return nodes[node_id]

    def note(node: dict[str, Any], stage: str, stale: bool) -> None:
        if stage not in node["stages"]:
            node["stages"].append(stage)
        node["stale"] = node["stale"] or stale

    for row in entities:
        node = entity_node(row.kind, row.key)
        for name, value in row.attributes.items():
            node["attributes"].setdefault(name, value)
        if (row.kind, row.key) not in labels:
            node["label"] = _entity_label(row.kind, row.key, node["attributes"])
        note(node, row.stage, row.stale)

    merged: dict[tuple[str, str, str], dict[str, Any]] = {}
    for row in edges:
        if row.source_entity_key is not None:
            source = entity_node(*row.source_entity_key)
        else:
            source = item_node(row.source_item_key or "")
        if row.target_entity_key is not None:
            target = entity_node(*row.target_entity_key)
        elif row.target_item_key is not None:
            target = item_node(row.target_item_key)
        else:
            target = unresolved_node(row.target_unresolved or "")
        key = (source["id"], target["id"], row.kind)
        edge = merged.get(key)
        if edge is None:
            edge = merged[key] = {
                "id": f"x{len(merged)}",
                "source": source["id"],
                "target": target["id"],
                "kind": row.kind,
                "count": 0,
                "weight": None,
                "evidence": [],
                "cites": [],
                "stale": False,
                "stages": [],
            }
        edge["count"] += 1
        for ev in row.backed_by:
            cite = {
                "text": ev.text,
                "locator": ev.locator,
                "page": ev.page,
                "ocr": bool(ev.via_ocr),
                "url": original_url(ev.item_version_id, ev.locator or "", ev.page)
                if original_links
                else None,
            }
            if cite not in edge["cites"] and len(edge["cites"]) < evidence_limit:
                edge["cites"].append(cite)
        if row.weight is not None:
            edge["weight"] = (edge["weight"] or 0.0) + row.weight
        text = (row.evidence or "").strip()
        if text and text not in edge["evidence"] and len(edge["evidence"]) < evidence_limit:
            edge["evidence"].append(text)
        edge["stale"] = edge["stale"] or row.stale
        if row.stage not in edge["stages"]:
            edge["stages"].append(row.stage)

    return {"nodes": list(nodes.values()), "edges": list(merged.values())}


def _script_json(value: Any) -> str:
    """JSON that cannot end its `<script>` element or open a comment inside it."""
    text = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def graph_html(
    elements: Mapping[str, Any],
    *,
    element_id: str = "graph",
    max_nodes: int = 300,
    label: str = "Graph of entities and the links between them",
) -> str:
    """The container ``graph.js`` draws into, with the elements inline as JSON.

    Above ``max_nodes`` the first view shows the most connected nodes and asks for a
    search. Without JavaScript the container says how many nodes and edges it holds.
    A plain ``str`` of HTML: concatenate it into an interface fragment, or pass it through
    ``| safe`` in a Jinja template (``str + Markup`` would escape the other side).
    """
    data_id = f"{element_id}-data"
    n_nodes = len(elements.get("nodes", ()))
    n_edges = len(elements.get("edges", ()))
    return (
        f'<div class="graph-view" id="{escape(element_id)}" data-graph="{escape(data_id)}"'
        f' data-max-nodes="{int(max_nodes)}" aria-label="{escape(label)}">'
        f'<p class="muted">{n_nodes} nodes and {n_edges} edges. The interactive view needs'
        " JavaScript.</p></div>"
        f'<script type="application/json" id="{escape(data_id)}">'
        f"{_script_json(dict(elements))}</script>"
    )
