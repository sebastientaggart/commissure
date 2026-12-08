"""Why current outcomes are stale, what changed since their snapshot, and what a rerun
means for the review samples drawn from them. Read only; shared by `inspect`, `review`,
and `run`, so every surface names the same causes.

A cause is one of `CAUSES`: `version` (a newer item version), `code` (the stage
fingerprint differs), `params`, or `input` (what the outcome consumed changed upstream).
With a loaded recipe, `code` compares against the recipe as it is now; without one it is
the `code_stale` flag, which only moves when a run registers the recipe's stages. A code
change is named part by part from the run's `stage_manifest` (migration 11): files
changed, added, or removed, the declaration, or code defined in `recipe.py`.

A sample is `current` while every instance's outcome is still its subject's current one
and none is stale, `stale` when they are current but some are stale (the next run of the
stage will replace them), and `superseded` once a run has replaced any of them. A
superseded sample's verdicts still describe the run it was drawn from; they say nothing
about the current one until a new sample is drawn and identical instances are carried.
"""

from __future__ import annotations

import json
import sqlite3
from typing import TYPE_CHECKING, Any

from commissure.runner import _chain

if TYPE_CHECKING:
    from commissure.recipes import Recipe

CAUSES = ("version", "code", "params", "input")


def manifest_diff(old: dict[str, Any] | None, new: dict[str, Any] | None) -> dict[str, Any] | None:
    """What differs between two stage manifests, or `None` when either is unknown."""
    if old is None or new is None:
        return None
    of, nf = old.get("files", {}), new.get("files", {})
    return {
        "declaration": old.get("declaration") != new.get("declaration"),
        "inline": old.get("inline") != new.get("inline"),
        "changed": sorted(k for k in of.keys() & nf.keys() if of[k] != nf[k]),
        "added": sorted(nf.keys() - of.keys()),
        "removed": sorted(of.keys() - nf.keys()),
    }


def describe_change(diff: dict[str, Any] | None, folder: str = "") -> str:
    """`diff` in words: `"recipe/extract.py changed; declaration changed"`."""
    if diff is None:
        return "not recorded for this run"
    prefix = f"{folder}/" if folder else ""
    parts = [f"{prefix}{p} changed" for p in diff["changed"]]
    parts += [f"{prefix}{p} added" for p in diff["added"]]
    parts += [f"{prefix}{p} removed" for p in diff["removed"]]
    if diff["declaration"]:
        parts.append("Stage declaration or schema changed")
    if diff["inline"]:
        parts.append(f"code defined in {prefix}recipe.py changed")
    return "; ".join(parts) or "fingerprint changed"


def _causes(row: sqlite3.Row, current_fp: str | None) -> list[str]:
    code = row["stage_fp"] != current_fp if current_fp is not None else bool(row["code_stale"])
    flags = {
        "version": bool(row["version_stale"]),
        "code": code,
        "params": bool(row["params_stale"]),
        "input": bool(row["input_stale"]),
    }
    return [c for c in CAUSES if flags[c]]


def _recipe_fps(recipe: Recipe | None) -> dict[str, str]:
    if recipe is None:
        return {}
    return {recipe.stage_name(n): fp for n, fp in recipe.stage_fps.items()}


def stage_staleness(
    conn: sqlite3.Connection,
    stage: str,
    *,
    current_fp: str | None = None,
    current_manifest: dict[str, Any] | None = None,
    records_only: bool = False,
) -> dict[str, Any]:
    """Current outcomes of `stage` (qualified name): how many are stale, by cause, and for
    `code`, what changed since the runs that made them. `records_only` counts only
    outcomes with a record (what a sample draws from), not quarantines and skips."""
    rows = conn.execute(
        "SELECT co.run_id, co.stage_fp, co.version_stale, co.code_stale,"
        " co.params_stale, co.input_stale, count(*) AS n, r.stage_manifest"
        " FROM current_outcomes co LEFT JOIN runs r ON r.id = co.run_id WHERE co.stage = ?"
        + (" AND co.record_id IS NOT NULL" if records_only else "")
        + " GROUP BY co.run_id, co.stage_fp, co.version_stale, co.code_stale,"
        " co.params_stale, co.input_stale",
        (stage,),
    ).fetchall()
    by_cause = dict.fromkeys(CAUSES, 0)
    total = 0
    stale = 0
    manifests: dict[str | None, list[int]] = {}
    for row in rows:
        cnt = row["n"]
        total += cnt
        causes = _causes(row, current_fp)
        if causes:
            stale += cnt
        for c in causes:
            by_cause[c] += cnt
        if "code" in causes:
            manifests.setdefault(row["stage_manifest"], []).append(row["run_id"])
    change: dict[str, Any] | None = None
    unrecorded = sorted(set(manifests.pop(None, [])))
    for raw in manifests:
        diff = manifest_diff(json.loads(raw), current_manifest)
        if diff is None:
            continue
        if change is None:
            change = dict(diff)
            continue
        for k in ("declaration", "inline"):
            change[k] = change[k] or diff[k]
        for k in ("changed", "added", "removed"):
            change[k] = sorted(set(change[k]) | set(diff[k]))
    return {
        "stage": stage,
        "n": total,
        "stale": stale,
        "by_cause": by_cause,
        "runs": sorted({r["run_id"] for r in rows}),
        "code_change": change,
        # Runs of code-stale outcomes that predate migration 11 record no manifest.
        "code_change_unrecorded_runs": unrecorded,
        "compared_with": "recipe" if current_fp is not None else "last registered run",
    }


def describe_staleness(report: dict[str, Any]) -> str:
    """`stage_staleness` in words: `"code 21 (recipe/extract.py changed), params 2"`."""
    folder = report["stage"].split(".", 1)[0] if "." in report["stage"] else ""
    parts = []
    for cause in CAUSES:
        n = report["by_cause"][cause]
        if not n:
            continue
        if cause == "code" and report["compared_with"] == "recipe":
            known = report["code_change"]
            detail = describe_change(known, folder) if known is not None else None
            if report["code_change_unrecorded_runs"]:
                runs = ", ".join(str(r) for r in report["code_change_unrecorded_runs"])
                gap = f"not recorded for run {runs}"
                detail = f"{detail}; {gap}" if detail else gap
            parts.append(f"code {n} ({detail})" if detail else f"code {n}")
        else:
            parts.append(f"{cause} {n}")
    return ", ".join(parts)


def sample_states(
    conn: sqlite3.Connection, recipe: Recipe | None = None
) -> dict[int, dict[str, Any]]:
    """Per sample id: whether its instances are still current, and for how long.

    `status` is `current`, `stale`, or `superseded`; `superseded` counts instances whose
    outcome a later run replaced (or whose subject no longer has one), `superseded_by_run`
    is the newest run holding their subjects' current outcomes (None when every subject
    is gone), and `stale_causes` lists why current instances are stale. Recipe stage code
    is compared with `recipe` when given, else with the last registered fingerprint.
    """
    fps = _recipe_fps(recipe)
    instances = conn.execute(
        "SELECT i.id, i.sample_id, i.stage, i.subject_key, i.outcome_id,"
        " EXISTS (SELECT 1 FROM verdicts v WHERE v.instance_id = i.id) AS judged"
        " FROM review_instances i WHERE i.sample_id IS NOT NULL ORDER BY i.id"
    ).fetchall()
    by_stage: dict[str, set[str]] = {}
    for inst in instances:
        by_stage.setdefault(inst["stage"], set()).add(inst["subject_key"])
    current: dict[tuple[str, str], sqlite3.Row] = {}
    for stage, keys in sorted(by_stage.items()):
        ordered_keys = sorted(keys)
        # Filter to sampled subjects so checking 30 verdicts does not scan a 250k-item stage.
        for start in range(0, len(ordered_keys), 500):
            batch = ordered_keys[start : start + 500]
            marks = ",".join("?" * len(batch))
            for row in conn.execute(
                f"SELECT outcome_id, run_id, stage, subject_key, stage_fp, version_stale,"
                f" code_stale, params_stale, input_stale FROM current_outcomes"
                f" WHERE stage = ? AND subject_key IN ({marks})",
                (stage, *batch),
            ):
                current[(row["stage"], row["subject_key"])] = row
    out: dict[int, dict[str, Any]] = {}
    for inst in instances:
        state = out.setdefault(
            inst["sample_id"],
            {
                "status": "current",
                "instances": 0,
                "judged": 0,
                "superseded": 0,
                "superseded_by_run": None,
                "stale": 0,
                "stale_causes": [],
            },
        )
        state["instances"] += 1
        state["judged"] += inst["judged"]
        now = current.get((inst["stage"], inst["subject_key"]))
        if now is None or now["outcome_id"] != inst["outcome_id"]:
            state["superseded"] += 1
            if now is not None:
                state["superseded_by_run"] = max(state["superseded_by_run"] or 0, now["run_id"])
            continue
        causes = _causes(now, fps.get(inst["stage"]))
        if causes:
            state["stale"] += 1
            state["stale_causes"] = [c for c in CAUSES if c in causes or c in state["stale_causes"]]
    for state in out.values():
        if state["superseded"]:
            state["status"] = "superseded"
        elif state["stale"]:
            state["status"] = "stale"
    return out


def describe_sample_state(state: dict[str, Any] | None) -> str:
    """A sample's state in a few words, for tables: `"superseded by run 5 (3 of 3)"`."""
    if state is None:
        return "-"
    if state["status"] == "superseded":
        by = f" by run {state['superseded_by_run']}" if state["superseded_by_run"] else ""
        return f"superseded{by} ({state['superseded']} of {state['instances']})"
    if state["status"] == "stale":
        return f"stale: {', '.join(state['stale_causes'])}"
    return "current"


def superseded_by(conn: sqlite3.Connection, run_id: int) -> list[dict[str, Any]]:
    """Samples with an instance whose subject's current outcome `run_id` (or its resumed
    snapshot chain) just wrote."""
    if conn.execute("SELECT 1 FROM review_samples LIMIT 1").fetchone() is None:
        return []
    chain = _chain(conn, run_id)
    # Item outcomes become current as each run writes them, so a resumed item run only
    # newly supersedes the subjects it touched; group/run snapshots flip as a whole when
    # the finishing run reaches remaining=0, so the entire resumed chain supersedes together.
    marks = ",".join("?" * len(chain))
    rows = conn.execute(
        f"SELECT s.id AS sample_id, s.check_id, count(DISTINCT i.id) AS superseded,"
        f" (SELECT count(*) FROM review_instances i2 WHERE i2.sample_id = s.id) AS instances,"
        f" (SELECT count(DISTINCT v.instance_id) FROM verdicts v"
        f"  JOIN review_instances i3 ON i3.id = v.instance_id WHERE i3.sample_id = s.id)"
        f"  AS judged"
        f" FROM review_instances i"
        f" JOIN review_samples s ON s.id = i.sample_id"
        f" JOIN current_outcomes co ON co.stage = i.stage AND co.subject_key = i.subject_key"
        f" WHERE ((co.subject_kind = 'item' AND co.run_id = ?)"
        f"        OR (co.subject_kind IN ('group', 'run') AND co.run_id IN ({marks})))"
        f"   AND co.outcome_id != i.outcome_id"
        f" GROUP BY s.id ORDER BY s.id",
        (run_id, *chain),
    ).fetchall()
    return [dict(r) for r in rows]
