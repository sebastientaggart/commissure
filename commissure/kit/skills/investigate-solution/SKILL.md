---
name: investigate-solution
description: >-
  Reconnaissance for a populated Commissure solution before writing stage code.
  Reads the notes and reference documents in docs/, probes intake/, parses a scratch workspace
  and runs commissure recon for measurements, and completes the contract in AGENTS.md. Use when
  asked to investigate, assess, explore, or plan a solution whose inputs are in place.
---

# Investigate a solution

Goal: complete the contract sections of the solution's `AGENTS.md` for operator review before writing any stage code.

## 1. Read context

1. The solution's `AGENTS.md` and core's rules (`.agents/commissure/AGENTS.md`).
2. `README.md` and every file in `docs/` except local scratch plans in `docs/plans/` or `docs/plan-*.md`.
3. Read `docs/notes.md`, including `## Constraints` (data-handling limits, available models with `provider:model` and `base_url`, whether remote models are allowed, and any deadline or scope for a first slice). If every section of `docs/notes.md` still holds only its `**TODO:**` placeholder, stop and ask the operator to describe the job there. A section still at `**TODO:**` when others are written is an open question: carry it into `## Open questions`. If the file or its `## Constraints` heading is absent (solutions scaffolded before that template), continue without requiring it.
4. Common patterns to consider: folder-level groups (`PurePosixPath(item.locator).parent.name`), `text=("ocr", "default")` when scanned PDFs exist, explicit `Group.excluded` handling on group and run stages, and trust-ordered extraction rules.

## 2. Reconnaissance

1. **Inventory `intake/`**: list subfolders, file types, counts, and sizes. If inputs sit directly under `intake/` beside `intake/README.md` instead of `intake/<batch>/`, note `--ignore README.md` and ask whether to move them into a batch subfolder.
2. **Probe every batch** (read the JSON, not just the summary):
   ```bash
   uv run commissure probe intake/<batch> --json
   ```
   Record per file type: unreadable pages and reasons, glyph flags (`unmapped_glyphs`, `U+FFFD`), DOCX heading/table topology, CSV/XLSX encodings, delimiters, sheet schemas, and null rates, and plain-text encodings, line-ending mixes, `U+FFFD`, and control/NUL flags.
3. **Parse a scratch workspace, then read recon.** When probe reports unreadable PDF pages, or when the folder is large enough that repeated lines and duplicate files are the question, ingest and parse into `--workspace /tmp/commissure-recon-<name>` (never the solution's own `workspace/`). Run `parse`, then `parse --parser ocr` when unreadable pages were reported (needs the `tesseract` binary). Then:
   ```bash
   uv run commissure recon --workspace /tmp/commissure-recon-<name> --json
   ```
   Use the report as measurements: locator-parent counts, lines repeated across pages or files, identical `text_hash` sets under one `(parser, parser_version)`, table first-row signatures (`parsed_table`, or `probe_sheet` only when that sheet was not parsed), unreadable pages with gate reasons, and OCR pages whose `flags` contain `ocr` with `Block.confidence`. A missing OCR row on an unreadable page is `ocr not run`, never empty text. OCR text is lower trust (`0/O`, `1/I`, digit and punctuation slips). The report does not assign document roles, trust order, or quarantine rules.
4. **Spot-check originals** against probe, parse, and recon. Every discrepancy becomes a domain rule, a quarantine rule, or a test fixture.
5. **Split deterministic vs. LLM residue**: use regex, structure, and table topology first; reserve `ctx.llm` for genuine judgment residue. Before proposing any stage that calls a model, read `## Constraints` in `docs/notes.md`:
   - **Ask, don't probe:** when a proposed stage needs a model and `## Constraints` is absent, still `**TODO:**`, or says nothing about models or data handling, ask the operator rather than scanning ports or assuming a provider.
   - **Ask, never decide:** do not recommend models, judge hardware, or classify data (personal or health information, contract or licensing terms, agency policy). Those decisions belong to the operator, who weighs data-handling limits before approving `allow_remote=True`.
   - **Stated vs. verified:** `## Constraints` records what the operator wants and allows, not that a named server or model is currently reachable or works. Before proposing any stage that calls a model, verify the stated model with the read-only check (pass `--allow-remote` only when the operator has approved a remote model):
     ```bash
     uv run commissure model check <provider:model> [--base-url <url>] [--allow-remote] --json
     ```
     Record the result (`spec`, `ok`, `latency_s`, and any failure or `repairs`) in the investigation notes under `docs/`. When usable, estimate a full run as `latency_s` times the item count (noting local models default to `workers=1`) and report that estimate alongside `## Proposed stages`. When unusable, surface the blocker before proposing model stages.

## 3. Fill the contract in `AGENTS.md` and stop

Complete every contract section (delete none), and keep each to the contract: put probe and recon measurements, history, and longer reasoning in a file under `docs/` and cite it.
- **Purpose**: operation, audience, outputs/interfaces, required extras (e.g. `commissure[docx]`), and any operator-stated data-handling limits, remote-model policy, or first-slice scope/deadline from `docs/notes.md`.
- **Inputs**: sources (`intake/<batch>`), roles, locators, file types, probe and OCR findings citing filenames.
- **Domain rules**: each rule paired with the input that motivated it.
- **Quarantine rules**: every `warning` and `quarantined` condition, its `reason_code`, and the test name that will prove it fires.
- **Acceptance gate**: outcome count thresholds and any core fail-closed defaults tightened or relaxed.
- **Definition of done**: operator verification checklist before outputs ship.

Append `## Proposed stages` (stage name, subject, needs, roles, text, schema, one-line summary, plus stated model and remote policy for any LLM stage) and `## Open questions` (including any missing model or data-handling answers, to be recorded in `docs/notes.md` and `AGENTS.md` once decided). Stop and report findings for operator review. Don't write `STAGES`, schemas, or stage code yet.
