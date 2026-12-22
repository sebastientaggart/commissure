"""Verdict log: seeded samples of declared checks, append-only verdicts, honest error rates.

A **check** is a question about one kind of result. A recipe declares its checks on a
stage (`Stage(checks=(Check("/quotes/*", "..."),))`) over payload fields by JSON Pointer
pattern, where `*` matches any array index or object key; core declares the parse checks
in `PARSE_CHECKS` over the page evidence in `evidence_review`. A check's id is
`<stage>:<pattern>` (`stance:/quotes/*`, `parse:unreadable_pages`).

A **sample** is a seeded random draw of a check's instances from the stage's current,
complete, fresh records; its seed, population, and instances are recorded. A **verdict**
is a reviewer's answer (`correct`, `wrong`, `unclear`) on one instance. Samples,
instances, and verdicts are append-only; the latest verdict on an instance counts.

Only sampled instances count toward a rate. Spot checks (`spot`) are recorded and
reported, but kept out of every rate, because a hand-picked instance says nothing about
the population. An earlier verdict on an identical instance (same check, subject,
pointer or page, and value) is shown with the instance and never counted for it. For a
check over `Evidence`, identical means the same kind, locator, original bytes, extracted
text, span, page, and quote — not the text-row id, so a same-text reparse under a new
parser version still carries.

Writes here skip the workspace lock (`AGENTS.md`, "Human-verifiable results"): they touch
only the review tables, are append-only, and rely on SQLite's own write locking, so a
reviewer can work while a long run holds the workspace.
"""

from __future__ import annotations

import hashlib
import json
import math
import random
import sqlite3
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from rich.console import Console
from rich.markup import escape
from rich.table import Table

from commissure.inspect import (
    _item_detail,
    _outcome_evidence,
    _outcome_item_versions,
    format_ocr_trust,
)
from commissure.runner import canonical as _canonical
from commissure.staleness import (
    describe_sample_state,
    describe_staleness,
    sample_states,
    stage_staleness,
)
from commissure.workspace import (
    BLOBS_DIR,
    DB_NAME,
    MIGRATIONS,
    BlobStore,
    WorkspaceError,
    connect,
    open_readonly_workspace,
    schema_mismatch,
    transaction,
    utc_now,
)

if TYPE_CHECKING:
    from commissure.recipes import Recipe

ANSWERS = ("correct", "wrong", "unclear")
Z95 = 1.959963984540054  # two-sided 95% normal quantile

# Core checks over parse page evidence (`evidence_review`, origin 'parse'), by kind.
PARSE_CHECKS = {
    "parse:unreadable_pages": "Is this page unreadable to a person: no text a reader could use?",
    "parse:ocr_pages": "Is the recognised text of this page faithful to what the page shows?",
}


class ReviewError(ValueError):
    """A review request that cannot be honoured as asked (a usage error)."""


@dataclass(frozen=True)
class Check:
    """A declared question about every payload value matching `pattern` in a stage's records."""

    pattern: str
    question: str

    def __post_init__(self) -> None:
        if not isinstance(self.pattern, str) or not self.pattern.startswith("/"):
            raise ValueError(f"check pattern {self.pattern!r} must be a JSON Pointer ('/...')")
        if any(token == "" for token in self.pattern.split("/")[1:]):
            raise ValueError(f"check pattern {self.pattern!r} has an empty segment")
        if not isinstance(self.question, str) or not self.question.strip():
            raise ValueError(f"check {self.pattern!r} needs a question")


@dataclass(frozen=True)
class Instance:
    outcome_id: int
    run_id: int
    stage: str
    subject_key: str
    pointer: str | None  # recipe checks
    page: int | None  # parse checks
    value_hash: str


def _hash(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode()).hexdigest()


def _hashable_evidence(
    ev: Mapping[str, Any], *, bytes_hash: str, text_hash: str | None
) -> dict[str, Any]:
    """What an Evidence value contributes to instance identity.

    Row ids (`item_version_id`, `extracted_text_id`) and OCR resolution (`via_ocr`,
    `confidence`) are left out: a reparse that reproduces the same text must not change
    the identity of an identical quote (#19).
    """
    return {
        "kind": ev.get("kind"),
        "locator": ev.get("locator"),
        "bytes_hash": bytes_hash,
        "text_hash": text_hash,
        "start": ev.get("start"),
        "end": ev.get("end"),
        "page": ev.get("page"),
        "text": ev.get("text"),
    }


def _evidence_meta(conn: sqlite3.Connection, outcome_id: int) -> dict[str, tuple[str, str | None]]:
    """JSON Pointer → (bytes_hash, text_hash) for every evidence row of the outcome's record."""
    return {
        r["pointer"]: (r["bytes_hash"], r["text_hash"])
        for r in conn.execute(
            "SELECT e.pointer, v.bytes_hash, t.text_hash"
            " FROM outcomes o"
            " JOIN evidence e ON e.record_id = o.record_id"
            " JOIN item_versions v ON v.id = e.item_version_id"
            " LEFT JOIN extracted_text t ON t.id = e.extracted_text_id"
            " WHERE o.id = ?",
            (outcome_id,),
        )
    }


def _for_hash(value: Any, pointer: str, meta: Mapping[str, tuple[str, str | None]]) -> Any:
    """Reduce a payload value for identity hashing; evidence becomes `_hashable_evidence`."""
    if pointer in meta and isinstance(value, dict):
        bytes_hash, text_hash = meta[pointer]
        return _hashable_evidence(value, bytes_hash=bytes_hash, text_hash=text_hash)
    if isinstance(value, dict):
        return {k: _for_hash(v, f"{pointer}/{_escape(str(k))}", meta) for k, v in value.items()}
    if isinstance(value, list):
        return [_for_hash(v, f"{pointer}/{i}", meta) for i, v in enumerate(value)]
    return value


def _instance_identity(conn: sqlite3.Connection, instance: sqlite3.Row | Mapping[str, Any]) -> str:
    """Identity of a review instance, recomputed from its outcome so old and new hashes match.

    Parse checks already hash content (kind, page, bytes); their stored `value_hash` stands.
    Recipe checks recompute so evidence verdicts recorded before the hash change still carry.
    """
    if instance["page"] is not None:
        return instance["value_hash"]
    row = conn.execute(
        "SELECT r.payload FROM outcomes o JOIN records r ON r.id = o.record_id WHERE o.id = ?",
        (instance["outcome_id"],),
    ).fetchone()
    if row is None or row["payload"] is None or instance["pointer"] is None:
        return instance["value_hash"]
    value = value_at(json.loads(row["payload"]), instance["pointer"])
    meta = _evidence_meta(conn, instance["outcome_id"])
    return _hash(_for_hash(value, instance["pointer"], meta))


def _unescape(token: str) -> str:
    return token.replace("~1", "/").replace("~0", "~")


def _escape(token: str) -> str:
    return token.replace("~", "~0").replace("/", "~1")


def match(document: Any, pattern: str) -> list[tuple[str, Any]]:
    """Every `(pointer, value)` in `document` that `pattern` selects, in document order."""
    found: list[tuple[str, Any]] = [("", document)]
    for token in (_unescape(t) for t in pattern.split("/")[1:]):
        step: list[tuple[str, Any]] = []
        for pointer, value in found:
            if token == "*":
                children = (
                    list(enumerate(value))
                    if isinstance(value, list)
                    else list(value.items())
                    if isinstance(value, dict)
                    else []
                )
            elif isinstance(value, dict) and token in value:
                children = [(token, value[token])]
            elif (
                isinstance(value, list)
                and token.isascii()
                and token.isdigit()
                and int(token) < len(value)
            ):
                children = [(token, value[int(token)])]
            else:
                children = []
            step.extend((f"{pointer}/{_escape(str(k))}", v) for k, v in children)
        found = step
    return found


def value_at(document: Any, pointer: str) -> Any:
    value = document
    for token in (_unescape(t) for t in pointer.split("/")[1:]):
        value = value[int(token)] if isinstance(value, list) else value[token]
    return value


# --- checks and populations ---------------------------------------------------------


def checks(recipe: Recipe | None) -> dict[str, dict[str, Any]]:
    """Every check by id: the core parse checks, plus the recipe's when one is given."""
    out = {
        cid: {
            "id": cid,
            "stage": None,
            "pattern": None,
            "kind": cid.split(":", 1)[1],
            "question": q,
        }
        for cid, q in PARSE_CHECKS.items()
    }
    for short, stage in recipe.stages.items() if recipe is not None else ():
        for check in stage.checks:
            cid = f"{short}:{check.pattern}"
            out[cid] = {
                "id": cid,
                "stage": short,
                "pattern": check.pattern,
                "kind": None,
                "question": check.question,
            }
    return out


def _resolve(recipe: Recipe | None, check_id: str) -> dict[str, Any]:
    known = checks(recipe)
    if check_id not in known:
        hint = "" if recipe is not None else " (recipe checks need --recipe)"
        raise ReviewError(f"unknown check {check_id!r}{hint}; known: {', '.join(sorted(known))}")
    return known[check_id]


def _stage_evidence_meta(
    conn: sqlite3.Connection, stage: str, subject_keys: set[str] | None = None
) -> dict[int, dict[str, tuple[str, str | None]]]:
    """Batch-load `outcome_id -> {pointer: (bytes_hash, text_hash)}` in one SQL query."""
    where = "co.stage = ?"
    params: list[Any] = [stage]
    if subject_keys is not None:
        if not subject_keys:
            return {}
        ordered = sorted(subject_keys)
        where += f" AND co.subject_key IN ({','.join('?' * len(ordered))})"
        params.extend(ordered)
    out: dict[int, dict[str, tuple[str, str | None]]] = {}
    for r in conn.execute(
        "SELECT co.outcome_id, e.pointer, v.bytes_hash, t.text_hash"
        " FROM current_outcomes co"
        " JOIN evidence e ON e.record_id = co.record_id"
        " JOIN item_versions v ON v.id = e.item_version_id"
        " LEFT JOIN extracted_text t ON t.id = e.extracted_text_id"
        f" WHERE {where}",
        params,
    ):
        out.setdefault(r["outcome_id"], {})[r["pointer"]] = (r["bytes_hash"], r["text_hash"])
    return out


def _check_stage_ready(conn: sqlite3.Connection, recipe: Recipe, short: str) -> str:
    """Verify `short` has a finished, fresh snapshot and return its qualified name."""
    full = recipe.stage_name(short)
    latest = conn.execute(
        "SELECT id, status, remaining FROM runs WHERE step = ? ORDER BY id DESC LIMIT 1", (full,)
    ).fetchone()
    if latest is None:
        raise ReviewError(f"stage {short} has never run; nothing to sample")
    # Unfinished as the runner reads it when it resumes: no count, or subjects left. A run
    # that failed its gate has `remaining = 0`, and its snapshot is what the views show.
    if latest["status"] == "running" or latest["remaining"] is None or latest["remaining"] > 0:
        raise ReviewError(
            f"stage {short}'s latest run #{latest['id']} did not finish its scope;"
            f" complete it (run --step {short}) before sampling"
        )
    current_fp = recipe.stage_fps[short]
    rep = stage_staleness(
        conn,
        full,
        current_fp=current_fp,
        current_manifest=recipe.stage_manifests.get(short),
        records_only=True,
    )
    if rep["stale"]:
        causes = describe_staleness(rep)
        raise ReviewError(
            f"{rep['stale']} of {rep['n']} current records of {short} are stale: {causes};"
            f" rerun --step {short} before sampling"
        )
    return full


def population(
    conn: sqlite3.Connection,
    recipe: Recipe | None,
    check_id: str,
    *,
    subject_keys: set[str] | None = None,
) -> list[Instance]:
    """The check's instances, ordered by subject and pointer or page.

    Recipe checks read the stage's current records and refuse an unfinished snapshot or
    stale records: judging outputs the current code no longer produces describes nothing.
    """
    check = _resolve(recipe, check_id)
    if check["kind"] is not None:
        where = "origin = 'parse' AND kind = ?"
        params: list[Any] = [check["kind"]]
        if subject_keys is not None:
            if not subject_keys:
                return []
            ordered = sorted(subject_keys)
            where += f" AND subject_key IN ({','.join('?' * len(ordered))})"
            params.extend(ordered)
        rows = conn.execute(
            f"SELECT outcome_id, run_id, stage, subject_key, page, bytes_hash FROM evidence_review"
            f" WHERE {where} ORDER BY subject_key, stage, page",
            params,
        ).fetchall()
        return [
            Instance(
                r["outcome_id"],
                r["run_id"],
                r["stage"],
                r["subject_key"],
                None,
                r["page"],
                _hash({"kind": check["kind"], "page": r["page"], "bytes": r["bytes_hash"]}),
            )
            for r in rows
        ]
    assert recipe is not None
    full = _check_stage_ready(conn, recipe, check["stage"])
    where, params = "co.stage = ?", [full]
    if subject_keys is not None:
        if not subject_keys:
            return []
        ordered = sorted(subject_keys)
        where += f" AND co.subject_key IN ({','.join('?' * len(ordered))})"
        params.extend(ordered)
    rows = conn.execute(
        f"SELECT co.outcome_id, co.run_id, co.subject_key, r.payload"
        f" FROM current_outcomes co JOIN records r ON r.id = co.record_id"
        f" WHERE {where} ORDER BY co.subject_key",
        params,
    ).fetchall()
    meta_by_outcome = _stage_evidence_meta(conn, full, subject_keys)
    out = []
    for r in rows:
        meta = meta_by_outcome.get(r["outcome_id"], {})
        for pointer, value in match(json.loads(r["payload"]), check["pattern"]):
            out.append(
                Instance(
                    r["outcome_id"],
                    r["run_id"],
                    full,
                    r["subject_key"],
                    pointer,
                    None,
                    _hash(_for_hash(value, pointer, meta)),
                )
            )
    return out


# --- writes (append-only; no workspace lock) -----------------------------------------


def open_for_review(root: Path, *, read_only: bool = False) -> sqlite3.Connection:
    """A connection for review reads or writes; never creates or migrates a workspace."""
    if read_only:
        return open_readonly_workspace(root, "review")
    db_path = root / DB_NAME
    if not db_path.is_file():
        raise WorkspaceError(f"{root} has no {DB_NAME}")
    conn = connect(db_path)
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version != len(MIGRATIONS):
        conn.close()
        raise WorkspaceError(schema_mismatch(root, version, "review"))
    return conn


def _reviewer(reviewer: str | None) -> str:
    if reviewer is None or not reviewer.strip():
        raise ReviewError("a reviewer is required: pass --reviewer or set COMMISSURE_REVIEWER")
    return reviewer.strip()


def sample(
    conn: sqlite3.Connection,
    recipe: Recipe | None,
    check_id: str,
    n: int,
    *,
    reviewer: str | None,
    seed: int | None = None,
) -> dict[str, Any]:
    """Draw and record a seeded random sample of `n` instances (all of them when n >= size)."""
    who = _reviewer(reviewer)
    if n < 1:
        raise ReviewError("--n must be at least 1")
    check = _resolve(recipe, check_id)
    pool = population(conn, recipe, check_id)
    if not pool:
        raise ReviewError(f"check {check_id} matches no instances; nothing to sample")
    if seed is None:
        seed = random.SystemRandom().randrange(1, 2**31)
    chosen = random.Random(seed).sample(pool, min(n, len(pool)))
    now = utc_now()
    with transaction(conn):
        sample_id = conn.execute(
            "INSERT INTO review_samples (check_id, question, snapshot_run_id, seed, population,"
            " n, reviewer, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                check_id,
                check["question"],
                max(i.run_id for i in pool),
                seed,
                len(pool),
                len(chosen),
                who,
                now,
            ),
        ).lastrowid
        _insert_instances(conn, sample_id, check_id, chosen, now)
    return {
        "sample_id": sample_id,
        "check_id": check_id,
        "seed": seed,
        "population": len(pool),
        "n": len(chosen),
        "census": len(chosen) == len(pool),
    }


def _insert_instances(
    conn: sqlite3.Connection, sample_id: int | None, check_id: str, chosen: list[Instance], now: str
) -> list[int]:
    return [
        conn.execute(
            "INSERT INTO review_instances (sample_id, position, check_id, outcome_id, stage,"
            " subject_key, pointer, page, value_hash, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                sample_id,
                position,
                check_id,
                inst.outcome_id,
                inst.stage,
                inst.subject_key,
                inst.pointer,
                inst.page,
                inst.value_hash,
                now,
            ),
        ).lastrowid
        for position, inst in enumerate(chosen, start=1)
    ]


def spot(
    conn: sqlite3.Connection,
    recipe: Recipe | None,
    check_id: str,
    subject_keys: set[str],
    *,
    pointer: str | None,
    page: int | None,
) -> int:
    """Record an ad hoc instance; its verdicts are reported but never counted in a rate."""
    if (pointer is None) == (page is None):
        raise ReviewError("a spot check names exactly one of --pointer (recipe) or --page (parse)")
    pool = population(conn, recipe, check_id, subject_keys=subject_keys)
    hits = [
        i
        for i in pool
        if i.subject_key in subject_keys
        and i.pointer == pointer
        and (page is None or i.page == page)
    ]
    if not hits:
        raise ReviewError(f"check {check_id} has no instance at that subject and {pointer or page}")
    with transaction(conn):
        [instance_id] = _insert_instances(conn, None, check_id, hits[:1], utc_now())
    return instance_id


def record(
    conn: sqlite3.Connection,
    instance_id: int,
    answer: str,
    *,
    reviewer: str | None,
    note: str | None = None,
) -> int:
    who = _reviewer(reviewer)
    if answer not in ANSWERS:
        raise ReviewError(f"answer must be one of {', '.join(ANSWERS)}; got {answer!r}")
    if (
        conn.execute("SELECT 1 FROM review_instances WHERE id = ?", (instance_id,)).fetchone()
        is None
    ):
        raise ReviewError(f"no review instance {instance_id}")
    with transaction(conn):
        return conn.execute(
            "INSERT INTO verdicts (instance_id, answer, note, reviewer, created_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (instance_id, answer, note.strip() if note and note.strip() else None, who, utc_now()),
        ).lastrowid


# --- reads -------------------------------------------------------------------------


_LATEST = (
    "SELECT v.* FROM verdicts v WHERE v.id = (SELECT max(v2.id) FROM verdicts v2"
    " WHERE v2.instance_id = v.instance_id)"
)


def pending(conn: sqlite3.Connection, sample_id: int | None = None) -> int | None:
    """The next sampled instance without a verdict: oldest sample first, in drawn order."""
    if (
        sample_id is not None
        and not conn.execute("SELECT 1 FROM review_samples WHERE id = ?", (sample_id,)).fetchone()
    ):
        raise ReviewError(f"no sample {sample_id}")
    row = conn.execute(
        "SELECT i.id FROM review_instances i"
        " WHERE i.sample_id IS NOT NULL AND (? IS NULL OR i.sample_id = ?)"
        " AND NOT EXISTS (SELECT 1 FROM verdicts v WHERE v.instance_id = i.id)"
        " ORDER BY i.sample_id, i.position LIMIT 1",
        (sample_id, sample_id),
    ).fetchone()
    return row[0] if row else None


def describe(
    conn: sqlite3.Connection, root: Path, instance_id: int, recipe: Recipe | None = None
) -> dict[str, Any]:
    """An instance with its question, the judged value, earlier verdicts, and its evidence
    (the `inspect --subject` view of its subject, narrowed to the instance)."""
    row = conn.execute(
        "SELECT i.*, s.question AS sample_question, s.n AS sample_n, r.payload"
        " FROM review_instances i LEFT JOIN review_samples s ON s.id = i.sample_id"
        " JOIN outcomes o ON o.id = i.outcome_id LEFT JOIN records r ON r.id = o.record_id"
        " WHERE i.id = ?",
        (instance_id,),
    ).fetchone()
    if row is None:
        raise ReviewError(f"no review instance {instance_id}")
    declared = checks(recipe).get(row["check_id"])
    question = row["sample_question"] or (
        declared["question"] if declared else "(question unavailable: pass --recipe)"
    )
    blobs = BlobStore(root / BLOBS_DIR)
    items = [
        _item_detail(conn, blobs, v, texts=False)
        for v in _outcome_item_versions(conn, row["outcome_id"])
    ]
    if row["pointer"] is not None:
        value = value_at(json.loads(row["payload"]), row["pointer"])
        evidence = _outcome_evidence(conn, row["outcome_id"], root=root, under=row["pointer"])
    else:
        value = {"page": row["page"]}
        evidence = _outcome_evidence(conn, row["outcome_id"], root=root, parse_page=row["page"])
    earlier = [
        {k: r[k] for k in ("answer", "note", "reviewer", "created_at", "sample_id", "instance_id")}
        for r in _earlier_answers(conn, row)
    ]
    current = conn.execute(
        "SELECT * FROM verdicts WHERE instance_id = ? ORDER BY id DESC LIMIT 1", (instance_id,)
    ).fetchone()
    return {
        "instance_id": instance_id,
        "sample_id": row["sample_id"],
        "position": row["position"],
        "sample_n": row["sample_n"],
        "check_id": row["check_id"],
        "question": question,
        "stage": row["stage"],
        "subject_key": row["subject_key"],
        "pointer": row["pointer"],
        "page": row["page"],
        "value": value,
        "verdict": dict(current) if current else None,
        "earlier_verdicts": earlier,
        "evidence": evidence,
        "originals": [
            {
                k: item[k]
                for k in (
                    "key",
                    "item_version_id",
                    "locator",
                    "original_path",
                    "original_status",
                    "blob_path",
                )  # fmt: skip
            }
            | {"pages": [p for p in item["pages"] if row["page"] in (None, p["page"])]}
            for item in items
        ],
    }


def _earlier_answers(conn: sqlite3.Connection, instance: sqlite3.Row) -> list[sqlite3.Row]:
    """Latest verdicts on other instances identical to `instance` (check, subject, value).

    Identity is recomputed from each outcome's payload so evidence hashed under an older
    scheme (with text-row ids) still matches an identical quote after a reparse.
    """
    target = _instance_identity(conn, instance)
    return [
        row
        for row in conn.execute(
            f"SELECT v.id AS verdict_id, v.answer, v.note, v.reviewer, v.created_at,"
            f" i.sample_id, i.id AS instance_id, i.outcome_id, i.pointer, i.page, i.value_hash"
            f" FROM ({_LATEST}) v JOIN review_instances i ON i.id = v.instance_id"
            " WHERE i.check_id = ? AND i.subject_key = ? AND i.pointer IS ? AND i.page IS ?"
            " AND i.id != ? ORDER BY v.id",
            (
                instance["check_id"],
                instance["subject_key"],
                instance["pointer"],
                instance["page"],
                instance["id"],
            ),
        ).fetchall()
        if _instance_identity(conn, row) == target
    ]


def sample_instances(conn: sqlite3.Connection, sample_id: int) -> list[dict[str, Any]]:
    """A sample's instances in drawn order, each with its latest verdict and earlier answers."""
    if not conn.execute("SELECT 1 FROM review_samples WHERE id = ?", (sample_id,)).fetchone():
        raise ReviewError(f"no sample {sample_id}")
    out = []
    for inst in conn.execute(
        f"SELECT i.*, v.answer, v.note, v.reviewer AS verdict_reviewer"
        f" FROM review_instances i LEFT JOIN ({_LATEST}) v ON v.instance_id = i.id"
        " WHERE i.sample_id = ? ORDER BY i.position",
        (sample_id,),
    ).fetchall():
        earlier = _earlier_answers(conn, inst)
        out.append(
            {
                "instance_id": inst["id"],
                "position": inst["position"],
                "subject_key": inst["subject_key"],
                "pointer": inst["pointer"],
                "page": inst["page"],
                "answer": inst["answer"],
                "note": inst["note"],
                "earlier_answers": sorted({e["answer"] for e in earlier}),
            }
        )
    return out


def carry(conn: sqlite3.Connection, sample_id: int, *, reviewer: str | None) -> dict[str, int]:
    """Record, as this reviewer's own verdicts, the earlier answers on identical instances.

    This is the reviewer confirming in bulk, so it counts; it is never done implicitly.
    Only pending instances whose earlier verdicts all agree are carried; each verdict's
    note names the verdicts it confirms. Instances with conflicting earlier answers are
    left pending and counted in `conflicting`.
    """
    who = _reviewer(reviewer)
    if not conn.execute("SELECT 1 FROM review_samples WHERE id = ?", (sample_id,)).fetchone():
        raise ReviewError(f"no sample {sample_id}")
    carried = conflicting = 0
    now = utc_now()
    with transaction(conn):
        for inst in conn.execute(
            "SELECT i.* FROM review_instances i WHERE i.sample_id = ?"
            " AND NOT EXISTS (SELECT 1 FROM verdicts v WHERE v.instance_id = i.id)"
            " ORDER BY i.position",
            (sample_id,),
        ).fetchall():
            earlier = _earlier_answers(conn, inst)
            answers = {e["answer"] for e in earlier}
            if len(answers) > 1:
                conflicting += 1
            if len(answers) != 1:
                continue
            ids = ", ".join(str(e["verdict_id"]) for e in earlier)
            conn.execute(
                "INSERT INTO verdicts (instance_id, answer, note, reviewer, created_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (inst["id"], answers.pop(), f"confirmed earlier verdict(s) {ids}", who, now),
            )
            carried += 1
    return {"carried": carried, "conflicting": conflicting}


def wilson(wrong: int, judged: int, z: float = Z95) -> tuple[float, float] | None:
    """Wilson score interval for the error rate `wrong / judged`; `None` with nothing judged."""
    if judged <= 0:
        return None
    p = wrong / judged
    denom = 1 + z * z / judged
    centre = (p + z * z / (2 * judged)) / denom
    half = z * math.sqrt(p * (1 - p) / judged + z * z / (4 * judged * judged)) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


def report(conn: sqlite3.Connection, recipe: Recipe | None = None) -> dict[str, Any]:
    """Per sample: counts from the latest verdict per instance, rate, Wilson 95% interval.

    The rate is wrong / (correct + wrong); `unclear` and pending instances are reported and
    kept out of it. Spot checks are counted per check, separately, and never rated.
    `snapshot` says whether the sampled outcomes are still current (`staleness.
    sample_states`): a superseded sample's rate describes the run it was drawn from, not
    the current results. Code is compared with `recipe` when given.
    """
    states = sample_states(conn, recipe)
    samples = []
    for s in conn.execute("SELECT * FROM review_samples ORDER BY id").fetchall():
        counts = _answer_counts(conn, "i.sample_id = ?", (s["id"],))
        judged = counts["correct"] + counts["wrong"]
        interval = wilson(counts["wrong"], judged)
        samples.append(
            {
                **dict(s),
                **counts,
                "pending": s["n"] - sum(counts.values()),
                "census": s["n"] == s["population"],
                "rate": counts["wrong"] / judged if judged else None,
                "interval_95": list(interval) if interval else None,
                "snapshot": states.get(s["id"]),
            }
        )
    spot_checks = []
    for (check_id,) in conn.execute(
        "SELECT DISTINCT check_id FROM review_instances WHERE sample_id IS NULL ORDER BY check_id"
    ).fetchall():
        counts = _answer_counts(conn, "i.sample_id IS NULL AND i.check_id = ?", (check_id,))
        spot_checks.append({"check_id": check_id, **counts})
    return {"samples": samples, "spot_checks": spot_checks}


def client_summary(conn: sqlite3.Connection, recipe: Recipe | None = None) -> dict[str, Any]:
    """The review snapshot a deliverable may publish: report fields, reviewers, and lines.

    Frozen at plan time into a stage's input fingerprint when `reads_review=True`. Notes
    stay out; they are not published. An empty review has no lines and invents no rate.
    Each sample keeps `snapshot` (`report`); lines are written for every sample, so a
    recipe that should not publish a superseded sample's rate filters on
    `snapshot["status"]` itself. Code is compared with `recipe` when given.
    """
    rep = report(conn, recipe)
    samples = []
    for s in rep["samples"]:
        reviewers = [
            r[0]
            for r in conn.execute(
                f"SELECT DISTINCT v.reviewer FROM ({_LATEST}) v"
                " JOIN review_instances i ON i.id = v.instance_id"
                " WHERE i.sample_id = ? ORDER BY v.reviewer",
                (s["id"],),
            )
        ]
        reviewed_at = conn.execute(
            f"SELECT max(v.created_at) FROM ({_LATEST}) v"
            " JOIN review_instances i ON i.id = v.instance_id WHERE i.sample_id = ?",
            (s["id"],),
        ).fetchone()[0]
        samples.append({**s, "reviewers": reviewers, "reviewed_at": reviewed_at})
    spot_checks = rep["spot_checks"]
    lines = [_sample_line(s) for s in samples] + [_spot_line(s) for s in spot_checks]
    return {"samples": samples, "spot_checks": spot_checks, "lines": lines}


def _sample_line(s: dict[str, Any]) -> str:
    if s["n"] == s["population"]:
        draw = (
            f"all {s['population']} instances of {s['check_id']} from run"
            f" {s['snapshot_run_id']} (seed {s['seed']})"
        )
    else:
        draw = (
            f"{s['n']} of {s['population']} instances of {s['check_id']} sampled at"
            f" random from run {s['snapshot_run_id']} (seed {s['seed']})"
        )
    parts = [draw, s["question"], f"drawn by {s['reviewer']} on {s['created_at']}"]
    judged = s["correct"] + s["wrong"]
    if judged > 0:
        lo, hi = s["interval_95"]
        parts.append(
            f"{s['wrong']} wrong of {judged} ({s['rate']:.1%}, 95% CI {lo:.1%} to {hi:.1%})"
        )
    else:
        parts.append("none judged")
    if s["unclear"]:
        parts.append(f"{s['unclear']} unclear")
    if s["pending"]:
        parts.append(f"{s['pending']} pending")
    if s["reviewers"]:
        names = ", ".join(s["reviewers"])
        parts.append(f"verdicts by {names} on {s['reviewed_at']}")
    return "; ".join(parts)


def _spot_line(s: dict[str, Any]) -> str:
    return (
        f"spot checks of {s['check_id']}: {s['correct']} correct, {s['wrong']} wrong,"
        f" {s['unclear']} unclear (not rated)"
    )


def _answer_counts(conn: sqlite3.Connection, where: str, params: tuple) -> dict[str, int]:
    counts = dict.fromkeys(ANSWERS, 0)
    for answer, n in conn.execute(
        f"SELECT v.answer, count(*) FROM ({_LATEST}) v"
        f" JOIN review_instances i ON i.id = v.instance_id WHERE {where} GROUP BY v.answer",
        params,
    ):
        counts[answer] = n
    return counts


# --- terminal rendering ---------------------------------------------------------------


def _line(console: Console, text: str) -> None:
    # soft_wrap: a path or link broken across lines can no longer be clicked or copied.
    console.print(text, soft_wrap=True, highlight=False)


def render_checks(console: Console, rows: list[dict[str, Any]]) -> None:
    table = Table("check", "population", "question", title="Checks", title_justify="left")
    for r in rows:
        pop = "-" if r["population"] is None else str(r["population"])
        table.add_row(escape(r["id"]), escape(pop), escape(r["question"]))
    console.print(table)
    for r in rows:
        if r.get("unavailable"):
            _line(console, f"{escape(r['id'])}: {escape(r['unavailable'])}")


def render_instance(console: Console, d: dict[str, Any]) -> None:
    where = (
        f"sample {d['sample_id']}, {d['position']} of {d['sample_n']}"
        if d["sample_id"] is not None
        else "spot check, not counted in any rate"
    )
    _line(console, f"[bold]instance {d['instance_id']}[/bold] ({where})  {escape(d['check_id'])}")
    _line(console, f"  question  {escape(d['question'])}")
    target = d["pointer"] if d["pointer"] is not None else f"page {d['page']}"
    _line(console, f"  subject   {escape(d['subject_key'])}  {escape(target)}")
    _line(console, f"  value     {escape(json.dumps(d['value'], ensure_ascii=False))}")
    for e in d["earlier_verdicts"]:
        note = f": {e['note']}" if e["note"] else ""
        _line(
            console,
            f"  earlier   {escape(e['answer'])} by {escape(e['reviewer'])} on"
            f" {escape(e['created_at'])} (instance {e['instance_id']}){escape(note)}"
            + escape("  [shown only; it does not count here]"),
        )
    for e in d["evidence"]:
        page = f" p. {e['page']}" if e["page"] else ""
        trust = format_ocr_trust(e["via_ocr"], e["confidence"])
        _line(console, f"  evidence  {escape(e['locator'])}{page}{escape(trust)}")
        if e["span_text"] is not None:
            before = " ".join((e["context_before"] or "").split())
            after = " ".join((e["context_after"] or "").split())
            span = " ".join(e["span_text"].split())
            _line(
                console, f"    ...{escape(before)} [bold]{escape(span)}[/bold] {escape(after)}..."
            )
        elif e.get("pruned_at"):
            _line(console, f"    (pruned at {escape(e['pruned_at'])}; check the original)")
        if e["url"]:
            _line(console, f"    {escape(e['url'])}")
    for o in d["originals"]:
        status = "" if o["original_status"] == "present" else f"  [{o['original_status']}]"
        _line(console, f"  original  {escape(o['original_path'] or o['locator'])}{escape(status)}")
        for p in o["pages"]:
            if p["url"]:
                _line(console, f"    {escape(p['url'])}")
    if d["verdict"]:
        v = d["verdict"]
        _line(console, f"  verdict   {escape(v['answer'])} by {escape(v['reviewer'])}")
    else:
        _line(
            console,
            f"  record    commissure review record {d['instance_id']} correct|wrong|unclear"
            + escape(" [--note ...]"),
        )


def render_report(console: Console, rep: dict[str, Any]) -> None:
    table = Table(
        "sample", "check", "run", "seed", "pop", "n", "correct", "wrong", "unclear", "pending",
        "rate", "95% interval", "snapshot", title="Samples", title_justify="left",
    )  # fmt: skip
    for s in rep["samples"]:
        rate = "-" if s["rate"] is None else f"{s['rate']:.1%}"
        ci = s["interval_95"]
        interval = "-" if ci is None else f"{ci[0]:.1%} to {ci[1]:.1%}"
        table.add_row(
            *(
                escape(str(x))
                for x in (
                    s["id"], s["check_id"], s["snapshot_run_id"], s["seed"], s["population"],
                    s["n"], s["correct"], s["wrong"], s["unclear"], s["pending"], rate, interval,
                    describe_sample_state(s.get("snapshot")),
                )
            )
        )  # fmt: skip
    console.print(table)
    if rep["spot_checks"]:
        spot = Table(
            "check", "correct", "wrong", "unclear", title="Spot checks (not rated)",
            title_justify="left",
        )  # fmt: skip
        for s in rep["spot_checks"]:
            spot.add_row(*(escape(str(s[k])) for k in ("check_id", *ANSWERS)))
        console.print(spot)


def iter_checks_with_population(
    conn: sqlite3.Connection, recipe: Recipe | None
) -> Iterator[dict[str, Any]]:
    # Cache per-stage readiness and decoded payloads so N checks on one stage scan once
    # and skip evidence-metadata queries and SHA-256 hashing when only counting instances.
    stage_cache: dict[str, tuple[list[Any] | None, str | None]] = {}
    parse_counts: dict[str, int] | None = None
    for check in checks(recipe).values():
        if check["kind"] is not None:
            if parse_counts is None:
                parse_counts = dict(
                    conn.execute(
                        "SELECT kind, count(*) FROM evidence_review"
                        " WHERE origin = 'parse' GROUP BY kind"
                    ).fetchall()
                )
            yield {**check, "population": parse_counts.get(check["kind"], 0), "unavailable": None}
            continue
        assert recipe is not None
        short = check["stage"]
        if short not in stage_cache:
            try:
                full = _check_stage_ready(conn, recipe, short)
                docs = [
                    json.loads(r[0])
                    for r in conn.execute(
                        "SELECT r.payload FROM current_outcomes co"
                        " JOIN records r ON r.id = co.record_id WHERE co.stage = ?",
                        (full,),
                    )
                ]
                stage_cache[short] = (docs, None)
            except ReviewError as exc:
                stage_cache[short] = (None, str(exc))
        docs, err = stage_cache[short]
        if err is not None or docs is None:
            yield {**check, "population": None, "unavailable": err}
        else:
            size = sum(len(match(doc, check["pattern"])) for doc in docs)
            yield {**check, "population": size, "unavailable": None}
