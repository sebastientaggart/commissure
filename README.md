<p align="center">
  <img src="https://raw.githubusercontent.com/sebastientaggart/commissure/main/docs/logo/logo-stacked.svg" alt="Commissure" width="280">
</p>

<p align="center">
  <a href="https://github.com/sebastientaggart/commissure/blob/main/pyproject.toml"><img src="https://raw.githubusercontent.com/sebastientaggart/commissure/main/docs/logo/badge-python.svg" alt="python: 3.12+"></a>
  <a href="https://github.com/sebastientaggart/commissure/blob/main/commissure/kit/docs/guide.md"><img src="https://raw.githubusercontent.com/sebastientaggart/commissure/main/docs/logo/badge-pydantic.svg" alt="pydantic: v2"></a>
  <a href="https://github.com/sebastientaggart/commissure/blob/main/commissure/kit/docs/guide.md"><img src="https://raw.githubusercontent.com/sebastientaggart/commissure/main/docs/logo/badge-storage.svg" alt="storage: SQLite"></a>
  <a href="https://github.com/sebastientaggart/commissure/blob/main/pyproject.toml"><img src="https://raw.githubusercontent.com/sebastientaggart/commissure/main/docs/logo/badge-uv.svg" alt="uv: managed"></a>
  <a href="https://github.com/sebastientaggart/commissure/blob/main/LICENSE"><img src="https://raw.githubusercontent.com/sebastientaggart/commissure/main/docs/logo/badge-license.svg" alt="license: MIT"></a>
</p>

**Document pipelines with receipts.**

If you can do it to one document, you can run it across ten thousand. Every finding cites its page and passage, and a graded sample tells you how often it's wrong.

*Which contracts conflict with the new policy? Which complaints mention staffing, and is that rising?* A coding agent can write a script to chase questions like these in an afternoon. Unless you know every failure mode to ask for, that script will be quietly wrong.

**Commissure** is an open-source Python framework and CLI. Your coding agent writes multi-step Python over PDFs, Word files, spreadsheets, and structured data, using local OCR, search, regex, and rules, and an LLM where a step needs judgment. Commissure runs each step, checks every citation before saving it, and delivers a summary, dashboard, or report with its error rate.

## What a Result Looks Like

From the example solution, which reads 23 fictional public comments offline, without an LLM:

```text
c21.pdf        position: support    "I support"   page 2
c21.pdf        topic: sundays       "Sunday"      page 2
c21.pdf        topic: staffing      "staff"       page 1
c23-scan.pdf   set aside: no readable text, so no result (local OCR or a person next)
```

Each quote was matched against the extracted text, character for character, before it was stored. A mismatch fails the run, so a bad quote surfaces as a bug instead of being saved. In `/review`, a reviewer sees the passage highlighted beside the original and answers the stage's question ("Does this passage state the recorded position?") for a seeded random sample. The graded sample gives an error rate a deliverable can publish with its findings, such as `3 wrong of 150 (2.0%, 95% CI 0.7% to 5.7%)`.

<p align="center">
  <img src="https://raw.githubusercontent.com/sebastientaggart/commissure/main/docs/review-page.png" alt="The review page: the question 'Does this passage state the recorded position?', the stored evidence for c21.pdf page 2, the passage with 'I support' highlighted in context, page 2 of the original PDF beside it, and Correct, Wrong, and Unclear answers." width="860">
</p>

## Agent-Built From Scratch vs. Built on Commissure

| Agent-built from scratch | Built on Commissure |
| --- | --- |
| Brittle one-off scripts, or everything pushed through an LLM prompt | Resumable multi-step Python: local OCR, full-text search, regex, and rules, with an LLM where needed |
| Quotes whatever the script or model returned | Every quote is checked against the page text before it's saved; a mismatch fails the run |
| Skips scanned pages silently | Unreadable pages are set aside with a reason, for local OCR or a person |
| "Looks right" | A seeded random sample, graded beside the originals, gives an error rate with its 95% interval |
| Rerun overwrites yesterday | Every input version, run, and verdict is kept; `inspect` explains what changed and what to re-check |
| Silent external API calls and untracked spend | One logged, cached model channel (`ctx.llm`); remote endpoints blocked unless explicitly approved |
| Every project invents a new layout to audit | A small, documented core and the same rules, contract, and layout in every solution |

Core's rules and workflow skills ship inside every solution, for any coding agent that reads `AGENTS.md` and skills, including Claude Code, Codex, and Cursor. The agent profiles the documents and writes a contract you approve, builds one stage at a time with tests it has shown can fail, and stops where a person should decide. More: [Why Commissure](https://github.com/sebastientaggart/commissure/blob/main/docs/why-commissure.md).

## How It Works

```text
intake/        your files, never modified
→ ingest       exact bytes by hash; a changed file becomes a new version
→ parse        PDF pages checked for readability; searchable; optional local OCR
→ your stages  the part you write: a Python function and a Pydantic model each
→ records      schema and citations checked before each result is saved
→ outputs      files, web pages, and /review, where a person grades a sample
```

| You write, in Python | Commissure does |
| --- | --- |
| A Pydantic model per stage (`extra="forbid"`) | Rejects any result with unknown or missing fields |
| A function per stage, over one document, a group, or the whole run | Runs, checkpoints to SQLite, and resumes after an interruption, recording every outcome: `valid`, `warning`, `quarantined`, or `skipped` |
| `Evidence.span(item, start, end, kind=...)` beside each value | Checks the span against the text character for character, and resolves the page and OCR origin |
| `Check(field, question)` for what a reviewer should grade | Draws seeded random samples, serves `/review` beside the originals, keeps an append-only verdict log, and computes error rates |
| `ctx.llm.extract(...)` where a step needs judgment | Caches responses by content, logs every call, retries transient errors, and blocks remote endpoints unless `allow_remote=True` |

A complete stage:

```python
class Award(BaseModel):
    model_config = ConfigDict(extra="forbid")
    total: str
    evidence: Evidence  # where it came from; core checks the span and resolves the page

TOTAL = re.compile(r"Total award: \$[\d,]+")

def extract(ctx: RunContext, item: Item) -> Award | RecordEnvelope[Award]:
    m = TOTAL.search(item.text or "")
    if not m:
        return RecordEnvelope.quarantined(
            "no_total", Diagnostic(code="no_total", message="No award total line.")
        )
    return Award(
        total=m.group(0).split("$")[1],
        evidence=Evidence.span(item, m.start(), m.end(), kind="total_line"),
    )

STAGES = [
    Stage("extract", extract, schema=Award, text="default",
          checks=(Check("/evidence", "Does this line state the award total?"),)),
]
```

Where a step needs judgment, the stage calls `ctx.llm.extract` instead of a regex, and the same span check, checkpoints, and review apply.

What's fixed, and what's yours to choose:

- **Always on:** exact-byte storage with every version kept, a readability check on every PDF page, strict schemas, every citation checked before it's saved, an outcome recorded for every item (including the ones set aside), and an append-only verdict log.
- **Use what you want:** local OCR (Tesseract), model calls, full-text search, entity and edge tables for graphs, a local web interface with the review page, offline HTML reports, and Word templates.
- **Add what you need:** your stages, any Python library the job needs, fetchers that fill `intake/`, and your own deliverables (HTML, CSV, XLSX, DOCX).

Everything lives in one workspace folder: a SQLite file, the original files by hash, and the outputs. When the work ends, that folder is a self-contained archive. The details: [Under the Hood](https://github.com/sebastientaggart/commissure/blob/main/docs/why-commissure.md#under-the-hood).

## Getting Started

Requires [`uv`](https://docs.astral.sh/uv/) (`brew install uv`, or `curl -LsSf https://astral.sh/uv/install.sh | sh`). Prefer to see one working first? [Try the example](#try-the-example).

Make a folder for your project, then from inside it:

```sh
uvx commissure new . && git init && uv sync
```

`git init` keeps a local history, so your agent's changes can be undone; it needs no account. Put documents in `intake/<batch>/`, describe the job in `docs/notes.md`, and open your coding agent in the folder. Core's rules and workflow skills are already there, so your agent profiles your files, drafts a contract for your approval, and builds tested stages one at a time. The lifecycle, step by step: the [Solution Guide](https://github.com/sebastientaggart/commissure/blob/main/commissure/kit/docs/guide.md#1-the-lifecycle).

## Try the Example

A working solution over 23 fictional public comments, with no LLM: positions and topics, each pointing at the words it rests on, a scan set aside, and a review page. About two minutes:

```sh
uvx commissure new demo --example && cd demo && uv sync
uv run commissure run --step ingest --source intake/comments --role comment
uv run commissure run --step parse
uv run commissure run --step extract
uv run commissure run --step tally
uv run commissure serve      # open the results, and /review to grade a random sample
```

Run `uv run commissure inspect --only-errors` to see what was set aside and why, or `uv run commissure search "Sunday"` to search the full text.

## Small on Purpose

One machine, one SQLite file, and security from controls you already operate. The operating system schedules runs, your network decides which models are reachable, a reverse proxy handles login and TLS, and pull requests and CI handle deployment. That leaves less code to audit, and Commissure adds no vendor that sees your documents: a remote model is refused unless you approve it. Your coding agent does read them while it builds, so choose it as you would any other tool that handles them. So it isn't:

- **Hosted SaaS:** It runs on the machine you install it on; unattended runs use the OS scheduler.
- **A multi-user server:** `commissure serve` is one solution for one person on their own machine, with no login. Sharing it across people or solutions is your own infrastructure's job.
- **Unsupervised decision AI:** It produces cited evidence for people to judge, never decisions on its own.
- **No-code:** Building a solution takes someone who knows the work, directing a coding agent. Running one doesn't.
- **Chat over documents or bulk form extraction:** Other tools do those well. Commissure is for findings someone will have to defend.
- **For a handful of documents:** If a person can check every result by hand, a script is enough. Commissure pays off when they can't, whether that's thousands of files or one document too large to read closely.

---

## Documentation & License

- **[Why Commissure](https://github.com/sebastientaggart/commissure/blob/main/docs/why-commissure.md):** The case for it: what each guarantee means, how to see it, its limits, recommended deployment, and what's under the hood.
- **[Solution Guide](https://github.com/sebastientaggart/commissure/blob/main/commissure/kit/docs/guide.md):** The lifecycle from the example to a release, getting documents in, writing stages, running and inspecting, reviewing, keeping verdicts, testing, upgrading, and optional tools.
- **[Rules for Recipe Authors](https://github.com/sebastientaggart/commissure/blob/main/commissure/kit/AGENTS.md):** Vocabulary and the invariants every recipe follows.
- **[Contributing to Core](https://github.com/sebastientaggart/commissure/blob/main/docs/contributing.md):** Setup, working with coding agents on `commissure/`, verification order, and how changes reach `dev`.

Licensed under the [MIT License](https://github.com/sebastientaggart/commissure/blob/main/LICENSE).
