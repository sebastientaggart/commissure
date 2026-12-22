"""`commissure serve`: the tally, and every comment with the words its result rests on.

A body fragment built from core's `report.css` primitives and `commissure.patterns.html`
(`quote_html`, `bar_list`, `review_summary_html`); core supplies the page shell, the pipeline
steps, and `/review` for grading samples. "How comments connect" draws the graph
(`commissure.patterns.graph_view`; `scripts` loads Cytoscape and core's `graph.js`).
"Comments by topic" is the graph read path: `view.edges` answers which comments raise a topic,
and each edge joins back to its record by item key for the checked quote.
"""

from html import escape

from commissure.api import Interface, InterfaceView
from commissure.patterns.graph_view import graph_elements, graph_html
from commissure.patterns.html import bar_list, quote_html, review_summary_html

BADGE = {"support": "badge-ok", "oppose": "badge-error", None: "badge-warn"}


def _comments_by_topic(view: InterfaceView, topics: list[str]) -> str:
    """One row per topic: the comments whose `about` edge points at it, read from the graph.

    An edge's source is the comment's item key, the same key as its `extract` record, so the
    join needs no locator lookup; the locator shown comes from the record's own Mention.
    Each query reads the workspace afresh, so a run finishing mid-render can leave an edge
    without its record; that comment is left out rather than failing the page.
    """
    records = {r.subject_key: r.payload for r in view.records("extract")}
    rows = []
    for topic in topics:
        edges = view.edges(kind="about", target_key=("topic", topic))
        locators = sorted(
            m.evidence.locator or ""
            for edge in edges
            if edge.source_item_key in records
            for m in records[edge.source_item_key].topics
            if m.topic == topic
        )
        rows.append(
            f"<tr><td><strong>{escape(topic)}</strong></td>"
            f"<td>{escape(', '.join(locators))}</td></tr>"
        )
    return (
        "<section><h2>Comments by topic</h2><table><thead><tr><th>Topic</th>"
        "<th>Raised in</th></tr></thead><tbody>" + "".join(rows) + "</tbody></table></section>"
    )


def _graph(view: InterfaceView) -> str:
    """Comments linked to the topics they raise and the position they state.

    A comment node is labeled with its file name and opens its original; selecting a link
    shows the checked quote it rests on, with a link to that page of the original.
    """
    labels, links = {}, {}
    for rec in view.records("extract"):
        c = rec.payload
        ev = c.position_evidence or next((m.evidence for m in c.topics), None)
        if ev is not None:
            labels[rec.subject_key] = ev.locator or rec.subject_key
            links[rec.subject_key] = view.original_url(ev)
    elements = graph_elements(
        view.entities(), view.edges(), labels=labels, links=links, original_links=True
    )
    return (
        "<section><h2>How comments connect</h2><p>Each comment links to the topics it raises "
        "and the position it states. Select a node or a link to see where it comes from.</p>"
        + graph_html(elements, element_id="comment-graph", label="Comments, topics, positions")
        + "</section>"
    )


def render(view: InterfaceView) -> str:
    tallies = view.records("tally")
    if not tallies:
        return (
            "<section><h2>No results yet</h2><p>Run the pipeline from the steps drawer, "
            "or from a terminal (see README.md):</p><pre>"
            "uv run commissure run --step ingest --source intake/comments --role comment\n"
            "uv run commissure run --step parse\n"
            "uv run commissure run --step extract\n"
            "uv run commissure run --step tally</pre></section>"
        )
    t = tallies[0].payload
    kpis = "".join(
        f'<div class="kpi"><strong>{n}</strong>{escape(label)}</div>'
        for n, label in (
            (t.comments, "Comments read"),
            (t.support, "Support"),
            (t.oppose, "Oppose"),
            (t.no_position, "No stated position"),
            (len(t.set_aside), "Set aside for a person"),
        )
    )
    rows = []
    for rec in sorted(view.records("extract"), key=lambda r: r.subject_key):
        c = rec.payload
        quote = (
            quote_html(c.position_evidence, url=view.original_url(c.position_evidence))
            if c.position_evidence
            else "<em>none found</em>"
        )
        topics = "<br>".join(
            f"<strong>{escape(m.topic)}</strong>: "
            f"{quote_html(m.evidence, url=view.original_url(m.evidence))}"
            for m in c.topics
        )
        rows.append(
            f'<tr><td><span class="badge {BADGE[c.position]}">{escape(c.position or "none")}'
            f"</span></td><td>{quote}</td><td>{topics}</td></tr>"
        )
    set_aside = "".join(
        f"<li>{escape(loc)}: {escape(t.set_aside_reasons[loc])}</li>" for loc in t.set_aside
    )
    return (
        f'<section><h2>Proposal 7 comments</h2><div class="kpis">{kpis}</div></section>'
        f"<section><h2>Topics raised</h2>{bar_list(t.topics.items())}</section>"
        + _graph(view)
        + _comments_by_topic(view, list(t.topics))
        + f"<section><h2>Set aside</h2><ul>{set_aside or '<li>None</li>'}</ul></section>"
        + "<section><h2>Review</h2>"
        + review_summary_html(view.review_report(), review_url="/review")
        + "</section>"
        "<section><h2>Every comment, with its evidence</h2><table data-sortable><thead><tr>"
        "<th>Position</th><th>Stated as</th><th>Topics</th></tr></thead><tbody>"
        + "".join(rows)
        + "</tbody></table></section>"
    )


INTERFACE = Interface(
    title="Proposal 7 public comments",
    subtitle="A Commissure example: fictional comments, deterministic extraction, cited results.",
    render=render,
    scripts=("cytoscape.min.js",),
)
