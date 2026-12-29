"""Clearance checks for a draft read against a corpus of authorities.

Builds on ``commissure.patterns.citations``, ``currency``, and ``text`` to supply the
domain-neutral layer shared by clearance and compliance-matrix recipes:

- ``find_obligations``: duty-imposing sentences ("must", "shall", "shall not", "is/are
  required to") anchored only by parsed citations — never prose keywords like "section" or
  "Act".
- ``find_replacement_claims``: prose claiming the draft replaces or updates an earlier
  issuance, annotated with whether the target is already in the draft's formal
  supersessions.
- ``precedent``: one precedent-table row from what ``resolve_currency`` and ``lineage``
  decided, including the deciding action's counter-evidence when present.
- ``Finding`` and ``rollup``: coded, graded findings (the unit a reviewer samples) and the
  per-target clearance status.

Every model that carries ``Evidence`` is a frozen Pydantic ``BaseModel`` with
``extra="forbid"``, because core's ``evidence.find`` walks ``BaseModel`` instances (not
dataclasses) when checking and indexing payload pointers. Recipes embed these models
directly or subclass them to narrow ``Finding.code`` or extend ``Precedent.status``.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from commissure.evidence import Evidence
from commissure.patterns.citations import FEDERAL_CITATION_PATTERNS, canonical_citation
from commissure.patterns.currency import (
    Currency,
    LineageVerdict,
    deciding_actors,
    deciding_edge,
    lineage,
)
from commissure.patterns.text import Flat, sentence_bounds

# Longer negated forms come before bare modals so "must not" / "shall not" match as one.
# Deliberately excludes "is not required to" (optionality, not a prohibition) and epistemic
# modals ("may not", "cannot") that false-positive on non-binding guidance disclaimers.
DEFAULT_MODALS: re.Pattern[str] = re.compile(
    r"\b(?:must\s+(?:not|never)|shall\s+(?:not|never)|must|shall|(?:is|are)\s+required\s+to)\b",
    re.I,
)
_NEGATED_RE: re.Pattern[str] = re.compile(r"\b(?:not|never|no|prohibited)\b", re.I)

# Active replacement/update phrases that signal an informal supersession in prose.
# Lookahead after "updates"/"updating" skips noun uses like "updates under GM-23-02" or
# "updates on enrollment", and requiring "to/of/for" after bare "update" skips infinitives
# like "must update records under GM-23-02".
DEFAULT_REPLACEMENT_PHRASES: re.Pattern[str] = re.compile(
    r"\b(?:"
    r"replacement\s+(?:for|of)"
    r"|in\s+place\s+of"
    r"|takes?\s+the\s+place\s+of"
    r"|replaces|replacing"
    r"|update\s+(?:to|of|for)"
    r"|(?:updates|updating)(?!\s+(?:under|in|on|from|by|per|for|pursuant\s+to|required\s+by)\b)"
    r")\b",
    re.I,
)
DEFAULT_PASSIVE_REPLACEMENT_PHRASES: re.Pattern[str] = re.compile(
    r"\b(?:is|are|was|were|has\s+been|have\s+been|will\s+be)\s+(?:replaced|updated)\b",
    re.I,
)

_FEDERAL_CITATION_KINDS: frozenset[str] = frozenset(
    {"cfr", "usc", "public_law", "fed_reg", "stat", "court_case", "docket"}
)
_CURRENCY_STATUSES: frozenset[str] = frozenset(
    {"superseded", "superseded_external", "stayed", "withdrawn", "vacated"}
)
_SEVERITIES: frozenset[str] = frozenset({"error", "warning", "info"})

AnchorPattern = (
    tuple[str, re.Pattern[str]] | tuple[str, re.Pattern[str], Callable[[re.Match[str]], str]]
)

PrecedentStatus = Literal[
    "in_effect",
    "superseded",
    "superseded_external",
    "stayed",
    "withdrawn",
    "vacated",
    "absent",
]
Severity = Literal["error", "warning", "info"]
RollupStatus = Literal["action_required", "review_recommended", "ready"]


# --- models --------------------------------------------------------------------------------


class Anchor(BaseModel):
    """One parsed citation anchoring an obligation statement in the same sentence."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: str
    key: str
    evidence: Evidence


class Obligation(BaseModel):
    """One duty-imposing sentence and every parsed citation anchoring it."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    sentence: str
    evidence: Evidence
    modal: str
    negated: bool
    subject: str | None = None
    anchors: tuple[Anchor, ...] = ()

    @property
    def anchored(self) -> bool:
        return bool(self.anchors)


class ReplacementClaim(BaseModel):
    """Prose claiming a draft replaces or updates an earlier issuance."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    target_key: str
    phrase: str
    formal: bool
    matched_by: Literal["issuance", "title"]
    sentence: str
    evidence: Evidence


class Precedent(BaseModel):
    """One cited authority in a draft's precedent table, with currency and lineage."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    cited_key: str
    cited_kind: str
    cited_at: Evidence
    held: Literal["present", "absent"]
    status: PrecedentStatus
    by: str | None = None
    effective_date: date | None = None
    amended: bool = False
    flags: tuple[str, ...] = ()
    lineage: LineageVerdict | None = None
    freshness_trap: bool = False
    counter_evidence: Evidence | None = None


class Finding(BaseModel):
    """One coded, graded clearance finding — the unit a reviewer samples."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    code: str = Field(min_length=1)
    severity: Severity
    summary: str
    evidence: Evidence
    counter_evidence: Evidence | None = None
    recommended_edit: str | None = None
    refs: list[str] = Field(default_factory=list)


# --- helpers -------------------------------------------------------------------------------


def _trimmed_sentence(text: str, start: int, end: int) -> tuple[int, int]:
    """Return ``sentence_bounds`` stripped of leading/trailing whitespace.

    ``sentence_bounds`` starts on the space after the preceding sentence's period; trimming
    before ``Flat.span_evidence`` keeps the checked span tight to the sentence characters.
    """
    s, e = sentence_bounds(text, start, end)
    while s < e and text[s].isspace():
        s += 1
    while e > s and text[e - 1].isspace():
        e -= 1
    return s, e


def _normalize_space(text: str) -> str:
    return " ".join(text.split())


def _sentence_evidence(flat: Flat, s: int, e: int, kind: str) -> tuple[str, Evidence]:
    """Build ``(sentence, Evidence.span)`` for already-trimmed sentence bounds ``[s, e)``."""
    assert flat.item is not None
    item_start, item_end = flat.item_span(s, e)
    return flat.text[s:e], Evidence.span(flat.item, item_start, item_end, kind=kind)


def _canonical_anchor(
    kind: str,
    match: re.Match[str],
    canonicalizer: Callable[[re.Match[str]], str] | None,
) -> str:
    if canonicalizer is not None:
        return canonicalizer(match)
    if kind in _FEDERAL_CITATION_KINDS:
        return canonical_citation(kind, match)
    if match.lastindex == 1:
        return match.group(1)
    return match.group(0)


def _unpack_anchor(
    entry: AnchorPattern,
) -> tuple[str, re.Pattern[str], Callable[[re.Match[str]], str] | None]:
    if len(entry) == 2:
        kind, pat = entry
        return kind, pat, None
    if len(entry) == 3:
        kind, pat, key_fn = entry
        return kind, pat, key_fn
    raise ValueError(f"anchor entry must be (kind, pattern[, canonicalizer]), got {entry!r}")


# --- obligation detector -------------------------------------------------------------------


def find_obligations(
    flat: Flat,
    *,
    modals: re.Pattern[str] = DEFAULT_MODALS,
    subjects: re.Pattern[str] | None = None,
    anchors: Sequence[AnchorPattern] = FEDERAL_CITATION_PATTERNS,
    skip: re.Pattern[str] | None = None,
    evidence_kind: str = "obligation",
    anchor_evidence_kind: str = "anchor",
) -> list[Obligation]:
    """Find duty-imposing sentences in ``flat`` and every parsed citation anchoring each.

    - Anchors are parsed matches of ``anchors``, never prose keywords ("section", "Act").
      Each entry in ``anchors`` is ``(kind, pattern)`` or ``(kind, pattern, canonicalizer)``.
    - When ``subjects`` is ``None`` (default), every duty sentence is returned regardless of
      subject. When provided, only sentences with a ``subjects`` match preceding the modal
      are kept (preventing objects after the modal from matching).
    - Sentences matching ``skip`` are ignored. At most one ``Obligation`` is emitted per
      sentence.
    """
    if flat.item is None:
        raise ValueError("find_obligations needs a Flat built with an Item")
    unpacked_anchors = [_unpack_anchor(entry) for entry in anchors]

    out: list[Obligation] = []
    seen_sentences: set[tuple[int, int]] = set()
    for m in modals.finditer(flat.text):
        s, e = _trimmed_sentence(flat.text, m.start(), m.end())
        if s >= e or (s, e) in seen_sentences:
            continue
        sentence_text = flat.text[s:e]
        if skip is not None and skip.search(sentence_text):
            seen_sentences.add((s, e))
            continue

        subject: str | None = None
        if subjects is not None:
            preceding = list(subjects.finditer(flat.text, s, m.start()))
            if not preceding:
                # Don't mark (s, e) seen yet: a later modal in a compound sentence may have
                # a matching subject before it.
                continue
            subject = _normalize_space(preceding[-1].group(0))

        seen_sentences.add((s, e))
        display_sentence, sent_ev = _sentence_evidence(flat, s, e, evidence_kind)

        raw_anchors: list[tuple[int, int, str, str]] = []
        for kind, pat, key_fn in unpacked_anchors:
            for am in pat.finditer(flat.text, s, e):
                ckey = _canonical_anchor(kind, am, key_fn)
                raw_anchors.append((am.start(), am.end(), kind, ckey))
        raw_anchors.sort(key=lambda r: (r[0], r[1]))

        found_anchors: list[Anchor] = []
        seen_anchor_keys: set[tuple[str, str]] = set()
        for a_start, a_end, kind, ckey in raw_anchors:
            if (kind, ckey) in seen_anchor_keys:
                continue
            seen_anchor_keys.add((kind, ckey))
            item_start, item_end = flat.item_span(a_start, a_end)
            found_anchors.append(
                Anchor(
                    kind=kind,
                    key=ckey,
                    evidence=Evidence.span(
                        flat.item, item_start, item_end, kind=anchor_evidence_kind
                    ),
                )
            )

        modal_text = _normalize_space(m.group(0))
        out.append(
            Obligation(
                sentence=display_sentence,
                evidence=sent_ev,
                modal=modal_text,
                negated=bool(_NEGATED_RE.search(modal_text)),
                subject=subject,
                anchors=tuple(found_anchors),
            )
        )
    return out


# --- replacement-claim detector ------------------------------------------------------------


def _compile_titles(titles: Mapping[str, str] | None) -> list[tuple[str, re.Pattern[str]]]:
    if not titles:
        return []
    compiled: list[tuple[str, re.Pattern[str]]] = []
    for target_key, raw_title in titles.items():
        cleaned = raw_title.strip().rstrip(".,;:")
        if not cleaned:
            continue
        compiled.append((target_key, re.compile(rf"(?<!\w){re.escape(cleaned)}(?!\w)", re.I)))
    return compiled


def find_replacement_claims(
    flat: Flat,
    *,
    issuance: re.Pattern[str],
    key: Callable[[re.Match[str]], str],
    formal: Collection[str] = frozenset(),
    titles: Mapping[str, str] | None = None,
    self_key: str | None = None,
    phrases: re.Pattern[str] = DEFAULT_REPLACEMENT_PHRASES,
    passive: re.Pattern[str] | None = DEFAULT_PASSIVE_REPLACEMENT_PHRASES,
    evidence_kind: str = "replacement_claim",
) -> list[ReplacementClaim]:
    """Find prose claiming the draft replaces or updates an earlier issuance.

    Matches active replacement phrases followed by an issuance (or title when ``titles``
    maps ``canonical_key -> title``) in the same sentence, plus passive constructions
    (``<issuance> is replaced/updated``). Each returned claim carries ``formal`` indicating
    whether ``target_key`` is in ``formal``.
    """
    if flat.item is None:
        raise ValueError("find_replacement_claims needs a Flat built with an Item")
    formal_set = frozenset(formal)
    title_patterns = _compile_titles(titles)

    # Deduplicate per (sentence_span, target_key), preferring an issuance match over a title
    # match when both appear in the same sentence.
    candidates: dict[
        tuple[tuple[int, int], str],
        tuple[int, Literal["issuance", "title"], str],
    ] = {}

    def record(
        span: tuple[int, int],
        target_key: str,
        pos: int,
        matched_by: Literal["issuance", "title"],
        phrase: str,
    ) -> None:
        if self_key is not None and target_key == self_key:
            return
        slot = (span, target_key)
        prev = candidates.get(slot)
        if prev is None or (prev[1] == "title" and matched_by == "issuance"):
            candidates[slot] = (pos, matched_by, phrase)

    def scan_window(span: tuple[int, int], start: int, end: int, phrase: str) -> None:
        if start >= end:
            return
        for im in issuance.finditer(flat.text, start, end):
            record(span, key(im), im.start(), "issuance", phrase)
        for target_key, tpat in title_patterns:
            for tm in tpat.finditer(flat.text, start, end):
                record(span, target_key, tm.start(), "title", phrase)

    for pm in phrases.finditer(flat.text):
        s, e = _trimmed_sentence(flat.text, pm.start(), pm.end())
        if s < e:
            scan_window((s, e), pm.end(), e, _normalize_space(pm.group(0)))

    if passive is not None:
        for pm in passive.finditer(flat.text):
            s, e = _trimmed_sentence(flat.text, pm.start(), pm.end())
            if s < e:
                scan_window((s, e), s, pm.start(), _normalize_space(pm.group(0)))

    ordered = sorted(candidates.items(), key=lambda kv: (kv[0][0][0], kv[1][0]))
    out: list[ReplacementClaim] = []
    for (span, target_key), (_pos, matched_by, phrase) in ordered:
        display_sentence, sent_ev = _sentence_evidence(flat, span[0], span[1], evidence_kind)
        out.append(
            ReplacementClaim(
                target_key=target_key,
                phrase=phrase,
                formal=target_key in formal_set,
                matched_by=matched_by,
                sentence=display_sentence,
                evidence=sent_ev,
            )
        )
    return out


# --- precedent & findings ------------------------------------------------------------------


def _first_evidence(edge: Any) -> Evidence | None:
    if edge is None:
        return None
    raw = getattr(edge, "evidence", None)
    if isinstance(raw, Evidence):
        return raw
    if isinstance(raw, Iterable) and not isinstance(raw, (str, bytes)):
        for entry in raw:
            if isinstance(entry, Evidence):
                return entry
    return None


def precedent(
    cited_key: str,
    cited_kind: str,
    cited_at: Evidence,
    *,
    citing_key: str,
    citing_date: date | None,
    currency: Currency | None,
    edges: Iterable[Any],
    held: Literal["present", "absent"],
) -> Precedent:
    """Build one precedent-table row from what ``resolve_currency`` and ``lineage`` decided.

    When ``currency`` carries a deciding status (``superseded``, ``superseded_external``,
    ``stayed``, ``withdrawn``, ``vacated``), that status wins even when ``held == "absent"``
    (a held document can still act on an unheld authority). Otherwise ``held == "present"``
    resolves to ``"in_effect"`` and ``held == "absent"`` to ``"absent"``.
    """
    if held not in ("present", "absent"):
        raise ValueError(f"held must be 'present' or 'absent', got {held!r}")

    if currency is not None and currency.status is not None:
        if currency.status not in _CURRENCY_STATUSES:
            raise ValueError(f"unknown currency status: {currency.status!r}")
        edge_list = list(edges)
        actors = deciding_actors(edge_list, cited_key, currency.by, currency.effective_date)
        lin = lineage(
            citing_key,
            citing_date,
            action_date=currency.effective_date,
            flags=currency.flags,
            actors=actors,
        )
        decider = deciding_edge(edge_list, cited_key, currency.by)
        return Precedent(
            cited_key=cited_key,
            cited_kind=cited_kind,
            cited_at=cited_at,
            held=held,
            status=currency.status,  # type: ignore[arg-type]
            by=currency.by,
            effective_date=currency.effective_date,
            amended=currency.amended,
            flags=tuple(currency.flags),
            lineage=lin.verdict,
            freshness_trap=lin.freshness_trap,
            counter_evidence=_first_evidence(decider),
        )

    status: PrecedentStatus = "in_effect" if held == "present" else "absent"
    return Precedent(
        cited_key=cited_key,
        cited_kind=cited_kind,
        cited_at=cited_at,
        held=held,
        status=status,
        amended=currency.amended if currency is not None else False,
        flags=tuple(currency.flags) if currency is not None else (),
    )


def rollup(findings: Iterable[Any]) -> RollupStatus:
    """Summarize findings into a per-target clearance status.

    Any ``error`` requires action; else any ``warning`` recommends review; no findings or
    only ``info`` findings are ``ready``. Unknown severities raise ``ValueError``.
    """
    severities = {f.severity for f in findings}
    unknown = sorted(severities - _SEVERITIES)
    if unknown:
        raise ValueError(f"unknown finding severity: {unknown}")
    if "error" in severities:
        return "action_required"
    if "warning" in severities:
        return "review_recommended"
    return "ready"
