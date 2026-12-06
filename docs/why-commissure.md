# Why Commissure

A coding agent can turn a folder of PDFs, Word files, and spreadsheets into findings in an afternoon. Making those findings hold up is the slower part: every quote checked against its page, unreadable pages caught rather than read as blank, accuracy measured rather than eyeballed, every version kept, and a design small enough that someone can review it. These practices are easy to skip under deadline, and each one skipped is a liability later.

Commissure is the open-source layer that builds them in. The agent writes the domain part of a solution (what to extract, how to judge it, what to deliver); Commissure supplies the evidence checks, the review loop, the history, and local storage, and its rules keep the agent working within those guardrails. Everything else, from scheduling to network access, it leaves to infrastructure you already trust.

Every claim on this page can be seen in the five-minute example (`uvx commissure new demo --example`) or with the command named beside it. If you'd rather see the mechanics first, start with [Under the Hood](#under-the-hood).

## Agent-Built From Scratch vs. Built on Commissure

| Agent-built from scratch | Built on Commissure |
| --- | --- |
| Quotes whatever the model returned | Every quote is checked against the page text before it's saved; a mismatch fails the run |
| Skips scanned pages silently, as empty text | Unreadable pages are set aside with a reason, for local OCR or a person |
| "Looks right" | A seeded random sample, graded beside the originals, gives an error rate with its interval |
| Each rerun overwrites the last | Every input version, run, and verdict is kept, and Commissure says what changed and what to re-check |
| Every design decision is new code to review | A small, documented core and the same rules in every solution; security left to your infrastructure |

---

## 1. Every Result Shows Its Source

**What you get:** Each result points at the document version, the page, and the exact passage it rests on. A reviewer opens the original beside the result without reading code.

**How it works:** Recipes embed core's `Evidence` type in their results. When a result is saved, core checks that the quoted span exists, is in range, and matches the extracted text character for character, and fails the run if not: a wrong quote is a bug, not bad data. Core, not the recipe, works out the page number and whether the text came from OCR. Before any recipe code runs, a per-page readability gate judges every PDF page from its fonts, character maps, and image coverage; pages that fail are recorded with a machine-readable reason and never passed on as text. Local OCR can recover them, marked as OCR with its confidence.

**See it:** `commissure serve`, then `/review`: the highlighted passage beside the original. `commissure probe intake/<batch>` reports page readability before anything is ingested.

**Limits:** Evidence proves where a result came from, not that it's right. Whether a passage supports a paraphrase or a model's judgment is the reviewer's call, which is what the next section measures.

## 2. You Know How Often It's Wrong

**What you get:** An error rate for each kind of result, with its sample size and 95% interval, from a person grading a random sample against the originals. For example: 3 wrong of 150, 2.0% (0.7% to 5.7%).

**How it works:** A stage declares the questions a reviewer should answer about its results (`Check("/position_evidence", "Does this passage state the recorded position?")`). A seeded random sample is drawn from one complete, current run. Reviewers grade each instance correct, wrong, or unclear, in the browser or the terminal. Only random samples count toward a rate; spot checks are recorded but never rated. Verdicts are permanent: the database refuses to edit or delete them, and the latest verdict on an instance counts. When a stage changes and reruns, Commissure marks the samples drawn from the old run as superseded, shows earlier verdicts on identical results so a reviewer can confirm them rather than regrade, and lists, before you rerun, which verdicts a rerun would supersede. A deliverable stage can read the current rates and publish them alongside its findings; a new verdict marks it out of date.

This is the loop that makes a solution improvable rather than just runnable: sample, grade, find the pattern in the wrong ones, fix the stage, rerun, re-sample.

**See it:** `commissure review checks`, `commissure review sample --check <id> --n 30`, grade in `/review`, then `commissure review report`. The guide's "Reviewing Results" and "What Invalidates Review Work" sections cover the details.

**Limits:** The rate is only as good as the sample and the reviewers. Reviewer names are self-declared; there are no accounts.

## 3. Nothing Is Lost

**What you get:** The full history of what went in, what came out, and what people said about it, plus an explanation of what changed between runs.

**How it works:**
- **Inputs:** Each file is stored once by content hash, exactly as ingested. A file that changes becomes a new version linked to its predecessor; a file that disappears gets a tombstone. Originals in `intake/` are never modified.
- **Runs:** Every stage run is a snapshot. Rerunning adds a new one; earlier results stay in the archive, and a newer failure never hides an earlier valid result (it's shown as stale instead).
- **Drift:** Commissure tells apart a document that changed, a document whose bytes changed but whose text didn't (a metadata edit), a parser that changed, and stage code or parameters that changed. Each marks only the results it affects, and the run records which parts of the code it hashed, so `inspect` can name what changed.
- **Human input:** Evidence rows and verdicts are append-only, enforced by database triggers.

No normal command deletes an original, a result, or a verdict. The one cleanup command, `commissure prune`, clears only the text of superseded parses, which can be regenerated from the stored bytes; their hashes stay.

**See it:** Edit a line in a stage, then `commissure inspect`: the stage shows as stale, and Review exposure lists the verdicts a rerun would supersede. `commissure inspect --workspace a --workspace b` compares workspaces side by side.

**In development and in deployment:** On a developer's machine, the developer controls the files, as they should. In deployment, the promise rests on practice rather than on the app (see "Recommended Deployment"): code reaches the workspace only through a reviewed pull request with tests in CI, so no unreviewed change touches the data, and the volume under the workspace is snapshotted like any other system of record.

## 4. Small on Purpose

**What you get:** A core small enough to audit, and security from controls you already trust instead of controls you would have to take on faith.

**How it works:** Commissure deliberately doesn't build what infrastructure does well:

| Need | Handled by |
| --- | --- |
| Model and network access | Your network: on a host with no outbound route, an outside model is unreachable, not just refused |
| Scheduling | `cron`, `launchd`, or `systemd`, with lockfiles and exit codes Commissure provides |
| Login, TLS, sharing | A reverse proxy in front of `commissure serve` |
| Deployment | Your repository, pull requests, and CI |
| Backups | Your snapshots of the workspace volume |

What it does add inside is evidence and safe defaults:

- **One model channel:** Recipes call models only through `ctx.llm`, named as `provider:model` (local servers such as Ollama or llama.cpp, or OpenAI-compatible, Anthropic, and OpenRouter endpoints, each with an optional `base_url`). A model that isn't on the local machine is refused unless the stage sets `allow_remote=True`, which the operator approves in the solution's contract. Every call is logged with provider, model, token counts, cost, latency, cache use, and status. Responses are cached by content, so tightening a check later doesn't call the model again, and a call that fails is recorded as a warning or quarantine, never replaced with a default value.
- **Local data:** One SQLite database, the stored input files, and rendered outputs, all in a local workspace. HTML deliverables and the review page carry their own assets, with no external scripts, fonts, or analytics. OCR runs on a local Tesseract binary. Secrets come from the environment, are never read by core, and are masked in logs.
- **Permissive dependencies:** Core's dependencies use permissive licenses (MIT, BSD, Apache-2.0, ISC, and kin). The two exceptions (an optional extra for Word templates, and an LGPL library bundled inside one dependency's prebuilt wheel) are recorded with the reason and what each would oblige, which is nothing when running from source or a uv environment.

**See it:** `commissure inspect` totals model calls by run and by model, and `commissure inspect --call <id>` shows one request and its raw response. `commissure licenses` (or `--json`) prints every dependency's license and the recorded exceptions.

**Limits:** The model channel is a convention with a ledger, not a sandbox: recipe code is Python. The boundary is the network, which is where it belongs.

## 5. Guardrails for Your Agent

**What you get:** An agent that follows these practices from its first command, and stops at the points where a person should decide.

**How it works:** `commissure new` copies core's rules, reference docs, and workflow skills into every solution, versioned with the package. The lifecycle splits work between the agent and the operator:

1. The operator puts documents in `intake/` and describes the job in `docs/notes.md`.
2. The agent measures the documents (readability, structure, repeated text) and writes a contract: what it will extract, from what, how results will be checked, and any model use. It stops.
3. The operator approves the contract.
4. The agent builds one stage at a time on a small slice, with tests it has shown can fail, and stops.
5. The operator inspects results, grades a sample, and approves the next stage.

Results must fit strict schemas, so a model's stray fields or a renamed key fail validation instead of slipping through. When a solution needs something core doesn't do, the agent doesn't patch core in place: it drafts a public request with a synthetic example and no client data, and keeps a workaround in the solution meanwhile.

Because every solution follows the same rules, layout, and review loop, a solution one team built is quick for another to review.

**See it:** The example's `AGENTS.md` and `.agents/commissure/`; the [Solution Developer Guide](../commissure/kit/docs/solutions.md).

---

## Under the Hood

Commissure is a Python package with a command-line tool. You write a **recipe**: ordinary Python functions and Pydantic models, one per step of the job. Core runs them over your documents and records everything in one local **workspace**. There is no server, no external database, and no queue.

```text
intake/<batch>/            your files, never modified
     │  commissure run --step ingest
     ▼
blobs/ + item versions     exact bytes by SHA-256; a changed file becomes a new version
     │  commissure run --step parse
     ▼
extracted text             per page, readability-gated, full-text indexed; optional local OCR
     │  commissure run --step <stage>         ← your recipe starts here
     ▼
outcomes + records         valid, warning, quarantined, or skipped; schema- and evidence-checked
     │
     ├──▶ outputs/              files your stages write (HTML, CSV, XLSX, DOCX)
     ├──▶ commissure serve      your web pages (INTERFACE) and /review
     └──▶ commissure review     samples, verdicts, error rates
```

### What You Write, What Core Does

| You write, in `recipe/` | Core does |
| --- | --- |
| A Pydantic model per stage, with `extra="forbid"` | Validates every result against it; an unknown or missing field is an error, never dropped |
| A function per stage, over one item, a group of items, or the whole run | Picks eligible subjects, runs them on a bounded thread pool, checkpoints each to SQLite, resumes after an interruption |
| `Evidence.span(item, start, end)` beside each quoted value | Checks the span against the text; adds the page and OCR origin |
| `Check(field, question)` for what a reviewer should verify | Seeded samples, the verdict log, error rates |
| `ctx.llm.extract(Schema, ...)` where a step needs judgment | Caching, the call ledger, retries, a circuit breaker, refusal of remote models unless allowed |
| `STAGES = [...]` in `recipe.py`, plus optional deliverable stages and `INTERFACE` pages | Fingerprints each stage's code, schema, parameters, and assets, and marks results stale when any of them change |

A complete stage, small enough to read in one go:

```python
# recipe/schema.py
class Award(BaseModel):
    model_config = ConfigDict(extra="forbid")  # an unexpected key fails validation
    total: str
    evidence: Evidence                         # where it came from; core checks it

# recipe/extract.py
TOTAL = re.compile(r"Total award: \$[\d,]+")

def extract(ctx: RunContext, item: Item) -> Award | RecordEnvelope[Award]:
    m = TOTAL.search(item.text)
    if not m:
        return RecordEnvelope.quarantined(
            "no_total", Diagnostic(code="no_total", message="No award total line.")
        )
    return Award(
        total=m.group(0).split("$")[1],
        evidence=Evidence.span(item, m.start(), m.end(), kind="total_line"),
    )

# recipe/recipe.py
STAGES = [
    Stage("extract", extract, schema=Award, text="default",
          checks=(Check("/evidence", "Does this line state the award total?"),)),
]
```

A document without the line is quarantined with a reason, not skipped or filled with a default. Where a step needs judgment, the function calls `ctx.llm.extract` instead of a regex; the model returns a quote, the stage finds it in the text (an exact match, never a near one), and the same span check and review loop apply.

Recipes import only from `commissure.api` (and optionally `commissure.patterns`); solution tests use `commissure.testing`. That surface is the contract between core and every solution, and core's tests pin it.

### The Workspace

- **`state.db`:** one SQLite file holding item versions, extracted text and its full-text index, runs, outcomes, records, evidence, the graph, the model call ledger and cache, and the review tables.
- **`blobs/`:** every ingested file's exact bytes, stored by hash.
- **`outputs/`:** deliverables, one folder per stage and run.

Everything except verdicts is derived from `intake/` and the recipe, and can be rebuilt (model answers may differ on a rebuild without the cache). Verdicts are human input, so the workspace is backed up, not rebuilt.

### A Solution Project

```text
my-solution/
  recipe/               stages, schemas, optional INTERFACE
  tests/                pytest, driven through commissure.testing
  docs/notes.md         the job, in plain language
  AGENTS.md             the contract: what this solution extracts and how it's checked
  .agents/commissure/   core's rules, docs, and skills for the agent, versioned with core
  pyproject.toml        depends on commissure; uv.lock pins the exact version
  intake/  workspace/   inputs and state, never committed
```

### The Commands

- `commissure new`: start a solution (`--example` for a working one).
- `commissure probe`: measure files before ingesting (readability, structure, table shapes).
- `commissure run --step <name>`: ingest, parse, or run a stage (`--limit` for a slice).
- `commissure inspect`: what ran, what's stale and why, quarantine reasons, model calls.
- `commissure search`: phrase or boolean search over the extracted text, no model involved.
- `commissure review`: sample, grade, and report error rates from the terminal.
- `commissure serve`: the recipe's web pages and `/review`, on localhost.

### The Stack

Python 3.12+, Pydantic v2, and SQLite from the standard library (WAL mode, FTS5). pdfplumber and pypdfium2 read PDFs, python-docx and openpyxl read Office files, and Tesseract (through pytesseract) does local OCR. Model calls go through pydantic-ai; the CLI is Typer and Rich; HTML is Jinja2. Twelve direct runtime dependencies, all permissively licensed; `commissure licenses` reports the full tree, including two recorded exceptions and what each would oblige.

The full picture: [Architecture & Core Concepts](../commissure/kit/docs/architecture.md) and the [Operator & Recipe Reference](../commissure/kit/docs/guide.md).

---

## Recommended Deployment

Commissure doesn't deploy anything; these are the practices it's designed around:

- **Deploy from the repository.** A solution's repository at a tag is its release (guide, "Releasing a Solution"). The host installs from that tag with `uv sync`; `uv.lock` pins the exact `commissure` version.
- **Change by pull request only.** Every change to `recipe/` is reviewed before it reaches the host, with `uv run pytest` running in CI. Agents don't push; people merge.
- **Isolate the host.** Give the host no outbound network access, or only routes to approved model endpoints. Point `base_url` at those endpoints.
- **Snapshot the workspace.** Verdicts live only in the workspace's `state.db`; back it up like any system of record (guide, "Keeping Verdicts").
- **Schedule and serve with the OS.** Use `cron` or `systemd` for runs, and a reverse proxy in front of `commissure serve` for access and TLS, one origin per solution.

## For Public-Sector and Regulated Teams

Commissure doesn't certify anything. It gives an assessor or an oversight body things to inspect:

- **Provenance:** for any finding, the exact file bytes, page, and passage it came from, and the stage code that produced it.
- **Measured accuracy:** error rates with sample sizes and intervals, from append-only human verdicts.
- **Model use:** a ledger of every call, by model, and the contract line that approved any remote use.
- **History:** every input version, run, and verdict kept in one file per workspace, which becomes a self-contained archive when the work ends.
- **A small surface:** a short dependency list with a license report, no outbound calls by default, and security delegated to controls the organization already operates and audits.

It is a Python package rather than a hosted service, so it runs inside an environment you already control and adds no vendor that sees your documents. Each solution is its own repository, so one office's work never ships inside another's.

## What It Doesn't Do

- **Hosted service:** It runs where you install it; unattended runs use the operating system's scheduler.
- **Multi-user server:** `commissure serve` is one solution for one person, with no login. Sharing, authentication, and TLS belong to your infrastructure.
- **Decisions:** It produces cited evidence for people to judge, never decisions on its own.
- **No-code:** Building a solution takes someone who knows the work, directing a coding agent. Running one doesn't.
- **Chat over documents or bulk form extraction:** Other tools do those well. Commissure is for findings someone will later have to defend.

## Try It

```sh
uvx commissure new demo --example && cd demo && uv sync
```

Then follow the example's `README.md`: four steps, then `uv run commissure serve` for the results and `/review` to grade a sample. Next: the [Solution Developer Guide](../commissure/kit/docs/solutions.md), the [Operator & Recipe Reference](../commissure/kit/docs/guide.md), and [Architecture & Core Concepts](../commissure/kit/docs/architecture.md).
