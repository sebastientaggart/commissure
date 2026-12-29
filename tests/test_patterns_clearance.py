"""Unit and evidence-resolution tests for `commissure.patterns.clearance`."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Literal

import pytest
from pydantic import BaseModel, ConfigDict, ValidationError

from commissure.api import Evidence, Item, Source
from commissure.evidence import resolve
from commissure.patterns import (
    DEFAULT_MODALS,
    DEFAULT_REPLACEMENT_PHRASES,
    Action,
    Anchor,
    Finding,
    Flat,
    Obligation,
    Precedent,
    PrecedentStatus,
    ReplacementClaim,
    find_obligations,
    find_replacement_claims,
    lines_of,
    precedent,
    resolve_currency,
    rollup,
)
from commissure.patterns.clearance import RollupStatus, Severity

GM_RE = re.compile(r"\b(GM)-(\d{2})-(\d{2})\b")


def _gm_key(m: re.Match[str]) -> str:
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"


def _make_item(
    text: str,
    *,
    locator: str = "draft.pdf",
    item_version_id: int = 10,
    extracted_text_id: int = 100,
    structure: dict | None = None,
    upstream: dict | None = None,
) -> Item:
    return Item(
        key=f"corpus:{locator}",
        item_version_id=item_version_id,
        locator=locator,
        role="draft",
        bytes_hash="00" * 32,
        size_bytes=len(text),
        path=Path(locator),
        source=Source(name="corpus", uri="/tmp/corpus"),
        text=text,
        structure=structure,
        parser="default",
        extracted_text_id=extracted_text_id,
        upstream=upstream or {},
    )


def _flat(text: str, *, locator: str = "draft.pdf", structure: dict | None = None) -> Flat:
    item = _make_item(text, locator=locator, structure=structure)
    return Flat.of(lines_of(text, structure), item=item)


def test_guidance_memorandum_synthetic_repro() -> None:
    """Issue #37 synthetic repro: precedent row, replacement claim, and obligations."""
    draft_text = (
        "Follow the reporting steps in GM-22-07. "
        "This memorandum updates GM-23-02. "
        "Grantees must keep records for three years (2 CFR 200.334). "
        "Grantees must submit a quarterly wage survey. "
        "Grantees must submit the survey by the date set out in this section. "
        "States must report enrollment monthly."
    )
    flat = _flat(draft_text, locator="GM-25-04.pdf")

    # 1. Obligations: parsed citation anchors only; "section" keyword never counts; no subject gap.
    obligations = find_obligations(flat)
    assert len(obligations) == 4
    assert [o.anchored for o in obligations] == [True, False, False, False]
    assert obligations[0].sentence == "Grantees must keep records for three years (2 CFR 200.334)."
    assert obligations[0].modal == "must"
    assert obligations[0].negated is False
    assert [(a.kind, a.key) for a in obligations[0].anchors] == [("cfr", "2 CFR 200.334")]
    assert isinstance(obligations[0].anchors[0], Anchor)
    assert obligations[0].anchors[0].evidence.text == "2 CFR 200.334"
    assert obligations[1].sentence == "Grantees must submit a quarterly wage survey."
    # "by the date set out in this section." must NOT anchor on the word "section".
    assert (
        obligations[2].sentence
        == "Grantees must submit the survey by the date set out in this section."
    )
    assert obligations[2].anchors == ()
    # Both "Grantees must" and "States must" are caught when subjects is None.
    assert obligations[3].sentence == "States must report enrollment monthly."
    assert obligations[3].evidence.text == "States must report enrollment monthly."

    # 2. Replacement claim on GM-23-02, not in formal supersessions.
    claims = find_replacement_claims(flat, issuance=GM_RE, key=_gm_key, formal=frozenset())
    assert len(claims) == 1
    assert claims[0].target_key == "GM-23-02"
    assert claims[0].formal is False
    assert claims[0].matched_by == "issuance"
    assert claims[0].phrase == "updates"
    assert claims[0].sentence == "This memorandum updates GM-23-02."
    assert claims[0].evidence.text == "This memorandum updates GM-23-02."

    # 3. Precedent row for GM-22-07 superseded by GM-24-06 before GM-25-04 was issued.
    sup_item = _make_item(
        "This memorandum supersedes GM-22-07.",
        locator="GM-24-06.pdf",
        item_version_id=20,
        extracted_text_id=200,
    )
    sup_ev = Evidence.span(sup_item, 0, len(sup_item.text), kind="supersession")
    cite_pos = flat.text.index("GM-22-07")
    _, cited_ev = flat.span_evidence(cite_pos, cite_pos + len("GM-22-07"), kind="citation")

    @dataclass
    class Edge:
        source_key: str
        kind: str
        target_key: str
        effective_date: date | None
        evidence: list[Evidence]

    edges = [Edge("GM-24-06", "supersedes", "GM-22-07", date(2024, 11, 7), [sup_ev])]
    curr = resolve_currency("GM-22-07", [Action("GM-24-06", "supersedes", date(2024, 11, 7))])
    row = precedent(
        "GM-22-07",
        "guidance",
        cited_ev,
        citing_key="GM-25-04",
        citing_date=date(2025, 10, 20),
        currency=curr,
        edges=edges,
        held="present",
    )
    assert row.status == "superseded"
    assert row.by == "GM-24-06"
    assert row.effective_date == date(2024, 11, 7)
    assert row.lineage == "superseded_at_issuance"
    assert row.freshness_trap is False
    assert row.counter_evidence == sup_ev


def test_solicitation_repro_custom_anchors_negation_and_subjects() -> None:
    """Issue #37 solicitation repro: custom anchor pattern, negation, and subject filter."""
    text = (
        "The Offeror shall provide a staffing plan (Section L.4.2). "
        "The Offeror shall not exceed 20 pages. "
        "The Agency must evaluate proposals promptly."
    )
    flat = _flat(text, locator="rfp.pdf")
    section_anchor = ("section", re.compile(r"\bSection\s+([A-Z]\.\d+(?:\.\d+)*)\b"))
    offeror_re = re.compile(r"\bthe offeror\b", re.I)

    obs = find_obligations(flat, subjects=offeror_re, anchors=[section_anchor])
    assert len(obs) == 2
    assert obs[0].anchored is True
    assert [(a.kind, a.key) for a in obs[0].anchors] == [("section", "L.4.2")]
    assert obs[0].negated is False
    assert obs[0].subject == "The Offeror"

    assert obs[1].anchored is False
    assert obs[1].modal == "shall not"
    assert obs[1].negated is True
    assert obs[1].subject == "The Offeror"


def test_find_obligations_edge_cases_wraps_skip_compounds_and_custom_canonicalizer() -> None:
    assert DEFAULT_MODALS.search("Grantees are required to file.") is not None
    raw = (
        "  Boilerplate header: readers must consult counsel.  \n"
        "  The office must notify grantees, and grantees\n"
        "    are required to file under GM-22-\n"
        "    07 and 42 U.S.C. 671.  \n"
        "  Grantees are not required to attend the optional webinar.  \n"
        "  This guidance cannot create binding rules and may not apply everywhere.  \n"
    )
    flat = _flat(raw, locator="wrapped.pdf")
    obs = find_obligations(
        flat,
        subjects=re.compile(r"\bgrantees?\b", re.I),
        anchors=[
            ("guidance", GM_RE, _gm_key),
            ("usc", re.compile(r"\b(\d{1,2})\s*U\.S\.C\.\s*(\d+)\b")),
        ],
        skip=re.compile(r"^Boilerplate header:", re.I),
    )
    # Boilerplate skipped; "are not required to", "cannot", "may not" ignored;
    # compound sentence matches on the second modal where "grantees" precedes "are required to".
    assert len(obs) == 1
    ob = obs[0]
    assert ob.modal == "are required to"
    assert ob.negated is False
    assert ob.subject == "grantees"
    assert [(a.kind, a.key) for a in ob.anchors] == [
        ("guidance", "GM-22-07"),
        ("usc", "42 U.S.C. 671"),
    ]
    # Evidence span maps cleanly back to the wrapped original characters.
    assert ob.anchors[0].evidence.text == "GM-22-\n    07"
    assert not ob.evidence.text.startswith(" ")

    # Object after modal does NOT match subjects ("The office must notify grantees.").
    obj_flat = _flat("The office must notify grantees within ten days.")
    assert find_obligations(obj_flat, subjects=re.compile(r"\bgrantees?\b", re.I)) == []

    # Flat without an Item raises loudly.
    no_item_flat = Flat.of(lines_of("Grantees must file."))
    with pytest.raises(ValueError, match="Item"):
        find_obligations(no_item_flat)


def test_find_replacement_claims_formal_flag_passive_titles_and_non_claims() -> None:
    assert DEFAULT_REPLACEMENT_PHRASES.search("as a replacement for GM-23-02") is not None
    text = (
        "Follow the reporting steps in GM-22-07. "
        "See GM-22-07 for updates on enrollment. "
        "Grantees must submit quarterly updates under GM-22-07. "
        "Grantees must update records under GM-22-07. "
        "Unlike GM-22-07, this memorandum updates GM-23-02. "
        "Issued as a replacement for GM-23-05. "
        "GM-21-01 is replaced by this memorandum. "
        "This notice updates Enrollment Procedures. "
        "GM-25-04 is updated annually."
    )
    flat = _flat(text, locator="GM-25-04.pdf")
    claims = find_replacement_claims(
        flat,
        issuance=GM_RE,
        key=_gm_key,
        formal=frozenset({"GM-23-05"}),
        titles={"GM-20-09": "Enrollment Procedures."},
        self_key="GM-25-04",
    )
    summary = [(c.target_key, c.formal, c.matched_by) for c in claims]
    assert summary == [
        ("GM-23-02", False, "issuance"),
        ("GM-23-05", True, "issuance"),
        ("GM-21-01", False, "issuance"),
        ("GM-20-09", False, "title"),
    ]

    # When both issuance number and title appear in the same sentence, emit one issuance claim.
    both_flat = _flat("This memorandum replaces GM-20-09 (Enrollment Procedures).")
    both = find_replacement_claims(
        both_flat,
        issuance=GM_RE,
        key=_gm_key,
        formal=frozenset(),
        titles={"GM-20-09": "Enrollment Procedures"},
    )
    assert [(c.target_key, c.matched_by) for c in both] == [("GM-20-09", "issuance")]

    with pytest.raises(ValueError, match="Item"):
        find_replacement_claims(
            Flat.of(lines_of("This memorandum updates GM-23-02.")),
            issuance=GM_RE,
            key=_gm_key,
            formal=frozenset(),
        )


def test_precedent_covers_all_statuses_withdrawn_absent_actors_and_freshness_trap() -> None:
    draft = _make_item("See DOC-A and DOC-B.", locator="draft.pdf")
    cite_a = Evidence.span(draft, 4, 9, kind="citation")
    action_doc = _make_item(
        "DOC-A is withdrawn effective April 12, 2018.",
        locator="DOC-X.pdf",
        item_version_id=30,
        extracted_text_id=300,
    )
    wd_ev = Evidence.span(action_doc, 0, len(action_doc.text), kind="withdrawal")

    @dataclass
    class Edge:
        source_key: str
        kind: str
        target_key: str
        effective_date: date | None
        evidence: Evidence

    # 1. Withdrawn authority (#38) with freshness trap and unheld target ("absent").
    wd_curr = resolve_currency(
        "DOC-A",
        [Action("DOC-X", "withdraws", date(2018, 4, 12))],
        freshness_date=date(2020, 1, 1),
    )
    wd_edge = Edge("DOC-X", "withdraws", "DOC-A", date(2018, 4, 12), wd_ev)
    p_wd = precedent(
        "DOC-A",
        "guidance",
        cite_a,
        citing_key="DRAFT-1",
        citing_date=date(2025, 1, 1),
        currency=wd_curr,
        edges=[wd_edge],
        held="absent",
    )
    assert p_wd.status == "withdrawn"
    assert p_wd.held == "absent"
    assert p_wd.by == "DOC-X"
    assert p_wd.lineage == "superseded_at_issuance"
    assert p_wd.freshness_trap is True
    assert p_wd.counter_evidence == wd_ev

    # 2. Deciding actor citing the authority it withdrew: lineage is None, no trap.
    p_actor = precedent(
        "DOC-A",
        "guidance",
        cite_a,
        citing_key="DOC-X",
        citing_date=date(2018, 4, 12),
        currency=wd_curr,
        edges=[wd_edge],
        held="present",
    )
    assert p_actor.lineage is None
    assert p_actor.freshness_trap is False

    # 3. No currency action: "in_effect" when present, "absent" when not held; amended kept.
    amended = resolve_currency("DOC-A", [Action("DOC-Y", "amends", date(2022, 1, 1))])
    p_ok = precedent(
        "DOC-A",
        "guidance",
        cite_a,
        citing_key="DRAFT-1",
        citing_date=date(2025, 1, 1),
        currency=amended,
        edges=[],
        held="present",
    )
    assert (p_ok.status, p_ok.amended, p_ok.by, p_ok.lineage, p_ok.counter_evidence) == (
        "in_effect",
        True,
        None,
        None,
        None,
    )
    p_abs = precedent(
        "DOC-A",
        "guidance",
        cite_a,
        citing_key="DRAFT-1",
        citing_date=date(2025, 1, 1),
        currency=None,
        edges=[],
        held="absent",
    )
    assert (p_abs.status, p_abs.amended) == ("absent", False)

    # 4. Unknown held value fails loudly.
    with pytest.raises(ValueError, match="held"):
        precedent(
            "DOC-A",
            "guidance",
            cite_a,
            citing_key="DRAFT-1",
            citing_date=None,
            currency=None,
            edges=[],
            held="unknown",  # type: ignore[arg-type]
        )


def test_finding_rollup_subclassing_and_core_evidence_resolution() -> None:
    structure = {
        "blocks": [
            {
                "kind": "page",
                "start": 0,
                "end": 100,
                "page": 2,
                "flags": ["ocr"],
                "confidence": 94.0,
            }
        ]
    }
    draft_text = (
        "Follow GM-22-07. This memorandum updates GM-23-02. "
        "Grantees must keep records (2 CFR 200.334)."
    )
    # Upstream resolved counter-evidence from a consumed stage.
    upstream_counter = Evidence(
        kind="supersession",
        item_version_id=20,
        extracted_text_id=200,
        start=0,
        end=18,
        text="supersedes GM-22-07",
        page=1,
        locator="GM-24-06.pdf",
        via_ocr=False,
        confidence=None,
    )

    class UpstreamRecord(BaseModel):
        model_config = ConfigDict(extra="forbid")
        evidence: Evidence

    draft = _make_item(
        draft_text,
        locator="GM-25-04.pdf",
        structure=structure,
        upstream={"currency": UpstreamRecord(evidence=upstream_counter)},
    )
    flat = Flat.of(lines_of(draft_text, structure), item=draft)
    obs = find_obligations(flat)
    claims = find_replacement_claims(flat, issuance=GM_RE, key=_gm_key, formal=frozenset())

    cite_start = draft_text.index("GM-22-07")
    cite_ev = Evidence.span(draft, cite_start, cite_start + len("GM-22-07"), kind="citation")

    class CustomPrecedent(Precedent):
        status: Literal[PrecedentStatus, "obsolete"]

    class CustomFinding(Finding):
        code: Literal["superseded_citation", "informal_replacement", "note"]

    class ClearancePayload(BaseModel):
        model_config = ConfigDict(extra="forbid")
        precedents: list[CustomPrecedent]
        findings: list[CustomFinding]
        obligations: list[Obligation]
        claims: list[ReplacementClaim]
        status: RollupStatus

    prec = CustomPrecedent(
        cited_key="GM-22-07",
        cited_kind="guidance",
        cited_at=cite_ev,
        held="present",
        status="obsolete",
        counter_evidence=upstream_counter,
    )
    f_err = CustomFinding(
        code="superseded_citation",
        severity="error",
        summary="Draft cites superseded GM-22-07.",
        evidence=cite_ev,
        counter_evidence=upstream_counter,
        recommended_edit="Replace GM-22-07 with GM-24-06.",
        refs=["Section 2", "Q&A 4"],
    )
    f_warn = CustomFinding(
        code="informal_replacement",
        severity="warning",
        summary="Prose updates GM-23-02 without formal supersession.",
        evidence=claims[0].evidence,
    )
    f_info = CustomFinding(
        code="note",
        severity="info",
        summary="Anchored obligation checked.",
        evidence=obs[0].evidence,
    )

    sev: Severity = f_err.severity
    assert sev == "error"
    assert rollup([f_info, f_warn, f_err]) == "action_required"
    assert rollup([f_info, f_warn]) == "review_recommended"
    assert rollup([f_info]) == "ready"
    assert rollup([]) == "ready"

    @dataclass
    class BadFinding:
        severity: str

    with pytest.raises(ValueError, match="unknown finding severity"):
        rollup([f_err, BadFinding("critical")])

    # extra="forbid" enforced on every model and round-trip works (anchored @property excluded).
    with pytest.raises(ValidationError):
        Finding(
            code="x",
            severity="info",
            summary="s",
            evidence=cite_ev,
            extra_field="nope",  # type: ignore[call-arg]
        )
    assert Obligation.model_validate(obs[0].model_dump(mode="json")) == obs[0]

    payload = ClearancePayload(
        precedents=[prec],
        findings=[f_err, f_warn, f_info],
        obligations=obs,
        claims=claims,
        status=rollup([f_err, f_warn, f_info]),
    )
    doc, rows = resolve(payload, draft)
    pointers = {r["pointer"]: r for r in rows}

    # Every Evidence across Precedent, Finding, Obligation (and Anchor), and ReplacementClaim
    # must be found, checked, and resolved by core.
    assert "/precedents/0/cited_at" in pointers
    assert "/precedents/0/counter_evidence" in pointers
    assert "/findings/0/evidence" in pointers
    assert "/findings/0/counter_evidence" in pointers
    assert "/findings/1/evidence" in pointers
    assert "/findings/2/evidence" in pointers
    assert "/obligations/0/evidence" in pointers
    assert "/obligations/0/anchors/0/evidence" in pointers
    assert "/claims/0/evidence" in pointers

    assert pointers["/findings/0/evidence"]["copied"] is False
    assert pointers["/findings/0/evidence"]["page"] == 2
    assert pointers["/findings/0/evidence"]["via_ocr"] is True
    assert pointers["/findings/0/evidence"]["confidence"] == 94.0
    assert pointers["/findings/0/counter_evidence"]["copied"] is True
    assert doc["obligations"][0]["anchors"][0]["evidence"]["locator"] == "GM-25-04.pdf"


def test_clearance_defensive_edge_cases() -> None:
    # Empty text produces empty lists.
    empty = _flat("   \n  ")
    assert find_obligations(empty) == []
    assert find_replacement_claims(empty, issuance=GM_RE, key=_gm_key) == []

    # Zero-group anchor falls back to m.group(0); duplicate citations in one sentence deduplicate.
    dup_flat = _flat(
        "Offerors must satisfy REQ-101 and verify REQ-101. Offerors shall never omit REQ-102."
    )
    obs = find_obligations(dup_flat, anchors=[("req", re.compile(r"\bREQ-\d+\b"))])
    assert len(obs) == 2
    assert [(a.kind, a.key) for a in obs[0].anchors] == [("req", "REQ-101")]
    assert obs[1].negated is True and obs[1].modal == "shall never"

    with pytest.raises(ValueError, match="anchor entry"):
        find_obligations(dup_flat, anchors=[("bad",)])  # type: ignore[list-item]

    # Multiple targets after one phrase; passive=None disables passive; blank titles skipped.
    multi = _flat("This notice replaces GM-23-02 and GM-23-03. GM-21-01 is replaced.")
    claims = find_replacement_claims(
        multi,
        issuance=GM_RE,
        key=_gm_key,
        titles={"GM-00-00": "  . "},
        passive=None,
    )
    assert [c.target_key for c in claims] == ["GM-23-02", "GM-23-03"]

    # Generator edges work for both deciding_actors and deciding_edge in precedent().
    draft = _make_item("See GM-22-07.", locator="draft.pdf")
    cite = Evidence.span(draft, 4, 12, kind="citation")
    sup = _make_item(
        "Supersedes GM-22-07.",
        locator="GM-24-06.pdf",
        item_version_id=21,
        extracted_text_id=201,
    )
    sup_ev = Evidence.span(sup, 0, len(sup.text), kind="supersession")

    @dataclass
    class Edge:
        source_key: str
        kind: str
        target_key: str
        effective_date: date | None
        evidence: list[Evidence]

    curr = resolve_currency("GM-22-07", [Action("GM-24-06", "supersedes", date(2024, 11, 7))])
    gen = (e for e in [Edge("GM-24-06", "supersedes", "GM-22-07", date(2024, 11, 7), [sup_ev])])
    p = precedent(
        "GM-22-07",
        "guidance",
        cite,
        citing_key="GM-25-04",
        citing_date=date(2025, 10, 20),
        currency=curr,
        edges=gen,
        held="present",
    )
    assert p.counter_evidence == sup_ev
    assert p.lineage == "superseded_at_issuance"
