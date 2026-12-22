# Why Commissure

A coding agent can turn a folder of PDFs, Word files, and spreadsheets into findings in an afternoon. The hard part is making those findings hold up when someone asks where a number came from, or how often the method gets it wrong.

Commissure answers both. The agent writes the part specific to your job: what to extract, how to judge it, what to deliver. Commissure checks every citation, measures the error rate, keeps every version, and stays small enough to audit.

What happens to a document:

```mermaid
flowchart TB
    accTitle: What happens to a document
    accDescr: Documents are kept as received and read page by page. Your steps turn each one into findings that cite a page and passage, or set it aside with a reason. A person grades a random sample of the findings, which gives the error rate the report carries and shows which step to fix and rerun.

    docs["Your documents<br/>kept exactly as received"]
    read["Read every page<br/>unreadable ones are flagged"]
    steps["Run your steps<br/>rules, search, and a model<br/>where a step needs judgment"]
    findings["Findings<br/>each cites its page and passage,<br/>checked before it is saved"]
    aside["Set aside with a reason<br/>never dropped or guessed"]
    grade["A person grades a random sample<br/>beside the originals"]
    report["Summary, dashboard, or report<br/>with its error rate"]

    docs --> read --> steps --> findings --> grade
    grade -- "error rate" --> report
    steps -.-> aside
    grade -. "fix the step, rerun" .-> steps
```

You can check every claim on this page in the example solution (`uvx commissure new demo --example`) or with the command named beside it.

## 1. Every Result Shows Its Source

Each result points at the document version, the page, and the exact passage it rests on. A reviewer opens the original beside the result without reading code.

**How:** When a stage saves a result, core checks that its quoted passage exists in the extracted text, character for character. A mismatch fails the run, because a wrong quote is a bug in the stage. Core works out the page number and whether the text came from OCR, so a stage can't get those wrong. When a model is involved, it returns a quote and the stage finds that quote in the text; a near match doesn't count.

Before any stage runs, each PDF page is checked for readable text, from its fonts, character maps, and image coverage. A page that fails is set aside with a reason instead of being read as blank, and local OCR can recover it, marked as OCR with its confidence. A document missing what a stage needs is quarantined with a reason, never filled in with a default.

**See it:** `commissure serve`, then `/review`, shows the highlighted passage beside the original. `commissure probe intake/<batch>` reports page readability before anything is ingested.

**Limits:** A citation proves where a result came from. Whether the passage supports a summary or a model's judgment is the reviewer's call, and the next section measures that.

## 2. You Know How Often It's Wrong

Each kind of result gets an error rate with its sample size and 95% interval, from a person grading a random sample against the originals. For example: 3 wrong of 150 (2.0%, 95% CI 0.7% to 5.7%).

**How:** A stage declares the question a reviewer answers about each result, such as "Does this passage state the recorded position?" Commissure draws a seeded random sample from one complete run, and reviewers mark each instance correct, wrong, or unclear, in the browser or the terminal. Only random samples count toward a rate; spot checks are recorded but never rated. Verdicts can't be edited or deleted, and the latest one on an instance counts. A deliverable can publish the current rates beside its findings.

When a stage changes and reruns, samples from the old run are marked superseded. Earlier verdicts on identical results can be confirmed instead of graded again, and `commissure inspect` lists the verdicts a rerun would supersede before you run it.

That loop is how a solution improves: sample, grade, find the pattern in the wrong ones, fix the stage, rerun, sample again.

**See it:** `commissure review sample --check <id> --n 30`, grade in `/review`, then `commissure review report`.

**Limits:** A rate is only as good as its sample and its reviewers. Reviewer names are self-declared; there are no accounts.

## 3. Nothing Is Lost

Commissure keeps what went in, what came out, and what people said about it, and explains what changed between runs.

- **Inputs:** Each file is stored once, by content hash, exactly as ingested. A changed file becomes a new version linked to the old one, and a removed file is marked as removed. Files in `intake/` are never modified.
- **Runs:** Each stage run is a snapshot. A rerun adds a new one, and a newer failure never hides an earlier valid result; the result shows as stale instead.
- **Changes:** Commissure tells apart a changed document, a metadata-only edit (new bytes, same text), a changed parser, and changed stage code or settings. Each marks only the results it affects, and `inspect` names the file that changed.
- **People's input:** Citations and verdicts are append-only, enforced by the database.

No normal command deletes an original, a result, or a verdict. `commissure prune` clears only the text of superseded parses, which can be regenerated from the stored files.

**See it:** Edit a line in a stage, then run `commissure inspect`. The stage shows as stale, with the verdicts a rerun would supersede.

**Limits:** On a developer's machine, the developer controls the files. In deployment, the guarantee comes from practice (see [Recommended Deployment](#recommended-deployment)): code reaches the workspace only through a reviewed pull request, and the workspace volume is snapshotted.

## 4. Small on Purpose

Commissure leaves to your infrastructure what it already does well. That means less code to audit, and security from controls you already run.

| Need | Handled by |
| --- | --- |
| Model and network access | Your network. On a host with no outbound route, an outside model is unreachable. |
| Scheduling | `cron`, `launchd`, or `systemd`, with the lockfiles and exit codes Commissure provides |
| Login, TLS, sharing | A reverse proxy in front of `commissure serve` |
| Deployment | Your repository, pull requests, and CI |
| Backups | Snapshots of the workspace volume |

Inside, Commissure adds evidence and safe defaults:

- **One model channel:** Stages call models only through `ctx.llm`: local servers such as Ollama or llama.cpp, or OpenAI-compatible, Anthropic, and OpenRouter endpoints. A remote model is refused unless the stage allows it, and the operator approves that in the solution's contract. Every call is logged with model, tokens, cost, latency, and status. Responses are cached by content, so tightening a check later doesn't pay for the same call twice. A failed call is recorded as a warning or a quarantine, never replaced with a default.
- **Local data:** One SQLite file, the stored input files, and the outputs, in one folder. HTML reports and the review page carry their own assets, with no external scripts, fonts, or analytics. OCR runs locally. Secrets come from the environment and are masked in logs.
- **Permissive licenses:** Twelve direct runtime dependencies, all MIT, BSD, Apache-2.0, or similar. Two exceptions are recorded with what each would oblige: an optional extra for Word templates, and an LGPL library bundled in one dependency's prebuilt wheel. Running from source or a uv environment obliges nothing.

**See it:** `commissure inspect` totals model calls and cost by run and model. `commissure licenses` prints every dependency's license and the recorded exceptions.

**Limits:** The model channel is a convention with a ledger. Stage code is Python and could open its own connection, so the real boundary is the network.

## 5. Guardrails for Your Agent

The agent follows these practices from its first command, and stops where a person should decide.

`commissure new` copies core's rules, reference docs, and workflow skills into every solution, versioned with the package, for Claude Code, Codex, Cursor, or any agent that reads `AGENTS.md`. The work splits between the agent and you:

1. You put documents in `intake/` and describe the job in `docs/notes.md`.
2. The agent measures the documents (readability, structure, repeated text) and writes a contract: what it will extract, from what, how results will be checked, and any model use. It stops.
3. You approve the contract.
4. The agent builds one stage at a time on a small slice, with tests it has shown can fail, and stops.
5. You inspect the results, grade a sample, and approve the next stage.

Results must match strict schemas, so a stray field or a renamed key fails instead of slipping through. When a solution needs something core doesn't do, the agent doesn't patch core. It drafts a public request with a synthetic example and no client data, and works around the gap in the solution meanwhile.

Every solution follows the same rules, layout, and review loop, so one team's solution is quick for another to review.

**See it:** The example's `AGENTS.md` and `.agents/commissure/`, and the [Solution Guide](../commissure/kit/docs/guide.md#1-the-lifecycle).

## Under the Hood

Commissure is a Python package and command-line tool. You write a recipe: Python functions and Pydantic models, one per step. Core runs them over your documents and records everything in one local workspace, with no server, external database, or queue.

What you write, what core does, and where the two meet (thick borders are yours):

```mermaid
flowchart TB
    accTitle: What you write, what core does, and where the two meet
    accDescr: Core ingests and parses your files, then its runner calls each stage in your recipe. Each result goes back through core's checks before it is saved, and from there to review and to your web pages. A stage reaches a model only through ctx.llm. Core records everything in the workspace folder.

    subgraph core ["Commissure core"]
        ingest["ingest<br/>exact bytes, every version"]
        parse["parse<br/>text per page, readability check,<br/>optional local OCR"]
        runner["runner<br/>checkpoints, resumes,<br/>records every outcome"]
        save["checks on save<br/>strict schema, every citation"]
        review["review<br/>samples, verdicts, error rates"]
        serve["serve<br/>your web pages and /review"]
        llm["ctx.llm<br/>the one model channel,<br/>cached and logged"]
    end

    intake["Your files<br/>intake/"]:::yours
    workspace[("workspace/<br/>everything core records:<br/>state.db, blobs/, outputs/")]
    recipe["Your recipe<br/>a function and a Pydantic model<br/>per stage, importing only<br/>commissure.api"]:::yours
    model["Model<br/>local by default,<br/>remote only when approved"]

    ingest -- "reads, never modifies" --> intake
    ingest --> parse --> runner
    runner -- "calls each stage" --> recipe
    recipe -- "returns a typed result" --> save
    save --> review
    save --> serve
    recipe -- "asks through" --> llm --> model
    core --> workspace

    classDef yours stroke-width:3px
```

The read-only commands (`probe`, `inspect`, `search`, `recon`) are left out: they only look. The same path as commands, and what each one stores:

```text
intake/<batch>/            your files, never modified
     │  commissure run --step ingest
     ▼
blobs/ + item versions     exact bytes by SHA-256; a changed file becomes a new version
     │  commissure run --step parse
     ▼
extracted text             per page, readability-checked, full-text indexed; optional local OCR
     │  commissure run --step <stage>         ← your recipe starts here
     ▼
outcomes + records         valid, warning, quarantined, or skipped; schema- and citation-checked
     │
     ├──▶ outputs/              files your stages write (HTML, CSV, XLSX, DOCX)
     ├──▶ commissure serve      your web pages and /review
     └──▶ commissure review     samples, verdicts, error rates
```

The workspace holds three things:

- **`state.db`:** one SQLite file with item versions, extracted text and its search index, runs, results, citations, the model call ledger and cache, and verdicts.
- **`blobs/`:** every ingested file's exact bytes, stored by hash.
- **`outputs/`:** deliverables, one folder per stage and run.

Everything except verdicts can be rebuilt from `intake/` and the recipe, though model answers may differ without the cache. Verdicts are human input, so back up the workspace instead of planning to rebuild it.

**The stack:** Python 3.12+, Pydantic v2, and SQLite from the standard library (WAL mode, FTS5). pdfplumber and pypdfium2 read PDFs, python-docx and openpyxl read Office files, Tesseract does local OCR, pydantic-ai makes model calls, Typer and Rich run the CLI, and Jinja2 renders HTML.

A complete stage, in code: the README's [How It Works](../README.md#how-it-works). Writing and running a solution: the [Solution Guide](../commissure/kit/docs/guide.md).

## Recommended Deployment

Commissure doesn't deploy anything. These are the practices it's designed around:

- **Deploy from the repository.** A solution's repository at a tag is its release. The host installs from that tag with `uv sync`, and `uv.lock` pins the exact `commissure` version.
- **Change by pull request only.** Every change to `recipe/` is reviewed before it reaches the host, with `uv run pytest` in CI. Agents don't push; people merge.
- **Isolate the host.** Give it no outbound network access, or routes only to approved model endpoints, and point `base_url` at those.
- **Snapshot the workspace.** Verdicts live only in the workspace's `state.db`, so back it up like any system of record.
- **Schedule and serve with the OS.** Use `cron` or `systemd` for runs, and a reverse proxy in front of `commissure serve` for access and TLS, one origin per solution.

## For Public-Sector and Regulated Teams

Commissure doesn't certify anything. It gives an assessor or oversight body things to inspect:

- **Provenance:** for any finding, the exact file, page, and passage it came from, and the stage code that produced it.
- **Measured accuracy:** error rates with sample sizes and intervals, from append-only human verdicts.
- **Model use:** a ledger of every call by model, and the contract line that approved any remote use.
- **History:** every input version, run, and verdict, kept in one file per workspace, which becomes a self-contained archive when the work ends.
- **A small surface:** a short dependency list with a license report, no outbound calls by default, and security from controls the organization already operates and audits.

It's a Python package, not a hosted service, so it runs inside an environment you already control and adds no vendor that sees your documents. Each solution is its own repository, so one office's work never ships inside another's.
