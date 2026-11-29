# Architecture & Core Concepts

Commissure separates the machinery that stays constant across document and data operations (`commissure/`) from the schemas, domain rules, and deliverables specific to one engagement (a solution's `recipe/`, in its own project).

For the normative rules and vocabulary that govern both tiers, see [`AGENTS.md`](../AGENTS.md).

---

## 1. Workspaces & Storage

Each workspace is a local directory holding one operational cycle (for example, one review, one docket, or one month's submissions):

- **`state.db`:** A single SQLite database in `WAL` mode. One shared connection is serialized by `_CONN_LOCK`; the main thread commits stage outcomes while a bounded local worker pool executes stage functions (touching SQLite from workers only through the thread-safe `ctx.llm` cache/ledger seam).
- **`blobs/`:** Sharded, content-addressed storage (`blobs/<sha256[:2]>/<sha256>`) holding the exact ingested bytes of every source item. Source input folders are strictly read-only; parsers and stages read from `blobs/`.
- **`outputs/`:** Rendered deliverables written by recipe stages and described by validated records.
- **`workspace.lock`:** A non-blocking advisory lockfile held by writers (`commissure run`, `commissure prune`, `commissure sources`). Read-only inspection commands (`inspect`, `recon`, `search`) and human review (`review`, `/review`) do not take the workspace lock and can run concurrently while a long stage executes.

When an operational cycle finishes, its workspace remains a self-contained archive that later code changes never mutate.

---

## 2. Source Identity vs. Tool Drift

The unit of input in core is an **Item**—a PDF, DOCX, XLSX workbook, CSV, JSON document, HTML page, or structured row—tracked across time without conflating upstream source edits with local parser changes:

- **`(source, locator)` → `item_version`:** Each ingested file or object is mapped to append-only `item_version` rows recording `bytes_hash`, `size_bytes`, `role`, `run_id`, explicit `predecessor`, and `tombstone` on removal. Folder sources under the workspace's parent folder (the solution folder in the standard layout) are stored in `sources.uri` as POSIX paths relative to that folder (`intake/<batch>`) so moving or renaming a solution folder preserves source identity; folder sources outside it are stored as absolute paths. Stored URIs resolve to absolute paths on read (`Item.source.uri`, `inspect`, `review`, `serve`), `commissure sources relocate <old> <new>` rewrites moved or external folder source paths in place without changing source IDs, and `commissure sources retire <source-id>` tombstones a duplicate or obsolete source's current items and sets `sources.retired_at` (refusing if any outcome in its downstream lineage has review instances) so retired rows never collide with active sources.
- **`(item_version, parser, parser_version)` → `extracted_text`:** Parsed text and structural metadata (`blocks`, `tables`, `metadata`) are stored per parser and computed parser version, and indexed in SQLite FTS5 for phrase and boolean search without a model call. `commissure prune` clears the `text` and `structure` bodies (and FTS5 postings) of superseded rows not referenced by `evidence`, keeping the row and `text_hash` so foreign keys, drift classification, and `input_stale` remain unchanged.
- **Drift classification:** `text_hash` is compared only under the same parser and `parser_version`. If a file's `bytes_hash` changes (for example, a PDF title property is touched) while its `text_hash` under the same parser stays identical, ingest/parse classifies the change as `metadata_only` rather than content drift. Upgrading a parser writes new `extracted_text` rows without misattributing the difference to the upstream source.

---

## 3. Structural Reconnaissance & Honest Parsing

Before any recipe stage runs, Commissure evaluates whether each input file can actually be read:

- **`commissure probe`:** Inspects files directly on disk without creating or locking a workspace. Reports file counts, extensions, tabular header/row shapes (`possible_title_row`, `ragged_rows`, uncached formulas), DOCX heading hierarchies (`heading_level_skips`, `possible_unstyled_headings`), and per-page PDF readability verdicts.
- **Per-page PDF readability gate:** Judges every PDF page from document structure rather than character count alone—checking font encodings, `/ToUnicode` CMaps, Adobe Glyph List mappings for Type 3 fonts, glyph decodability ratios, and image coverage (`image_only`, `image_dominant`, `no_text_layer`, `font_without_unicode_map`, `undecodable_glyphs`, `full_page_image_under_text`).
  - A sparse one-word title page with valid fonts passes as `readable`.
  - A scanned page with a short Bates stamp on top is rejected as `image_dominant`.
  - Pages that fail the gate are recorded with machine-readable reasons and never passed downstream as text.
  - Undecodable glyphs on otherwise readable pages become `U+FFFD` (`\ufffd`) with an `unmapped_glyphs` diagnostic—never raw `(cid:N)` strings or control bytes.
- **Fast default parsers + opt-in `ocr`:** `commissure run --step parse` runs the default parsers (`pdfplumber`, `docx`, `xlsx`, `csv`, `json`, `html`) in a bounded local process pool. The `html` parser (standard library) reads one content root (`<main>`, else a single `<article>`, else `<body>` with `content_root_body`), drops navigation, scripts, forms, and hidden elements inside it (counted in `metadata.dropped`), and decodes by byte-order mark, declared charset, then UTF-8 (`encoding_fallback` when it falls back to Windows-1252). Running `commissure run --step parse --parser ocr` invokes a locally installed Tesseract binary on pages the gate rejected, emitting `warning` text with per-page `ocr` flags, orientation detection (`ocr_rotated_180`), and confidence scores. Stages opt into OCR text explicitly via `Stage(..., text=("ocr", "default"))`.

---

## 4. Stage Execution, Outcomes & Staleness

A recipe (`recipe/recipe.py` in a solution) defines `STAGES`, an ordered list of `Stage` declarations.

### Startup Validation
Before touching the workspace, `load_recipe` validates the recipe package and fails immediately on:
- Missing or empty `STAGES`
- Any stage `schema` that does not set `ConfigDict(extra="forbid")`
- `needs` references that do not name an earlier stage of compatible subject kind
- Unknown parser names or non-JSON stage parameters

### Three Stage Subjects (`item`, `group`, `run`)
- **`item`:** Receives one `Item` with its read-only blob `path`, extracted `text` and `structure`, and validated `upstream` payloads. Items missing parsed text or valid current upstream payloads are recorded automatically as `skipped` (`no_text`, `text_stale`, `upstream_missing`, `upstream_not_valid`, `upstream_out_of_date`) rather than passed incomplete to stage code.
- **`group`:** Partitions complete items via `group_by(item)` and receives `Group(key, items, excluded)`.
- **`run`:** Executes once across the workspace and receives `Group("run", items, excluded)`, explicitly listing every incomplete item and why it was excluded.

### Four Explicit Outcomes
Every subject touched by a stage receives one of four outcomes in the ledger:
1. **`valid`** — Payload validated against the stage's strict Pydantic `schema`.
2. **`warning`** — Validated payload recorded alongside non-fatal diagnostics (for example, OCR origin or a soft domain anomaly).
3. **`quarantined`** — No record written; reason code and field-level diagnostics recorded in `outcomes` / `outcome_issues`.
4. **`skipped`** — Subject was not eligible to run (for example, `no_text` or `upstream_not_valid`).

`latest_seen` and `latest_valid` remain separate in the database views (`current_outcomes`, `current_records`): if a new version of an item is quarantined, prior valid records are not destroyed, and any fallback is explicitly marked `stale` rather than hidden.

### Checkpointing, Resumability & Acceptance Gates
- Stages checkpoint per subject in SQLite. Interrupted runs or slice iterations (`--limit N`) resume automatically on the next invocation when the recipe fingerprint and parameters match; `--fresh` forces a new snapshot.
- Core fails closed when discovery is empty, nothing is attempted, or 100% of attempted subjects are quarantined (unless explicitly overridden on the `Stage`). All items `unchanged` succeeds cleanly as `noop`.
- Any stage may also supply `gate(counts) -> list[str]` to enforce domain-specific thresholds over `discovered`, `valid`, `warning`, `quarantined`, and `skipped`.

### Automatic Staleness Fingerprinting
Each completed stage run is an append-only snapshot. Core computes a stage fingerprint (`stage_fp`) from the stage declaration, the JSON Schema of its Pydantic model, the source of any code it uses that is defined in `recipe.py`, and the **bytes** of `Stage.assets` and of every recipe module reachable through transitive relative imports (`from . module import ...`). Bytes, not behaviour: a comment, an import order, or a formatter run changes the fingerprint. Each recipe run records the parts it hashed (`runs.stage_manifest`: the declaration, inline code, and each file), so `inspect` and `review` can name what changed since a snapshot:
- Editing one stage's code marks only that stage's earlier outputs `code_stale` in `current_outcomes` / `current_records` without staling upstream stages or requiring manual version bumps.
- Parameter changes, upstream record updates, and new item versions are tracked separately as `params_stale`, `input_stale`, and `version_stale`.
- `code_stale` in the views moves only when a run registers the recipe's stages. `commissure inspect` and `commissure review`, given the recipe (`--recipe`, or a solution folder), compare with the recipe on disk instead, so an edit shows before any run.

---

## 5. Deterministic First & The `ctx.llm` Seam

Schemas, coercions, and extraction rules are written in plain Python and Pydantic first. `ctx.llm` (`commissure/llm.py`) is reserved for unstructured residue that requires judgment:

- **Offline by default:** Remote model providers are refused unless the stage configuration explicitly sets `allow_remote=True`. Local model servers are probed before execution starts (`probe_local_model`) so a missing server fails immediately with a clear diagnostic rather than retrying silently.
- **Content-addressed caching before domain validation:** Raw model responses are cached in `llm_cache` before recipe-level domain validation so tightening a downstream check does not re-bill or re-run the model. Every call is logged in the `llm_calls` ledger with token counts, latency, and status.
- **Tolerant boundary, strict schema:** A tolerant coercion boundary handles common model formatting quirks before validating strictly against the stage's Pydantic model (`extra="forbid"`). Transient errors retry with backoff; systematic failures trip a circuit breaker.

---

## 6. Human-Verifiable Results: `Evidence` & `Review`

Every extracted result must be checkable by a human against the original document without reading code.

### Verified `Evidence` Pointers
Recipes embed the core `Evidence` type in their Pydantic payloads. An `Evidence` object is a verified pointer, not an unverified quote:
- It names the `item_version_id`, a recipe-defined `kind`, and (whenever quoting extracted text) a half-open character span `[start, end)` into the exact `extracted_text` row supplied to the stage.
- When the stage outcome is committed, core verifies that the subject owns the item, the `extracted_text_id` matches, the offsets are in bounds, and the text slice equals the claimed quote. A mismatch fails the run immediately as a recipe bug.
- Core—never the recipe—resolves the 1-based page number, OCR origin (`via_ocr`), and OCR confidence from the block structure and writes them into the stored `Evidence` and the `evidence` / `evidence_review` tables.
-Stages consuming upstream records may copy an upstream `Evidence` unchanged. When a recipe cleans or decodes text before quoting (such as HTML entities inside a JSON field), `Evidence` points at the item as a whole (`start=None, end=None`) and says so in `kind` rather than guessing offsets.

### The Verdict Log (`commissure review` & `/review`)
A stage declares review questions over its payload fields via `Check(pattern, question)`, where `pattern` is a JSON Pointer pattern (`"/quotes/*"`); core also exposes parse checks (`parse:unreadable_pages`, `parse:ocr_pages`).
- **Append-only originals:** Samples, sample instances, and human verdicts (`correct`, `wrong`, `unclear`) are stored in append-only tables protected by SQLite triggers against `UPDATE` and `DELETE`.
- **Seeded random sampling:** Only seeded random samples (`commissure review sample --check <id> --n <N>`) from a complete, non-stale stage snapshot count toward an error rate. Ad-hoc spot checks (`review spot`) are recorded and reported, never rated.
- **Error rates & confidence intervals:** Each sample's error rate is `wrong / (correct + wrong)`, always reported alongside `n` and its Wilson 95% confidence interval.
- **Publishing rates into deliverables:** A stage with `reads_review=True` includes the plan-time review snapshot in its `input_fp` and reads formatted summary rows via `ctx.review_report()`. Recording a new verdict marks that deliverable stage `input_stale`.
- **Browser review interface (`/review`):** Mounted automatically beside any recipe `INTERFACE` under `commissure serve`, displaying the check question, highlighted span in context, and the original ingested blob under `Content-Security-Policy: sandbox` (PDFs, raster images, plain text, and script-free collapsible `<details>` JSON trees inline; active formats like HTML/SVG forced to download). It serves one workspace from one process with no login; multi-solution serving and shared or multi-user review are the host's infrastructure, never core (`AGENTS.md` Section 3).

---

## 7. The Graph: Entities & Edges

Evidence says where one result came from; the graph says how results connect: which comments raise which topic, which document cites which authority, which rule superseded which. Stages emit graph rows beside their payload, and core keeps them in two generic tables (`entities`, `edges`, in `commissure/graph.py`).

- **Core owns shape and provenance; recipes own meaning:** A recipe returns `EntitySpec` / `EdgeSpec` rows in its `RecordEnvelope` and decides what each `kind` means. An entity is named by `(kind, key)`, a stable natural key within its kind. An edge runs between entities or items, or to a `target_unresolved` reference kept as its raw text. Core never interprets a kind.
- **Checked like evidence:** An edge's entity endpoint must name an entity in the same envelope, and every row's provenance (`item_version_ids`) must name item versions the subject owns: an item stage defaults to its own, and a group or run stage must name at least one member on every row. Any mistake fails the run, because it is a recipe bug, not bad data.
- **Snapshots, not accumulation:** Every row is keyed to the outcome that carries it, so `current_entities` and `current_edges` follow `current_outcomes`: a rerun supersedes the old rows, a stale outcome shows as stale, and an earlier run's graph stays in the archive. Rows from different outcomes join on `(kind, key)`.
- **Provenance, not proof:** A graph row names the files it came from, not the words. An edge's `evidence` field is free text core does not check, and review samples payload fields, not graph rows. So a link a reader relies on also lives in the stage's payload with its `Evidence`, where core checks the span and a `Check` puts it in front of a reviewer; the graph row mirrors it for querying. Evidence and review remain what makes a result credible; the graph makes the checked results navigable.
- **Read paths:** `ctx.entities(...)` / `ctx.edges(...)` in a downstream stage (main thread), `view.entities(...)`, `view.edges(...)`, and `view.search(...)` in an `INTERFACE` render or action, and `commissure inspect`, which summarizes the current graph per stage and kind with unresolved and stale counts.
- **Worked example, `commissure.patterns.currency`:** The pattern graduated from recipes that track which authorities are still in effect. `merge_claims` turns relationship claims read from files into one edge per `(source, kind, target)` and refuses an edge with no quote; the merged edges go into the recipe's own payload schema with their `Evidence`, which core checks and review samples; and `graph_rows` projects the same identities and links to core rows with provenance. `resolve_currency` and `lineage` then answer "in effect since when?" and "was this citation already dead when made?" from that graph. `guide.md` ("Entities and Edges") shows the code; the example solution emits a small graph of its own (comments `about` topics).

---

## 8. Package and Solution Layout

```text
commissure/            Core substrate (storage, probe, parsers, runner, llm, evidence, review, serve, cli, api.py)
commissure/patterns/   Graduated reusable stage helpers (locate_offset, write_record_table)
commissure/scaffold/   Templates `commissure new` writes: project/ (empty recipe) and example/
commissure/kit/        Agent kit copied into every solution: AGENTS.md, docs/, skills/
commissure/tools/      License register and report (`commissure licenses`)
```

1. **`commissure/` (Core substrate — kept small):** Exposes `commissure/api.py` as the single import surface for recipes (and `commissure/testing.py` for solution tests). A new name on either needs a second solution from a different engagement, a recipe or test that would otherwise import an internal, or to be a type an existing export already uses (core's `docs/contributing.md`, "Recipe surface"). Never names a client, corpus, or business document type.
2. **`commissure/patterns/` (Graduated helpers):** Standalone utilities governed by the **Rule of Two**: helpers start inside a single recipe and graduate here only when a second recipe needs them.
3. **Solutions (separate projects):** Each solution is its own repository that depends on a released `commissure` (`solutions.md`) and holds `recipe/`, `tests/`, `docs/`, `intake/`, and a local `workspace/`. Its repository at a tag is its release.
