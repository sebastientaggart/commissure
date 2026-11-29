"""`commissure serve`: the tally, and every comment with the words its result rests on.

A body fragment built from core's `report.css` primitives (`.kpis`, `.chart-bars`, badges);
core supplies the page shell, the pipeline steps, and `/review` for grading samples.
"Comments by topic" is the graph read path: `view.edges` answers which comments raise a
topic, and each edge joins back to its record by item key for the checked quote.
"""

from html import escape

from commissure.api import Interface, InterfaceView

BADGE = {"support": "badge-ok", "oppose": "badge-err", None: "badge-warn"}


def _quote(ev) -> str:
    page = f", page {ev.page}" if ev.page else ""
    where = f'<small class="muted">{escape(ev.locator or "")}{page}</small>'
    return f"&ldquo;{escape(ev.text or '')}&rdquo; {where}"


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
    top = max(t.topics.values(), default=1)
    bars = "".join(
        f'<li><span class="chart-bar-label">{escape(topic)}</span>'
        f'<span class="chart-bar-track"><span class="chart-bar" '
        f'style="width: {100 * n / top:.0f}%"></span></span>'
        f'<span class="chart-bar-value">{n}</span></li>'
        for topic, n in t.topics.items()
    )
    rows = []
    for rec in sorted(view.records("extract"), key=lambda r: r.subject_key):
        c = rec.payload
        quote = _quote(c.position_evidence) if c.position_evidence else "<em>none found</em>"
        topics = "<br>".join(
            f"<strong>{escape(m.topic)}</strong>: {_quote(m.evidence)}" for m in c.topics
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
        f'<section><h2>Topics raised</h2><ul class="chart-bars">{bars}</ul></section>'
        + _comments_by_topic(view, list(t.topics))
        + f"<section><h2>Set aside</h2><ul>{set_aside or '<li>None</li>'}</ul></section>"
        "<section><h2>Every comment, with its evidence</h2><p>Grade a random sample against "
        'the originals at <a href="/review">/review</a>.</p><table data-sortable><thead><tr>'
        "<th>Position</th><th>Stated as</th><th>Topics</th></tr></thead><tbody>"
        + "".join(rows)
        + "</tbody></table></section>"
    )


INTERFACE = Interface(
    title="Proposal 7 public comments",
    subtitle="A Commissure example: fictional comments, deterministic extraction, cited results.",
    render=render,
)
