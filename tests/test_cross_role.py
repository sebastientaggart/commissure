"""Tests for cross-role joins on `group` and `run` stages (`Stage.needs`, #32)."""

from __future__ import annotations

import json

from commissure.testing import Pipeline


def _write_cross_role_recipe(recipe_dir) -> None:
    recipe_dir.mkdir(parents=True)
    (recipe_dir / "recipe.py").write_text(
        """from __future__ import annotations

import json
from pydantic import BaseModel, ConfigDict

from commissure.api import (
    Diagnostic,
    Evidence,
    Group,
    Item,
    RecordEnvelope,
    RunContext,
    Stage,
)


class Claim(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str
    value: int
    evidence: Evidence


class Comparison(BaseModel):
    model_config = ConfigDict(extra="forbid")
    matched: list[str]
    mismatched: list[str]
    excluded_locators: list[str]
    evidence: list[Evidence]


def extract_draft(ctx: RunContext, item: Item) -> Claim | RecordEnvelope[Claim]:
    data = json.loads(item.text or "{}")
    if data["value"] < 0:
        return RecordEnvelope.quarantined(
            "negative_draft", Diagnostic(code="negative_draft", message="negative")
        )
    start = (item.text or "").index(data["key"])
    return Claim(
        key=data["key"],
        value=data["value"],
        evidence=Evidence.span(item, start, start + len(data["key"]), kind="draft_key"),
    )


def extract_authority(ctx: RunContext, item: Item) -> Claim:
    data = json.loads(item.text or "{}")
    start = (item.text or "").index(data["key"])
    return Claim(
        key=data["key"],
        value=data["value"],
        evidence=Evidence.span(item, start, start + len(data["key"]), kind="authority_key"),
    )


def compare_run(ctx: RunContext, group: Group) -> Comparison:
    drafts = {
        i.upstream["extract_draft"].key: i.upstream["extract_draft"]
        for i in group.items
        if i.role == "draft"
    }
    auths = {
        i.upstream["extract_authority"].key: i.upstream["extract_authority"]
        for i in group.items
        if i.role == "authority"
    }
    matched, mismatched, evs = [], [], []
    for key in sorted(set(drafts) & set(auths)):
        evs.extend([drafts[key].evidence, auths[key].evidence])
        if drafts[key].value == auths[key].value:
            matched.append(key)
        else:
            mismatched.append(key)
    return Comparison(
        matched=matched,
        mismatched=mismatched,
        excluded_locators=sorted(e.locator for e in group.excluded),
        evidence=evs,
    )


def compare_group(ctx: RunContext, group: Group) -> Comparison:
    return compare_run(ctx, group)


def item_only_draft_need(ctx: RunContext, item: Item) -> Claim:
    return item.upstream["extract_draft"]


STAGES = [
    Stage("extract_draft", extract_draft, schema=Claim, roles=("draft",), text="default"),
    Stage(
        "extract_authority",
        extract_authority,
        schema=Claim,
        roles=("authority",),
        text="default",
    ),
    Stage(
        "compare",
        compare_run,
        schema=Comparison,
        subject="run",
        roles=("draft", "authority"),
        needs=("extract_draft", "extract_authority"),
    ),
    Stage(
        "compare_all_roles",
        compare_run,
        schema=Comparison,
        subject="run",
        roles=None,
        needs=("extract_draft", "extract_authority"),
    ),
    Stage(
        "compare_all_roles_with_text",
        compare_run,
        schema=Comparison,
        subject="run",
        roles=None,
        text="default",
        needs=("extract_draft", "extract_authority"),
    ),
    Stage(
        "compare_by_prefix",
        compare_group,
        schema=Comparison,
        subject="group",
        roles=("draft", "authority"),
        needs=("extract_draft", "extract_authority"),
        group_by=lambda item: item.locator.split("-")[0],
    ),
    Stage(
        "item_needs_draft",
        item_only_draft_need,
        schema=Claim,
        subject="item",
        roles=("draft", "authority"),
        needs=("extract_draft",),
    ),
]
""",
        encoding="utf-8",
    )


def test_cross_role_run_and_group_stages_join_with_checked_evidence_and_staleness(tmp_path):
    recipe_dir = tmp_path / "recipe"
    _write_cross_role_recipe(recipe_dir)

    drafts = tmp_path / "drafts"
    auths = tmp_path / "authorities"
    notes = tmp_path / "notes"
    for d in (drafts, auths, notes):
        d.mkdir()

    (drafts / "a-draft.json").write_text(
        json.dumps({"key": "alpha", "value": 10}), encoding="utf-8"
    )
    (drafts / "b-draft.json").write_text(json.dumps({"key": "beta", "value": 99}), encoding="utf-8")
    (drafts / "c-bad.json").write_text(json.dumps({"key": "gamma", "value": -1}), encoding="utf-8")

    (auths / "a-auth.json").write_text(json.dumps({"key": "alpha", "value": 10}), encoding="utf-8")
    (auths / "b-auth.json").write_text(json.dumps({"key": "beta", "value": 20}), encoding="utf-8")

    (notes / "n-note.json").write_text(json.dumps({"key": "note", "value": 1}), encoding="utf-8")

    pipe = Pipeline(tmp_path / "workspace", recipe_dir)
    assert pipe.ingest(drafts, role="draft").exit_code == 0
    assert pipe.ingest(auths, role="authority").exit_code == 0
    assert pipe.ingest(notes, role="notes").exit_code == 0
    assert pipe.parse().exit_code == 0
    assert pipe.stage("extract_draft").exit_code == 0
    assert pipe.stage("extract_authority").exit_code == 0

    # 1. Run stage joins both roles, preserves checked Evidence from both, and excludes quarantined.
    cmp_rep = pipe.stage("compare")
    assert cmp_rep.exit_code == 0, cmp_rep
    cmp_payload = pipe.records("compare")["run"].payload
    assert cmp_payload["matched"] == ["alpha"]
    assert cmp_payload["mismatched"] == ["beta"]
    assert cmp_payload["excluded_locators"] == ["c-bad.json"]
    assert len(cmp_payload["evidence"]) == 4

    # 2. When roles=None, unrelated third role ("notes") is excluded (with or without text=).
    all_rep = pipe.stage("compare_all_roles")
    assert all_rep.exit_code == 0, all_rep
    all_payload = pipe.records("compare_all_roles")["run"].payload
    assert all_payload["matched"] == ["alpha"]
    assert all_payload["mismatched"] == ["beta"]
    assert all_payload["excluded_locators"] == ["c-bad.json", "n-note.json"]

    all_text_rep = pipe.stage("compare_all_roles_with_text")
    assert all_text_rep.exit_code == 0, all_text_rep
    all_text_payload = pipe.records("compare_all_roles_with_text")["run"].payload
    assert all_text_payload["excluded_locators"] == ["c-bad.json", "n-note.json"]

    # 3. Group stage joins matching items across both roles by group_by key.
    grp_rep = pipe.stage("compare_by_prefix")
    assert grp_rep.exit_code == 0, grp_rep
    groups = pipe.records("compare_by_prefix")
    assert groups["a"].payload["matched"] == ["alpha"]
    assert groups["b"].payload["mismatched"] == ["beta"]
    assert groups["c"].payload["excluded_locators"] == ["c-bad.json"]

    # 4. Item stages still require every declared need (authority items skipped upstream_missing).
    item_rep = pipe.stage("item_needs_draft")
    assert item_rep.exit_code == 0, item_rep
    item_recs = pipe.records("item_needs_draft")
    assert item_recs["a-draft.json"].outcome == "valid"
    assert (item_recs["a-auth.json"].outcome, item_recs["a-auth.json"].reason) == (
        "skipped",
        "upstream_missing",
    )

    # 5. Updating an authority item makes `compare` stale and updates the comparison on rerun.
    (auths / "b-auth.json").write_text(json.dumps({"key": "beta", "value": 99}), encoding="utf-8")
    assert pipe.ingest(auths, role="authority").exit_code == 0
    assert pipe.parse().exit_code == 0
    assert pipe.stage("extract_authority").exit_code == 0
    rerun = pipe.stage("compare")
    assert rerun.exit_code == 0 and rerun["status"] == "succeeded", rerun
    updated = pipe.records("compare")["run"].payload
    assert updated["matched"] == ["alpha", "beta"]
    assert updated["mismatched"] == []


def test_serve_step_status_unblocks_cross_role_stage_when_other_role_has_no_items(tmp_path):
    """In `commissure serve`, a cross-role stage is not blocked on a role-restricted upstream
    stage whose role has zero ingested items in scope."""
    from commissure.recipes import load_recipe
    from commissure.serve import build_view

    recipe_dir = tmp_path / "recipe"
    _write_cross_role_recipe(recipe_dir)
    drafts = tmp_path / "drafts"
    auths = tmp_path / "authorities"
    drafts.mkdir()
    auths.mkdir()
    (drafts / "a-draft.json").write_text(
        json.dumps({"key": "alpha", "value": 10}), encoding="utf-8"
    )

    pipe = Pipeline(tmp_path / "workspace", recipe_dir)
    assert pipe.ingest(drafts, role="draft").exit_code == 0
    assert pipe.parse().exit_code == 0
    assert pipe.stage("extract_draft").exit_code == 0

    recipe = load_recipe(recipe_dir)
    steps = {s.key: s for s in build_view(pipe.workspace, recipe, "tok").steps}
    assert steps["compare"].status == "not_run", steps["compare"]

    # Once an authority item is ingested (before extract_authority runs), compare IS blocked on it.
    (auths / "a-auth.json").write_text(json.dumps({"key": "alpha", "value": 10}), encoding="utf-8")
    assert pipe.ingest(auths, role="authority").exit_code == 0
    steps_after = {s.key: s for s in build_view(pipe.workspace, recipe, "tok").steps}
    assert steps_after["compare"].status == "blocked"
    assert "extract_authority" in steps_after["compare"].summary
