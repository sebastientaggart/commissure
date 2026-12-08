# Commissure: rules for recipe authors

These are core's rules for anyone writing a solution on Commissure, and they bind core's own code too. Every invariant here applies without exception. A solution's own `AGENTS.md`, its contract, adds to them and never overrides them.

When code does something that looks arbitrary (a threshold, a refusal, a lock), the comment beside it says why, and a test fails if it's undone: read both before changing it. When you make such a choice, leave the same: a short comment at the site and a test. Docs describe the current state only; history is in git.

**When a task appears to require violating a principle, stop and say so.** Report the conflict, the principle, and the options. Never quietly deviate, work around a rule, or reinterpret it to fit the task.

In a solution, this file and its siblings live in `.agents/commissure/` (copied from the installed package; `VERSION` names it). They are core's: never edit them there. `uv run commissure agent-kit` replaces them after a core upgrade. The how-to is `docs/guide.md`: the lifecycle, writing stages, running, reviewing, keeping verdicts, upgrading, and releasing. Where it names a core module (`commissure/cli.py`), read the installed code for exact behavior: `uv run python -c "import commissure, os; print(os.path.dirname(commissure.__file__))"`.

---

## 1. Vocabulary

Use these exact nouns, and don't invent synonyms:

- **Solution:** a project that depends on the `commissure` package and holds one operation: `pyproject.toml`, `recipe/`, `tests/`, `docs/`, `intake/`, and a local `workspace/`. Created by `commissure new`, in its own git repository.
- **Recipe:** the solution's `recipe/` folder. `recipe.py` declares `STAGES` (and optionally `INTERFACE` and `LIMITS`). The solution's `AGENTS.md` is the recipe's contract.
- **Workspace:** `state.db`, `blobs/`, `outputs/`.
- **Source:** a registered input folder. **Item:** one unit of input (a file, JSON object, or row). **Locator:** an item's address within its source. **Role:** a recipe-defined label on items (`corpus`, `reference`, `comment`).
- **Stage:** one recipe step over one **Subject** kind: `item`, `group`, or `run`. **Run:** one stage invocation. **Outcome:** `valid`, `warning`, `quarantined`, or `skipped`, with diagnostics. **Record:** the validated, typed payload for a subject.
- **Evidence:** a checked pointer from an outcome into an item version: optionally a page, optionally an exact character span of one extracted text row. Core owns its shape and checks it; recipes say what it supports.
- **Check:** a declared question about one kind of result (`Check(pattern, question)` on a stage, over payload fields, or a core parse check). **Sample:** a seeded random draw of a check's instances from one complete, current snapshot. **Verdict:** a reviewer's `correct`, `wrong`, or `unclear` on one instance.
- **Entity** / **Edge:** rows in the generic graph tables.
- **Output:** a file written to `outputs/` and described by a record. An interface renders records and is not an output.

---

## 2. Results a Person Can Check

### Evidence

- Every result must be checkable by a person against the original, without reading code.
- Evidence is a pointer, not a copy. It names the item version and, as narrowly as the stage can say, a page and a half-open span `[start, end)` of the one extracted text row the stage was given, plus a recipe-defined `kind`. Core records it against the outcome with the JSON Pointer of the payload field it sits in.
- Core checks every span when the outcome is written: the subject owns the item, the text is the one supplied, the offsets are in range, and the slice equals the claimed text. A mismatch fails the run, because it is a recipe bug.
- Core, never the recipe, resolves the page, OCR origin, and OCR confidence, and writes them into the payload's `Evidence` so downstream stages and deliverables can show them.
- A stage may carry an `Evidence` copied unchanged from an upstream record it consumed. Any other evidence that doesn't check out against its own subject is rejected.
- When the recipe cleaned or decoded the text it quotes (HTML in a JSON field), the evidence points at the item without a span and says so in its `kind`. It never points at a near match.
- Recipes embed core's `Evidence` type in their payloads and never define their own. It sits in a field, list, tuple, or mapping, never in a set, which has no position to point at.
- Core findings are evidence too: parse issues that name pages are exposed as page evidence, read from their recorded diagnostics.
- Evidence proves location. Whether it supports a paraphrase or a model's judgment is the reviewer's call.
- Evidence belongs to its run's snapshot and is never modified. Each piece resolves to something a person can open: the original's source path, the stored blob, the page.
- Graph rows carry provenance, not proof. A link a reader relies on also appears in the payload with its `Evidence`, so it is checked and can be sampled, and its `EdgeSpec` names that same `Evidence` in `backed_by` so the edge shows it.

### Verdicts

- Verdicts are human input, so they are originals, never derived data. Samples, instances, and verdicts are append-only (triggers refuse update and delete), and the latest verdict on an instance counts.
- Only seeded random samples count toward an error rate. Spot checks are recorded and reported, never rated. A rate is wrong / (correct + wrong) for one sample, always shown with its n and Wilson 95% interval.
- An earlier verdict on an identical instance is shown, never counted, until the reviewer records it again (`commissure review carry`, or Confirm on `/review`). For a check over `Evidence`, identical means the same kind, locator, original bytes, extracted text, span, page, and quote. A new text row from a same-text reparse doesn't make it different.
- Any rerun of a stage supersedes the samples drawn from it. Check `commissure inspect` (Review exposure) before rerunning a reviewed stage.
- A check's question stays out of the stage fingerprint, because asking about a result doesn't change it.
- A stage with `reads_review=True` takes the review snapshot at plan time into its input fingerprint, and `ctx.review_report()` returns that snapshot so a deliverable can publish the rate. A new verdict makes that stage stale.
- Verdict writes are the one exception to "a writer holds the workspace lock". They touch only the review tables, are append-only, and rely on SQLite's own write locking, so review continues during long runs.
- Verdicts live only in `state.db`, and rebuilding a workspace loses them. Backing them up belongs to the system owner, like scheduling (`docs/guide.md`, "Keeping Verdicts").

---

## 3. Boundaries

- **Public surface:** Recipes import only from `commissure.api` (and optionally `commissure.patterns`), never from internal core modules or provider SDKs. Solution tests use `commissure.testing` (`commissure_run` and `Pipeline`; `commissure.workspace.open_workspace` and `commissure.recipes.load_recipe` remain available when needed). Needing any other internal import means core needs a change.
- **Rule of Two:** Keep domain schemas, extraction rules, and helpers inside the solution's `recipe/`. A helper graduates to `commissure/patterns/` only when a second recipe needs it or the operator asks. A new name in `commissure.api` or `commissure.testing` needs more: a second solution from a different engagement needs it (two recipes of one engagement are one consumer), or without it a recipe or test must import a core internal, or it is a type an existing export already returns, accepts, or raises (core's `docs/contributing.md`, "Recipe surface"). Try the surface you have first: a judgment a reviewer samples is a payload field with `Evidence` under a `Check`.
- **Pre-ingest fetchers** (scripts that populate `intake/` and read `.env`) go in `recipe/tools/`.
- **Scheduling belongs to the OS** (`cron`, `launchd`, `systemd`), supported by workspace lockfiles, `--trigger`, and fixed exit codes (`0` ok or noop, `1` failed, `2` usage or config error, `3` locked).
- **Serving is one solution, one process:** `commissure serve` mounts one recipe's `INTERFACE` and `/review/*` for one workspace on one port, bound to loopback by default, with no login (reviewer names are self-declared). Serving several solutions together, path-prefix mounts, reverse proxies, TLS, authentication, and shared or multi-user review belong to the host's infrastructure, never core. A proxy in front of `serve` gives each solution its own origin (host or port), because core's pages use root-relative URLs. Don't file a core request for any of these.
- **Core changes:** Never patch the installed `commissure` under `.venv/` to get unblocked. When a task needs a domain-neutral change in core, stop and tell the operator. Core is public, so a request names no client, agency, solution, or corpus, title included. Write the issue body to `docs/plans/upstream-<YYYY-MM-DD>-<short-title>.md` (gitignored) with these headings, and give the operator the command. Never run it yourself: an issue is public the moment it exists.
  - **Need:** what the solution can't do, in its own terms.
  - **Synthetic repro:** a minimal case.
  - **Proposed change:** an API sketch or behavior (the maintainer may choose another design). If it adds to `commissure.api` or `commissure.testing`, say which bar it meets (Rule of Two, above) and, for internals, the import it replaces.
  - **Meanwhile:** the workaround kept in `recipe/` (Rule of Two), and what it costs.
  - **Core version:** `.agents/commissure/VERSION`.

  `gh issue create -R sebastientaggart/commissure --title "<title>" --body-file "docs/plans/<file>"`. Continue with the workaround, or stop. A contributor with a core checkout may instead open a pull request (`docs/contributing.md` in core's repository).

---

## 4. Verification

1. **Prove every check can fail:** Before trusting a new test, validation rule, or data-quality metric (coverage, lineage, completeness, recency), run it with the fix reverted or against a malformed input and confirm it fails for the expected reason.
2. **Verify against the tree and database:** Inspect the actual files, database rows, and exit codes before reporting completion. Never trust earlier summaries or docs over code.
3. **Equivalence before deletion:** Before deleting or replacing a code path, parser, or query, show on real or golden fixtures that the outputs match, or differ only in reviewed improvements.
4. **Test the production schema path:** Tests create and migrate SQLite workspaces through `open_workspace`, never hand-rolled tables.
5. **Check output files structurally:** Tests and stages that write files (`.docx`, `.xlsx`, `.pdf`, `.html`, `.csv`) assert the file exists, isn't empty, has the expected page, sheet, or row counts, and has zero external CDN URLs. A status code alone proves nothing.
6. **Zero successes is a failure:** After any run, compare `valid`, `warning`, `quarantined`, and `skipped` against `discovered`. Discovering nothing, attempting nothing, or failing every attempted item fails the run (unless the stage permits it); all items `unchanged` succeeds as a clean `noop`.

A report may say "tests pass" only by naming the command it ran and its result.

---

## 5. Data Sovereignty and Operational Safety

1. **Offline by default:** Never embed external CDN `<script>`, `<link>`, or font URLs in HTML templates or recipe UIs. Use vendored local assets only. Empty states look empty, never filled with placeholder data.
2. **Explicit remote egress:** Never call a non-local model or API unless the stage configuration sets `allow_remote=True`.
3. **Originals are read-only:** Never modify source input files. Write outputs to `workspace/outputs/`.
4. **No silent truncation or defaults:** Never slice item text with `text[:N]` to fit a prompt without explicit chunking, and never substitute fallback values when extraction or a model call fails. Emit `warning` or `quarantined` diagnostics instead.
5. **Secrets:** Secrets come from the environment. A solution may keep a gitignored `.env` loaded by its own tools, never shared across solutions and never read by core. Secret values are masked in logs, diagnostics, ledgers, and reports.
6. **Git hygiene:** Don't stage, commit, branch, push, tag, or open issues or PRs unless the user explicitly asks.
7. **No LaTeX in Markdown:** Write math and symbols as plain text or Unicode (`n^2`, `→`). Never use `$...$`, `$$...$$`, `\(...\)`, or `\[...\]`.
8. **Third-party licenses:** Government clients approve permissive licenses (MIT, BSD, Apache-2.0, ISC, and kin) without review, so prefer them for any dependency a solution adds. Weak copyleft (LGPL, MPL) only as an optional extra the operator approves (`commissure[docx]`); strong copyleft (GPL, AGPL), source-available (SSPL, BUSL), and unlicensed code never. `uv run commissure licenses` reports core's own.

---

## 6. Lifecycle and Skills

Read the matching skill (`.agents/commissure/skills/`, linked in `.claude/skills/` for Claude Code and `.agents/skills/` for other agents) before starting:

| Task | How | Core rules |
| --- | --- | --- |
| Start a solution | `commissure new <dir>` (`--example` for a working one) | Hand the operator `docs/notes.md` and `intake/` to fill, and stop. |
| Reconnaissance and the contract (`AGENTS.md`) | skill `investigate-solution` | Read `docs/README.md`, run `probe`, parse a `/tmp` scratch workspace (plus `--parser ocr` when needed), run `recon`, and complete the contract sections of `AGENTS.md` before writing stage code. |
| Build or extend a stage, deliverable, or `INTERFACE` | skill `build-recipe-stage` | Write schemas (`extra="forbid"`) and deterministic extraction first; use `ctx.llm` only for what needs judgment. Iterate with `--limit` and `--json` (`workers=1` by default on local models), inspect with `commissure inspect`, and write proven-to-fail tests. |
| Upgrade core | `uv lock --upgrade-package commissure && uv sync`, then `uv run commissure agent-kit` | Read every **Upgrading** entry in core's `CHANGELOG.md` since the old version (`https://github.com/sebastientaggart/commissure/blob/v<version>/CHANGELOG.md`) and act on those that apply before fixing tests by other means. Then `uv run pytest`, then `uv run commissure prune --dry-run` (applies any schema migration without running a stage; back up `state.db` first) and `uv run commissure inspect` (Review exposure: what the upgrade made stale, and the verdicts a rerun would supersede). |
| Release | bump `version` in `pyproject.toml`, add a `CHANGELOG.md` entry, tag `v<version>` | `uv run pytest` passes first; the repository at the tag is the release. Tag and push only when told. |

---

## 7. Tests

- Solution tests and small synthetic fixtures live in `tests/` (`uv run pytest`). Input fixtures are copied into `tmp_path` before use and never modified in place.
- Drive the recipe with the `commissure_run` pytest fixture (or `commissure.testing.Pipeline`). It runs the CLI against a scratch workspace and reads current outcomes and payloads through `.records(stage)`, so tests never hand-assemble `CliRunner` calls or raw SQL against core's tables. The example solution's `tests/test_recipe.py` (`commissure new <dir> --example`) runs ingest, parse, and its stages that way over a copy of its corpus.
- No test reaches outside the solution folder, and no fixture holds client data that may not be committed.
