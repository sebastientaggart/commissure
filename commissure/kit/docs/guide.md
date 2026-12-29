# Solution Guide

How to build, run, review, and release a solution. The rules every solution follows are in [`AGENTS.md`](../AGENTS.md); this guide is how to work within them. Where it names a core module (`commissure/cli.py`), the installed code is the authority.

---

## 1. The Lifecycle

A solution is its own git repository, with a `pyproject.toml` that depends on `commissure`. The work moves in steps, and the agent stops after each one for the operator to decide.

0. **Try the example (optional, no model).** Operator: `uvx commissure new demo --example && cd demo && uv sync`, then the commands in its `README.md`: four steps, then `uv run commissure serve` for the results and `/review`.
1. **Start.** Operator: make a folder for the project and, inside it, `uvx commissure new . && git init && uv sync` (or `uvx commissure new <dir>` to create the folder). Fill in `docs/notes.md` (purpose, deliverables, and any data-handling or model constraints), and put reference documents in `docs/`. The new recipe declares no stages and fails at startup on purpose.
2. **Collect and curate.** Agent, when files must be downloaded: writes fetchers in `recipe/tools/` (section 3). Operator or subject expert: runs them or places files in `intake/<source>/`, checks the manifests, and curates before ingest.
3. **Investigate** (skill [`investigate-solution`](../skills/investigate-solution/SKILL.md)). Agent: reads `docs/` (including `## Constraints` in `docs/notes.md`, asking rather than probing ports if a model is needed and none is stated), probes `intake/`, parses a scratch workspace in `/tmp`, runs `commissure recon`, fills in the contract sections of `AGENTS.md`, and stops. Operator: approves the contract, answers open questions, and approves thresholds and any `allow_remote=True`.
4. **Build** (skill [`build-recipe-stage`](../skills/build-recipe-stage/SKILL.md)). Agent: builds one stage (or the `INTERFACE`) at a time in `recipe/`, runs it on a slice, adds tests it has shown can fail, updates the README's run commands, and stops. Operator or subject expert: inspects the outputs, grades random samples in `/review`, and approves the next stage.
5. **Upgrade core** and 6. **Release:** section 9.

The agent never patches a core bug or a missing feature in the solution's `.venv/`. It stops and drafts an upstream request (`AGENTS.md`, Boundaries).

---

## 2. Layout

`uvx commissure new <dir>` creates a solution (`--example` for a working one over a small corpus):

```text
<solution>/
  pyproject.toml  Name, version, and `commissure~=X.Y.Z`; uv.lock pins the exact version
  AGENTS.md       The solution's contract: purpose, inputs, domain and quarantine rules, acceptance gate (CLAUDE.md imports it)
  .agents/commissure/  Core's rules, this guide, and skills, for the installed version (never edited)
  .agents/skills/, .claude/skills/  Links to core's skills, for Codex, Cursor, and others, and for Claude Code
  README.md       What the solution does and how to run it
  .gitignore      Excludes workspace/, intake documents, and secrets (.env)
  CHANGELOG.md    One entry per released version
  docs/           Reference documents and notes
  intake/         Input documents, one subfolder per source (local; README tracked)
  tests/          Solution tests and fixtures (uv run pytest)
  workspace/      state.db, blobs/, outputs/ (created by the first run; local)
  recipe/
    recipe.py     Declares STAGES (an ordered list of Stage) and optional INTERFACE and LIMITS
    schema.py     Strict Pydantic payload models (ConfigDict(extra="forbid"))
    extract.py    Per-item extraction: a schema instance or a RecordEnvelope
    *.py          More stage modules as the recipe grows (group and run stages, deliverables, INTERFACE)
    tools/        Optional pre-ingest fetchers that populate intake/ and read .env
```

A workspace holds one operational cycle, such as one review, one docket, or one month's submissions. When the cycle ends it stays as a self-contained archive that later code changes never touch.

- **`state.db`:** one SQLite database in WAL mode: item versions, extracted text and its FTS5 index, runs, outcomes, records, evidence, the graph, the model call ledger and cache, and the review tables.
- **`blobs/`:** the exact bytes of every ingested item, by SHA-256 (`blobs/<sha256[:2]>/<sha256>`). Parsers and stages read from here; source folders are never written to.
- **`outputs/`:** files that deliverable stages write, each described by a record.
- **`workspace.lock`:** held by writers (`run`, `prune`, `sources`). `inspect`, `recon`, `search`, `review`, and `/review` don't take it, so they work while a long stage runs.

---

## 3. Getting Documents In

### Collect, Curate, Ingest

**Fetchers** (`recipe/tools/`) are pre-ingest scripts that download or import files into `intake/<source>/` and write `intake/manifests/<source>.json` (URL, timestamp, SHA-256, status). API keys they need live in a gitignored `.env`, documented in `.env.example` and read only by the fetcher. Stages never import `recipe/tools/` or read `intake/` directly. Build fetchers on `commissure.patterns.fetch`, which supplies the rules:

- polite per-host spacing;
- a source stops at its first bot challenge (exit 3, resumable; exit 1 if any source failed) and never poses as a browser;
- `http` and `https` URLs, PDF or HTML only, and never overwriting different bytes;
- each page's own PDFs under the site's document `path_prefix`, otherwise the page as HTML;
- `import_saved` for documents a person saves by hand when a site refuses scripts.

A solution's fetcher lists only its own sources. Then:

1. **Collect** raw files into one subfolder per source (`intake/<source>/`).
2. **Curate** before the first ingest and after each refresh. A subject expert checks `intake/manifests/<source>.json` and moves out-of-scope or duplicate files to `intake/_excluded/<source>/`, logging each in `intake/_excluded/CURATION.md` (`YYYY-MM-DD  <source>/<file>  excluded: <reason>  (initials)`). Moving instead of deleting keeps the manifest entry, so fetchers don't download excluded files again.
3. **Ingest** each curated subfolder on its own (`uv run commissure run --step ingest --source intake/<source> --role <role>`), never `intake/` as a whole. Re-ingesting after moving a file out records a tombstone, so outputs drop it.
4. **Document** collection, manifest checks, curation, and processing for subject experts in the solution's `README.md`, or in a runbook in `docs/`.

### Roles

Every ingest stamps a recipe-defined `--role` (default `corpus`) on the folder's items, such as `policy_document` (authorities), `clearance_package` (a draft under review), or `context_report` (background reading). A stage sets `Stage(..., roles=("...",))` to process only the roles meant for it.

### Sources and Versions

Ingest maps each `(source, locator)` to append-only item versions, recording the bytes hash, size, role, run, the predecessor version, and a tombstone when a file disappears. A source folder is never inside `workspace/`, nor `workspace/` inside it: ingest refuses both. A source folder inside the solution folder is stored as a relative path (`intake/<batch>`), so moving or renaming the solution folder keeps its identity. A folder outside it is stored as an absolute path. If that folder moves, rewrite the stored path in place, keeping source IDs, items, and verdicts:

```sh
uv run commissure sources relocate /old/path /new/path --dry-run --json
uv run commissure sources relocate /old/path /new/path --json
```

If an ingest already ran at the new path and created a duplicate source, retire the duplicate first, then relocate the original. Retiring tombstones the source's current items and sets `sources.retired_at`; it refuses if anything downstream of the source has been reviewed.

```sh
uv run commissure sources retire <duplicate-source-id> --dry-run --json
uv run commissure sources retire <duplicate-source-id> --json
```

### Probe, Parse, and Measure

`commissure probe intake/<batch>` reads files on disk without a workspace. It reports file counts and extensions, table shapes (`possible_title_row`, `ragged_rows`, uncached formulas), DOCX heading problems (`heading_level_skips`, `possible_unstyled_headings`), plain-text diagnostics (size, encoding, line-ending mix, `U+FFFD`, and control/NUL counts), and a readability verdict for each PDF page.

`commissure run --step parse` runs the default parsers (`pdfplumber`, `docx`, `xlsx`, `csv`, `json`, `html`, `text`) in a bounded local process pool and stores text per item version, parser, and parser version, indexed for search. A parser's version includes a hash of its code and library versions, so an upgrade writes new rows beside the old ones.

- **Readability gate:** every PDF page is judged from its structure, not its character count: font encodings, `/ToUnicode` maps, Adobe Glyph List mappings for Type 3 fonts, the share of decodable glyphs, and image coverage. A page that fails is recorded with a reason (`image_only`, `image_dominant`, `no_text_layer`, `font_without_unicode_map`, `undecodable_glyphs`, `full_page_image_under_text`) and never passed on as text. A sparse title page with valid fonts passes as `readable`; a scanned page with a short Bates stamp fails as `image_dominant`. Undecodable glyphs on an otherwise readable page become `U+FFFD` with an `unmapped_glyphs` diagnostic, never `(cid:N)` strings or control bytes.
- **HTML:** the `html` parser reads one content root (`<main>`, else a single `<article>`, else `<body>` with `content_root_body`), drops navigation, scripts, forms, and hidden elements inside it (counted in `metadata.dropped`), and decodes by byte-order mark (UTF-8, UTF-32, UTF-16), then declared charset, then UTF-8 (`encoding_fallback` when it falls back to Windows-1252). `U+FFFD` (`replacement_chars`) and control characters other than tab, LF, CR, and form feed (`control_chars`) in the extracted text emit `warning` diagnostics.
- **Plain text:** the `text` parser reads `.txt` and `.md` items by byte-order mark (UTF-8, UTF-32, UTF-16), then strict UTF-8, then Windows-1252 (`encoding_fallback`), emitting one `document` block with exact decoded characters (including CR/LF and whitespace) so `Evidence.span` offsets index the original text without drift. `U+FFFD` (`replacement_chars`) and control characters other than tab, LF, CR, and form feed (`control_chars`) emit `warning` diagnostics without blocking downstream stages.
- **OCR:** `commissure run --step parse --parser ocr` runs a local Tesseract binary over the pages the gate rejected. Its text is a `warning` with per-page `ocr` flags, confidence, and orientation detection (`ocr_rotated_180`). A stage uses OCR text only when it asks for it: `Stage(..., text=("ocr", "default"))`.
- **Drift:** text is compared only under the same parser and parser version. A file whose bytes changed but whose text didn't (a touched PDF title, say) is classified `metadata_only`, not as a content change, and a parser upgrade is never mistaken for an edit upstream.

`commissure recon` measures the parsed corpus without changing it: locator-parent counts, lines repeated across items (headers and footers), identical texts under one parser version, table first-row signatures, unreadable pages, and OCR confidence.

---

## 4. Writing Stages

Modules in `recipe/` import each other relatively (`from .schema import ...`) and import core only from `commissure.api`, plus optional helpers from `commissure.patterns`.

```python
# schema.py
from commissure.api import Evidence
from pydantic import BaseModel, ConfigDict


class Report(BaseModel):
    model_config = ConfigDict(extra="forbid")
    workstream: str
    summary: str
    evidence: Evidence


class Consolidated(BaseModel):
    model_config = ConfigDict(extra="forbid")
    workstream: str
    count: int
```

```python
# extract.py
from commissure.api import Diagnostic, Evidence, Item, RecordEnvelope, RunContext

from .schema import Report


def extract(ctx: RunContext, item: Item) -> Report | RecordEnvelope[Report]:
    if not item.text or ":" not in item.text:
        return RecordEnvelope.quarantined(
            "missing_header",
            Diagnostic(code="missing_header", message="Expected 'workstream: summary'"),
        )
    workstream, summary = item.text.split(":", 1)
    span_start = item.text.index(summary.strip())
    span_end = span_start + len(summary.strip())
    return Report(
        workstream=workstream.strip(),
        summary=summary.strip(),
        evidence=Evidence.span(item, span_start, span_end, kind="summary_span"),
    )
```

```python
# recipe.py
from commissure.api import Check, Group, RunContext, Stage

from .extract import extract
from .schema import Consolidated, Report


def consolidate(ctx: RunContext, group: Group) -> Consolidated:
    return Consolidated(workstream=group.key, count=len(group.items))


STAGES = [
    Stage(
        "extract",
        extract,
        schema=Report,
        text="default",
        checks=(Check("/evidence", "Does the extracted summary match the source header?"),),
    ),
    Stage(
        "consolidate",
        consolidate,
        schema=Consolidated,
        subject="group",
        needs=("extract",),
        group_by=lambda item: item.upstream["extract"].workstream,
    ),
]
```

An item stage gets the parsed text as `item.text` and its layout as `item.structure`: `{"blocks": [...], "tables": [...], "metadata": {...}, "issues": [...]}`. Each block has a `kind` (`page`, `heading`, `paragraph`, `table`, `sheet`, `document`) and a half-open `start`/`end` into `item.text`, so a block's offsets are a ready `Evidence.span`. Headings carry `level` and `heading_path`, PDF blocks a `page`, and page blocks a readability `status` (`readable`, `unreadable`, `blank`). For page counts and OCR confidence, use `commissure.patterns.legibility(item.structure)`.

### Startup Checks

Before touching the workspace, `load_recipe` refuses a recipe with missing or empty `STAGES`, a schema without `ConfigDict(extra="forbid")`, a `needs` that doesn't name an earlier stage of a compatible subject kind, an unknown parser name, or stage parameters that aren't JSON.

### Subjects: Item, Group, Run

- **`item`:** one `Item`, with its read-only blob `path`, `text`, `structure`, and validated `upstream` payloads. An item without parsed text or without valid, current upstream payloads is recorded as `skipped` (`no_text`, `text_stale`, `upstream_missing`, `upstream_not_valid`, `upstream_out_of_date`) instead of reaching stage code.
- **`group`:** `group_by(item)` partitions complete items, and the stage gets `Group(key, items, excluded)` for one key.
- **`run`:** once over the workspace, as `Group("run", items, excluded)`.

In a group or run stage, an incomplete item lands in `group.excluded` with its reason when `group_by` can place it from the locator or another field every item has. A `group_by` that reads upstream payloads can't place it, so it stays unplaced. Name what was excluded in the result instead of dropping it. A group or run stage may also join item stages declared for different roles (`roles=("draft", "authority"), needs=("extract_draft", "extract_authority")`): core requires each upstream item stage only on items whose role that stage covers, so cross-role comparisons stay in stages (with checked evidence, schemas, and staleness) rather than in `INTERFACE`. `ctx.map(fn, items)` runs per-item work inside a group or run stage on the run's bounded thread pool. Stages return a schema model or a `RecordEnvelope` and never touch SQLite.

### Outcomes

Every subject a stage touches gets one outcome:

1. **`valid`:** the payload passed the stage's schema.
2. **`warning`:** the payload passed, with diagnostics worth seeing (OCR text, a soft domain anomaly).
3. **`quarantined`:** no record; a reason code and field-level diagnostics instead.
4. **`skipped`:** the subject wasn't eligible (`no_text`, `upstream_not_valid`).

The latest outcome and the latest valid one are kept apart. If a new version of an item is quarantined, its earlier valid record stays and shows as stale, never hidden.

### Evidence

A payload field of core's `Evidence` type is a checked pointer into the text the stage was given. Recipes never define their own, and build it with one of these:

- `Evidence.span(item, start, end, kind=...)`: an exact slice of the text.
- `Evidence.on_page(item, page, kind=...)`: one page.
- `Evidence.whole_item(item, kind=...)`: the item as a whole.

Keep `Evidence` in a field, list, tuple, or dict of the payload, never in a set: a set has no position to point at, so core refuses it.

When the outcome is written, core checks that the subject owns the item, the text row is the one supplied, the offsets are in range, and the slice equals the quote. A mismatch fails the run as a recipe bug. Core, never the recipe, fills in the page, whether the text came from OCR, and the OCR confidence. A stage may carry an `Evidence` copied unchanged from an upstream record. When the recipe cleaned or decoded the text it quotes (HTML entities inside a JSON field), the evidence points at the whole item and says so in its `kind`; it never points at a near match.

### Model Calls (`ctx.llm`)

Write schemas, coercions, and extraction rules in plain Python first, and call a model only for what needs judgment. `ctx.llm.extract` and `ctx.llm.complete` are the only way a stage reaches a model.

- **Check before building:** `uv run commissure model check <provider:model> [--base-url <url>] [--allow-remote] [--timeout S] [--json]` runs the same startup validation as a stage (remote refusal, required API key, local server probe) plus one small strict-schema `extract` call, reporting validation, latency, and token counts while writing nothing (`0` usable, `1` checked and unusable, `2` usage or config error).
- **Local unless allowed:** a remote provider is refused unless the stage sets `params={"allow_remote": True}`, which the operator approves in the contract. A local model server is probed before the run starts, so a missing server fails at once with a clear message.
- **Cached before validation:** raw responses are cached by content before the recipe's own checks run, so tightening a check later doesn't call the model again. Every call is logged with tokens, cost, latency, and status (`commissure inspect --call <id>` shows one).
- **Tolerant in, strict out:** common formatting quirks in a response are coerced before strict validation against the schema. Transient errors retry with backoff, and repeated failures trip a circuit breaker.
- **One worker on local models** by default (`workers=1`).

A model that returns a quote doesn't make evidence: the stage finds the quote in `item.text` and builds `Evidence.span` from where it lands.

### Deliverables

A deliverable is an ordinary run or group stage. It reads upstream payloads in memory, writes files into `ctx.outputs` (`<workspace>/outputs/<stage>/<run_id>/`), checks them structurally (the file exists, isn't empty, has the expected pages, sheets, or rows, and no external resource URLs), and returns a record describing them. List the template and brand files it reads in `Stage(..., assets=(...))`, so editing one makes the stage stale.

HTML deliverables render body fragments through `render_page` (`commissure/deliver/html.py`), which wraps them in the shared offline shell: `report.css`, `report.js`, Source Sans 3, and an optional `recipe/brand/brand.css`. With `report.js`, `table[data-sortable]` gets a filter, a pager over 25 rows, and CSV download, and `h2` to `h6` in the page fold until the next heading of the same or higher rank.

`report.css` defines chart tokens on `:root` (override them in `brand.css`) and chart primitives that need no JavaScript, so recipes never hard-code colors or reuse `--status-*` tokens as data series:

- **Tokens:** `--chart-cat-1` to `--chart-cat-8` (a categorical palette checked in OKLCH and for color blindness; the first 7 pass all-pairs separation) and `--chart-cat-rest`, `--chart-series` (`var(--brand-primary)`), `--chart-seq-1` to `--chart-seq-5`, `--chart-div-neg` / `--chart-div-mid` / `--chart-div-pos`, `--chart-wash`, `--chart-band`, `--chart-grid`, `--chart-axis-ink`, `--chart-label-on-dark`, and `--chart-label-on-light`.
- **Segmented bar and legend:**
  ```html
  <div class="chart-segbar" role="img" aria-label="Category split">
    <span class="chart-seg chart-on-dark" style="flex-grow: 48; background: var(--chart-cat-1);">48%</span>
    <span class="chart-seg chart-on-light" style="flex-grow: 22; background: var(--chart-cat-2);">22%</span>
  </div>
  <ul class="chart-legend">
    <li><span class="chart-swatch" style="background: var(--chart-cat-1);"></span>Category A</li>
    <li><span class="chart-swatch" style="background: var(--chart-cat-2);"></span>Category B</li>
  </ul>
  ```
- **Ranked bar list:** `.chart-bars > li` holding `.chart-bar-label`, `.chart-bar-track > .chart-bar`, and `.chart-bar-value` (or build it with `commissure.patterns.html.bar_list`).
- **Evidence quotes, original links, and review rates:** `commissure.patterns.html` provides `quote_html(ev, url=...)` (escaped citation with page, optional original link, and OCR badge), `bar_list(items)`, and `review_summary_html(report, review_url=...)` (renders `ctx.review_report()` or `view.review_report()` with `n`, error rate, Wilson 95% CI, superseded status, unrated spot checks, and honest empty state). On a served `INTERFACE`, `view.original_url(ev)` builds core's `/review/{html,tree,original}/<version>` link (leave `url=None` in offline `outputs/` files), and `view.records(stage)` excludes fallback records by default so dashboards agree with stages (pass `include_fallback=True` and check `rec.fallback` to include earlier valid records of quarantined items).
- **Chart.js:** `render_page(..., scripts=("chart.umd.min.js",))` also loads `charts.js`, which reads the tokens and sets `Chart.defaults`: page font, axis and grid ink, no animation, `index` hover tooltips (no color boxes on single-series charts), bars capped at 24px with a 4px top radius, and 2px round-joined lines. It colors datasets from `--chart-series` or `--chart-cat-*` (keyed by `dataset.key` through `CommissureCharts.colorFor(key, keys)`) and registers the `capLabels` and `referenceLines` plugins:
  ```html
  <div class="chart-canvas"><canvas id="daily-counts"></canvas></div>
  <div class="chart-canvas"><canvas id="cumulative-share"></canvas></div>
  <script>
    new Chart(document.getElementById("daily-counts"), {
      type: "bar",
      data: { labels: days, datasets: [{ label: "Count", data: counts }] },
      options: { maintainAspectRatio: false, plugins: { legend: { display: false }, capLabels: true } }
    });
    new Chart(document.getElementById("cumulative-share"), {
      type: "line",
      data: { labels: days, datasets: [{ label: "Share", data: shares, fill: "origin" }] },
      options: {
        maintainAspectRatio: false,
        plugins: {
          legend: { display: false },
          referenceLines: { bands: [{ start: "2026-05-01", end: "2026-05-15", label: "Closes May 15" }] }
        }
      }
    });
  </script>
  ```

### Entities and Edges

Evidence says where one result came from; the graph says how results connect: which comments raise which topic, which document cites which authority, which rule superseded which. A stage returns graph rows beside its payload, and core keeps them in two generic tables. Core owns their shape and provenance; the recipe decides what each `kind` means.

```python
return RecordEnvelope.valid(
    payload,
    entities=[EntitySpec(kind="topic", key="budget")],
    edges=[
        EdgeSpec(kind="about", source_item_key=item.key, target_entity_key=("topic", "budget")),
        EdgeSpec(kind="cites", source_item_key=item.key, target_unresolved="ref 12(b)"),
    ],
)
```

- An entity is named by `(kind, key)`, a stable key within its kind. An edge runs between entities or items, or to a `target_unresolved` reference kept as raw text.
- An edge's entity endpoint must name an entity in the same envelope, and each row's provenance (`item_version_ids`) must name item versions the subject owns. Item stages default to their own; a group or run stage must name at least one member on every row. A mistake fails the run.
- Rows belong to the outcome that carries them, so only the current snapshot shows: a rerun supersedes the old rows, a stale outcome's rows show `stale`, and an earlier run's graph stays in the archive. A group or run stage's graph changes only when a run of it completes, so a run cut short by `--limit` or an interrupt leaves the previous graph current.
- Read the graph with `ctx.entities(...)` / `ctx.edges(...)` (main thread), with `view.entities(...)`, `view.edges(...)`, and `view.search(...)` in an `INTERFACE`, or in `commissure inspect`, which summarizes it per stage and kind.

**Drawing the graph.** `commissure.patterns.graph_view` turns those rows into an interactive view. Load Cytoscape with `scripts=("cytoscape.min.js",)` on `render_page` (a deliverable) or on `Interface` (served); core's `graph.js` comes with it:

```python
from commissure.patterns.graph_view import graph_elements, graph_html

elements = graph_elements(view.entities(), view.edges(), labels={item_key: "c01.html"})
body = graph_html(elements, element_id="topics")  # a str of HTML; `| safe` in a template
```

- One node per entity `(kind, key)`, item, and unresolved target; rows with the same source, target, and kind become one edge with a count. An entity is labeled by its `label`, `name`, or `title` attribute, then its key; pass `labels` (keyed `(kind, key)` or `"item:<id>"`) for items, which otherwise show their key, and `links` for a URL the panel opens.
- The view has search, filters by node and link kind, unresolved targets behind a toggle, Focus on a node's neighborhood, a side panel, and PNG download. Above `max_nodes` (300) it opens on the most linked nodes, and nodes without a link wait for a search.
- Colors come from the `--chart-cat-*` tokens; stale rows are dashed. Selecting a link shows what it rests on: each `backed_by` quote with its file and page, and with `graph_elements(..., original_links=True)` a link to that page of the original on `commissure serve`'s `/review` pages (leave it off for a file opened without the server). The recipe's free `evidence` text shows below, marked as unchecked. When only some links are backed, a filter shows just those.

A graph row records which files it came from; the words it rests on live in the payload. Review samples payload fields, not graph rows, so keep every link a reader relies on in the payload too, with its `Evidence`, where core checks the span and a `Check` can sample it. Then name that same `Evidence` in the edge's `backed_by`: core finds it in the payload and links the edge to its checked evidence row, so `view.edges()` returns it resolved (file, page, quote, OCR) and the graph view shows it. There's no second copy and no second check. Evidence the payload doesn't carry fails the run. An `EdgeSpec`'s `evidence` stays free text that core doesn't check. `commissure inspect` counts the `backed` edges per kind.

```python
mention = Mention(topic="cost", evidence=Evidence.span(item, start, end, kind="topic"))
EdgeSpec(kind="about", source_item_key=item.key, target_entity_key=("topic", "cost"),
         backed_by=(mention.evidence,))
```

The example solution does this: each topic is a `Mention` with checked evidence in the payload and an `about` edge backed by it, each position a `states` edge backed by its `position_evidence`, and `recipe/interface.py` reads them back and draws them. `view.edges(kind="about", target_key=("topic", t))` names the comments, and each edge's `source_item_key` is the `subject_key` of the comment's record. A run stage that copies `Evidence` unchanged from upstream records into its payload can back its edges with it too (`patterns.currency.Link(backed_by=...)` passes it through).

**Authorities in effect.** When the graph tracks instruments that supersede, stay, withdraw, vacate, or amend each other, use `commissure.patterns.currency` instead of writing the rules again. Its module docstring states them: `resolve_currency`, `supersession_date`, `merge_claims` (one edge per source, kind, and target, never without evidence), `lineage` and `deciding_actors`, and `graph_rows`. The recipe keeps its own identities, payload schemas, and domain exemptions. A run stage that merges claims across files keeps the merged edges in its payload with `Evidence` copied unchanged from upstream records, which core accepts:

```python
from datetime import date

from commissure.api import Check, Evidence, Group, RecordEnvelope, RunContext, Stage
from commissure.patterns.currency import Claim, Link, Node, graph_rows, merge_claims
from pydantic import BaseModel, ConfigDict


class Edge(BaseModel):  # the recipe's own edge schema: MergedEdge.fields() fills it
    model_config = ConfigDict(extra="forbid")
    source_key: str
    source_files: list[str]
    kind: str
    target_kind: str
    target_key: str
    effective_date: date | None
    found_by: str
    evidence: list[Evidence]  # checked by core, sampled by review


class Links(BaseModel):
    model_config = ConfigDict(extra="forbid")
    edges: list[Edge]


def links(ctx: RunContext, group: Group) -> RecordEnvelope[Links]:
    items = {i.locator: i for i in group.items}
    claims = [  # one per action an upstream stage read, with the quote it rests on
        Claim(a.source, a.verb, "rule", a.target, (i.locator,), "text", a.evidence, a.date)
        for i in group.items
        for a in i.upstream["actions"].actions
    ]
    merged = merge_claims(claims, found_by_rank={"text": 0, "metadata": 1})
    nodes = ...  # Node(key, kind, files) per identity; kind=None for a one-file document
    rows = [Link(e.kind, e.source_key, e.target_key, True, tuple(e.source_files)) for e in merged]
    entities, edges = graph_rows(nodes, rows, items)
    payload = Links(edges=[Edge(**e.fields()) for e in merged])
    return RecordEnvelope.valid(payload, entities=entities, edges=edges)


Stage(
    "links",
    links,
    schema=Links,
    subject="run",
    needs=("actions",),
    checks=(Check("/edges/*/evidence/*", "Does this passage state the recorded action?"),),
)
```

`resolve_currency` and `lineage` then read the merged edges to decide which rules are in effect and whether a citation was already dead when it was made. For a draft checked against that corpus (or a solicitation checked for compliance obligations), `commissure.patterns.clearance` builds precedent rows (`precedent`, `Precedent`), coded findings (`Finding`, `rollup`), obligation statements anchored only by parsed citations (`find_obligations`, `Obligation`, `Anchor`), and prose replacement claims (`find_replacement_claims`, `ReplacementClaim`) as frozen Pydantic models whose `Evidence` core checks and indexes directly.

---

## 5. Running and Inspecting

Every command takes `--json`. In a solution folder, `--workspace` and `--recipe` default to `./workspace` and `./recipe` together: name a workspace (`--workspace` or `COMMISSURE_WORKSPACE`) and no recipe is assumed, so pass `--recipe` too. `commissure run` shows live progress on `stderr` when it's a terminal (`--progress` / `--no-progress` override), so cron runs stay quiet. Exit codes are the same everywhere:

- `0`: succeeded, or a clean `noop` when nothing changed
- `1`: the run or a gate failed
- `2`: usage, configuration, or recipe error
- `3`: another writer holds the workspace lock

A typical sequence:

```sh
uv run commissure probe intake/<batch> --json
uv run commissure run --step ingest --source intake/<batch> --role corpus --json
uv run commissure run --step parse --json
uv run commissure run --step parse --parser ocr --json   # optional
uv run commissure recon --json
uv run commissure run --step extract --limit 10 --json  # a slice first
uv run commissure run --step extract --json
uv run commissure run --step consolidate --json
```

### Checkpoints and Gates

- A stage checkpoints each subject in SQLite. An interrupted run or a slice (`--limit N`) resumes on the next invocation when the recipe fingerprint and parameters match; `--fresh` starts a new snapshot.
- A run fails when it discovers nothing, attempts nothing, or quarantines every subject it attempted, unless the `Stage` allows it. A run where every item is unchanged succeeds as a `noop`.
- A stage may add `gate(counts) -> list[str]` to enforce its own thresholds over `discovered`, `valid`, `warning`, `quarantined`, and `skipped`.

### Staleness

Each completed stage run is an append-only snapshot. Core fingerprints a stage from its declaration, its schema's JSON Schema, code it uses that's defined in `recipe.py`, and the bytes of `Stage.assets` and of every recipe module it reaches through relative imports. It hashes bytes, not behavior: a comment, an import order, or a formatter run changes the fingerprint. Each run records what it hashed, so `inspect` and `review` can name what changed.

- Editing one stage's code marks only that stage's results `code` stale. Upstream stages aren't affected, and nothing needs a manual version bump.
- Parameter changes, upstream results that changed, and new item versions are tracked separately, as `params`, `input`, and `version` stale.
- `inspect` and `review` compare against the recipe on disk when they have it (`--recipe`, or a solution folder), so an edit shows before any run.

### Inspect, Search, Prune

`commissure inspect` reads `state.db` without the lock or migrations, so it works while a run is going:

```sh
uv run commissure inspect --json                      # sources, runs, staleness, review exposure, drift, issues, model calls
uv run commissure inspect --only-errors               # just what was set aside, and why
uv run commissure inspect --subject item:26           # one subject: by item key, group key, locator, or unique filename
uv run commissure inspect --call 14                   # one cached model request and its raw response
uv run commissure inspect --workspace a --workspace b # workspaces side by side
```

"Review exposure" lists, per stage, how many current results are stale and why (`code 21 (recipe/extract.py changed), params 2`), the samples drawn from them, and how many verdicts the next run supersedes. Read it before rerunning a stage someone has reviewed. `--subject` shows every run that touched the subject, whether the original file still matches the stored bytes, `#page=N` links for parse diagnostics, the text per parser, current payloads, and resolved evidence with surrounding context and OCR confidence.

`commissure search` finds phrases in the current parsed text, with no lock and no model. Hits carry locator, parser, page, and character offsets. Stages can call `ctx.search(...)` on the main thread.

```sh
uv run commissure search "program improvement" --json
uv run commissure search "budget AND (personnel OR fringe)" --raw --parser ocr --json   # FTS5 syntax
```

`commissure prune` clears the text of superseded parses after a parser change or a core upgrade that re-parsed the corpus. It keeps every row, its hash, drift classification, and staleness, the newest text per item version and parser, and any text that evidence points at.

```sh
uv run commissure prune --dry-run --json   # back up state.db first (section 7); this previews by parser
uv run commissure prune --vacuum --json    # clear and compact; needs free disk about the size of state.db
```

Without `--vacuum`, prune frees pages inside `state.db` and reports what `VACUUM` would reclaim.

---

## 6. Reviewing Results

A stage declares what a reviewer should judge as `Check(pattern, question)`, where `pattern` is a JSON Pointer into the payload (`"/quotes/*"`). Core adds parse checks of its own (`parse:unreadable_pages`, `parse:ocr_pages`).

- Only a seeded random sample drawn from a complete, current stage snapshot counts toward an error rate. Spot checks are recorded and reported, never rated.
- A rate is `wrong / (correct + wrong)` for one sample, always shown with its n and Wilson 95% interval.
- Samples, instances, and verdicts are append-only; database triggers refuse updates and deletes. The latest verdict on an instance counts.
- Verdicts exist only in `workspace/state.db`. Back it up after every review session (section 7).

```sh
uv run commissure review checks                          # declared checks and their sizes
uv run commissure review sample --check extract:/evidence --n 30 --seed 42 --reviewer alice
uv run commissure review next                            # grade in the terminal
uv run commissure review record 12 correct --reviewer alice --note "Matches table row 3"
uv run commissure review spot --subject item:26 --check extract:/evidence --pointer /evidence
uv run commissure review carry 13 --reviewer alice       # after a rerun, on a new sample
uv run commissure review report --json                   # rates, intervals, whether each sample is current
```

Or in the browser: `uv run commissure serve --port 8000`, then `/review`. It shows the question, the passage highlighted in context, and the original at the cited page. Originals are served under `Content-Security-Policy: sandbox`; PDFs, raster images, plain text, JSON (as a collapsible tree), and HTML (as a sanitized, script-free view under `default-src 'none'`) show inline, while raw HTML, SVG, Office documents, and everything else stay downloads.

`serve` binds `127.0.0.1` and has no login, so reviewer names are whatever people type. Any other `--host` exposes the interface, its actions, and `/review` to anyone who can reach that address. Sharing belongs to the host (`AGENTS.md`, Boundaries): put a proxy with authentication in front, and give each solution its own origin (host or port), never a path prefix, because core's pages use root-relative URLs.

A deliverable stage with `reads_review=True` reads the current rates with `ctx.review_report()`, which returns the review snapshot taken when the run was planned, so it can publish rates beside its findings. A new verdict makes that stage stale.

### What Invalidates Review Work

A verdict is on one result of one run. Any run of a stage writes new results for every subject it covers, stale or not, so each sample drawn from the old ones becomes **superseded**: `review report`, `/review`, and the run's own output say so, and the old rate keeps describing the run it was drawn from. Draw a new sample, then `review carry` (or Confirm on `/review`) records the earlier verdicts on identical instances as yours, where they all agree. What makes results stale, and so forces that rerun before you can sample again:

| Change | Stale | Earlier verdicts | See it first |
|---|---|---|---|
| Any byte of a recipe file the stage imports or lists in `assets` (a comment, import order, `ruff --fix`, a reformat) | that stage, `code` | carry: values are unchanged | `inspect` names the file |
| `Stage(...)` declaration, payload schema, or code defined in `recipe.py` | that stage, `code` | carry where values are unchanged | `inspect` says which part |
| A check's question | nothing | unaffected | |
| Stage parameters (`--param`, or new `params=` defaults) | that stage, `params` | carry where values are unchanged | after the next run of any stage registers them |
| A changed original, re-ingested | its results, `version`; downstream, `input` | checks over `Evidence` don't carry (the evidence names the old version); other values carry where unchanged | `inspect` |
| An upstream rerun that changes what it produced | downstream, `input` | carry where values are unchanged | `inspect` |
| A core upgrade that changes a parser version (text reparsed into new rows) | nothing, when the text is identical | checks over `Evidence` carry when bytes, text, span, and page are unchanged; a different quote or page doesn't | the upgrade notes in `CHANGELOG.md`; once migrated (`prune --dry-run`), `inspect` |

A partial rerun (`--limit`) supersedes only the subjects it reran; a group or run stage's results change only when its run completes. In `ctx.review_report()`, each sample's state is `snapshot["status"]`, and `lines` cover every sample, so a deliverable that shouldn't publish a superseded sample's rate filters on that status.

---

## 7. Keeping Verdicts

Verdicts are the one original in a workspace. Everything else can be rebuilt from `intake/` and the recipe, but samples and verdicts are people's answers, and they live only in `workspace/state.db`. A rebuilt workspace starts with an empty verdict log. Commissure doesn't back them up, for the same reason it doesn't schedule runs: backups belong to the system owner's tools.

**Back up `state.db` with SQLite's own backup.** It makes a consistent copy even while `run` or `review` is writing:

```sh
sqlite3 workspace/state.db ".backup '/path/to/backups/state-$(date +%F).db'"
# or, compacted (refuses to overwrite an existing file):
sqlite3 workspace/state.db "VACUUM INTO '/path/to/backups/state-$(date +%F).db'"
# or, without the sqlite3 binary (Windows, slim Linux images), Python's own sqlite3 through uv:
uv run python -c "import sqlite3,sys; d=sqlite3.connect(sys.argv[2]); sqlite3.connect(sys.argv[1]).backup(d); d.close()" workspace/state.db "/path/to/backups/state-$(date +%F).db"
```

In PowerShell, write `$(Get-Date -Format yyyy-MM-dd)` for `$(date +%F)`. Close the destination as the Python line does; an unclosed one leaves `-wal` and `-shm` files beside the copy. Check each backup before relying on it. It should print `ok` and the live database's verdict count:

```sh
sqlite3 /path/to/backups/state-<date>.db "PRAGMA integrity_check; SELECT count(*) FROM verdicts;"
uv run python -c "import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); print(c.execute('PRAGMA integrity_check').fetchone()[0], c.execute('SELECT count(*) FROM verdicts').fetchone()[0])" /path/to/backups/state-<date>.db
```

Never copy a live `state.db` with `cp` or a file-sync tool. Committed changes can still sit in `state.db-wal`, and a copy without it is behind or corrupt. Point file-level backup tools (Time Machine, restic, rsync) at the `.backup` output, not the live database, or use a SQLite replicator such as Litestream for continuous copies.

`state.db` alone keeps every verdict. For a full restore without re-ingesting, also copy `blobs/` with any file tool, after the `state.db` backup. It holds the bytes the review page shows. Blobs are content-addressed, written under a temporary name, and never rewritten, so every blob the backup refers to is already in place.

To restore, stop `run` and `serve`, move the old `state.db`, `state.db-wal`, and `state.db-shm` aside, and copy the backup in as `workspace/state.db`. A leftover `-wal` file beside a restored database can corrupt it.

**Keep a text record in git (optional).** The verdict log is small even when `state.db` is gigabytes, and a dump of it is a readable, diffable record of who judged what:

```sh
sqlite3 workspace/state.db ".dump review_samples review_instances verdicts" > review/verdicts.sql
```

The tables are append-only and dump in row order, so each commit's diff is exactly the new samples and verdicts. The dump holds reviewer names and notes, and a solution's repository is its release, so commit it only where the client may see them. It's a record, not a restore path: its rows refer to this workspace's outcome ids and `item:<id>` subject keys, which a rebuilt workspace assigns differently, and it has no append-only triggers. Never load it into another workspace; restore from a database backup.

---

## 8. Testing a Solution

Commissure registers a pytest plugin that provides the `commissure_run` fixture: a `commissure.testing.Pipeline` bound to `tmp_path / "workspace"` and the solution's `recipe/`. Use it instead of wrapping `CliRunner` or querying core's tables:

```python
def test_extract_and_tally(commissure_run):
    # Folders outside tmp_path (such as intake/<batch>) are copied into tmp_path first.
    assert commissure_run.ingest("intake/comments", role="comment").exit_code == 0
    for report in commissure_run.steps("parse", "extract", "tally").values():
        assert report.exit_code == 0, report

    # Current outcomes per stage, keyed by locator (item), group key (group), or "run" (run):
    # each entry has .outcome, .reason, .codes, and .payload (also accessible as dict keys).
    extract = commissure_run.records("extract")
    assert extract["c09.html"].outcome == "warning"
    assert extract["c09.html"].reason == "no_position_phrase"
    assert extract["c10.html"].outcome == "quarantined"
    assert extract["c23-scan.pdf"].outcome == "skipped"  # quarantined at parse -> no_text

    tally = commissure_run.records("tally")["run"].payload
    assert tally["comments"] == 21
```

For a module-scoped pipeline (`tmp_path_factory`), build `Pipeline(tmp / "workspace", ROOT / "recipe")` directly (`from commissure.testing import Pipeline`). Its methods are `.load()`, `.ingest(source, role="corpus", *flags)`, `.parse(parser=None, *flags)`, `.stage(name, *flags)`, `.steps(*names)`, `.records(stage)`, `.review(subcommand, *args, reviewer=None)`, `.render(path="/", *, query=None)`, and `.workspace`. `.render(...)` renders the recipe's `INTERFACE` in-process and read-only (no server or port), using the same `InterfaceView` and external-resource guard as `commissure serve` — pass `query={"q": "..."}` for GET forms, and call it before any run to test the empty state. None of the CLI methods assert on `.exit_code`, so a test can check for failure codes (`1`, `2`, `3`) directly.

To test `INTERFACE.actions` without importing `commissure.serve` internals or starting an HTTP server, check that `.render("/")` emits the expected `<form action="/actions/...">` and a `csrf_token` field with a non-empty `value`, then call the registered handler in-process with `ActionContext(run.workspace, run.load())` (`ActionContext` and `ActionError` are in `commissure.api`) and a read-only `MappingProxyType(form)` (matching what `commissure serve` passes): assert `ActionError` on bad input and check `.records(...)` and `.render("/")` afterwards. When an action reads `ctx.solution_dir` (such as `intake/<batch>`), copy `recipe/` into `tmp_path` beside synthetic fixtures and bind `Pipeline(tmp / "workspace", copied_recipe)`, since `commissure_run.load()` points `ctx.solution_dir` at the real solution directory. Core enforces and tests HTTP `403` CSRF rejection before recipe code runs, so solution tests do not need to re-test it.

---

## 9. Upgrading and Releasing

### Upgrading Core

The agent runs `uv lock --upgrade-package commissure && uv sync`, then `uv run commissure agent-kit`, which replaces `.agents/commissure/` with the new version's rules, guide, and skills. It reads every **Upgrading** entry in core's `CHANGELOG.md` since the old version and acts on the ones that apply, then:

1. `uv run pytest`;
2. if the release adds a schema migration, back up `state.db`, then `uv run commissure prune --dry-run` to migrate without running a stage;
3. `uv run commissure inspect`, and report any stage the upgrade made stale and the verdicts its next run would supersede (section 6, "What Invalidates Review Work").

The operator reviews the diff (`uv.lock`, `.agents/commissure/`, recipe changes) and commits. To try an unreleased core change against a solution without touching its lock, a contributor with a core checkout runs `uv run --with-editable ../commissure pytest` from the solution.

### Releasing

A solution's repository at a tag is its release. The client clones it (or receives a `git archive` of the tag), runs `uv sync`, then the commands in its `README.md`. `uv.lock` pins the exact `commissure` version, installed from PyPI. The agent proposes the version bump and a client-facing `CHANGELOG.md` entry and runs the tests; the operator commits, tags, and pushes or hands over the repository:

```sh
# bump version in pyproject.toml, add its CHANGELOG.md entry, then:
uv run pytest
git commit -am "Release 0.2.0" && git tag v0.2.0
```

`intake/` and `workspace/` are never tracked, so client data never ships. Leave internal notes out of an archive with `export-ignore` in `.gitattributes`, or keep them out of the repository.

---

## 10. Optional Tools

### Tesseract (OCR)

The `ocr` parser drives a local Tesseract binary (Apache-2.0). Pin it, so a routine OS upgrade doesn't change the `ocr` parser version and mark OCR results stale:

```sh
brew install tesseract   # Debian/Ubuntu: apt install tesseract-ocr && apt-mark hold tesseract-ocr
brew pin tesseract
tesseract --version      # recorded in every ocr row, e.g. tesseract=5.5.3
```

To upgrade on purpose: `brew unpin tesseract && brew upgrade tesseract && brew pin tesseract`, then rerun `--parser ocr` in solutions that use OCR. Without Tesseract, everything else works, and `--parser ocr` exits `2` with an install hint.

### Word Templates (`commissure[docx]`)

Core's dependencies are permissive. A recipe that renders `.docx` templates with `docxtpl` (LGPL-2.1-only) opts in by depending on `commissure[docx]` instead of `commissure`. Reading Word files needs no extra.

### Git LFS

Solutions keep `intake/` and `workspace/` local by default. A solution that opts into tracking its corpus in git stores the binaries in Git LFS (`brew install git-lfs && git lfs install`, then `.gitattributes` in the solution).
