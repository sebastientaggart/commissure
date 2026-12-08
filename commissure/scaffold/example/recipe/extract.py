"""Item stage: the commenter's position and the topics they raise, as exact quotes.

Deterministic on purpose: a fixed phrase list (AGENTS.md, Domain rules) beats a model
for a form this regular, and every result is a span core checks against the text.

Each topic and position is also a graph row: an `about` edge from the comment to a `topic`
entity and a `states` edge to a `position` entity, so `commissure inspect` and the interface
can ask which comments raise what. The proof stays in the payload: the edge says where the
link came from, the field it mirrors carries the checked span a reviewer grades.
"""

import re

from commissure.api import (
    Diagnostic,
    EdgeSpec,
    EntitySpec,
    Evidence,
    Item,
    RecordEnvelope,
    RunContext,
)

from .schema import Comment, Mention

HEADER = "Public comment on Proposal 7: evening and Sunday hours at the Alder Creek Library"
PHRASES = {
    "support": re.compile(r"\b(I support|I am in favor|Please approve)\b", re.IGNORECASE),
    "oppose": re.compile(r"\b(I oppose|I am against|Please reject)\b", re.IGNORECASE),
}
TOPICS = {
    "evenings": r"\b(evenings?|night)",
    "sundays": r"\b(sundays?|weekends?)\b",
    "cost": r"\b(levy|tax|cost)",
    "staffing": r"\bstaff",
    "students": r"\b(students?|homework)\b",
    "parking": r"\bparking\b",
}


def _graph(item: Item, comment: Comment) -> dict[str, list]:
    """A `topic` entity and an `about` edge per topic, and a `states` edge to the position.

    Each row mirrors a payload field whose `Evidence` core checks; the edge's `evidence` is
    the same quote as text, which the graph view shows when a link is selected.
    """
    entities = [EntitySpec(kind="topic", key=m.topic) for m in comment.topics]
    edges = [
        EdgeSpec(
            kind="about",
            source_item_key=item.key,
            target_entity_key=("topic", m.topic),
            evidence=m.evidence.text,
        )
        for m in comment.topics
    ]
    if comment.position is not None and comment.position_evidence is not None:
        entities.append(EntitySpec(kind="position", key=comment.position))
        edges.append(
            EdgeSpec(
                kind="states",
                source_item_key=item.key,
                target_entity_key=("position", comment.position),
                evidence=comment.position_evidence.text,
            )
        )
    return {"entities": entities, "edges": edges}


def extract(ctx: RunContext, item: Item) -> RecordEnvelope[Comment]:
    text = item.text or ""
    header = text.find(HEADER)
    if header < 0:
        return RecordEnvelope.quarantined(
            "missing_form_header",
            Diagnostic(code="missing_form_header", message="Not on the comment form."),
        )
    body = header + len(HEADER)  # the form's own header names topics; never read from it

    found = {pos: [m for m in rx.finditer(text, body)] for pos, rx in PHRASES.items()}
    if found["support"] and found["oppose"]:
        return RecordEnvelope.quarantined(
            "conflicting_position",
            Diagnostic(
                code="conflicting_position",
                message="States both support and opposition; a person decides.",
            ),
        )
    topics = []
    for topic, pattern in TOPICS.items():
        m = re.compile(pattern, re.IGNORECASE).search(text, body)
        if m:
            topics.append(
                Mention(topic=topic, evidence=Evidence.span(item, *m.span(), kind="topic"))
            )
    for position, matches in found.items():
        if matches:
            first = matches[0]
            comment = Comment(
                position=position,
                position_evidence=Evidence.span(item, *first.span(), kind="position_phrase"),
                topics=topics,
            )
            return RecordEnvelope.valid(comment, **_graph(item, comment))
    comment = Comment(position=None, position_evidence=None, topics=topics)
    return RecordEnvelope.warning(
        comment,
        "no_position_phrase",
        Diagnostic(code="no_position_phrase", message="No support or oppose phrase."),
        **_graph(item, comment),
    )
