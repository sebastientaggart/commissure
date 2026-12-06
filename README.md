<p align="center">
  <img src="docs/logo/logo-stacked.svg" alt="Commissure" width="280">
</p>

<p align="center">
  <a href="pyproject.toml"><img src="docs/logo/badge-python.svg" alt="python: 3.12+"></a>
  <a href="commissure/kit/docs/architecture.md"><img src="docs/logo/badge-pydantic.svg" alt="pydantic: v2"></a>
  <a href="commissure/kit/docs/architecture.md"><img src="docs/logo/badge-storage.svg" alt="storage: SQLite"></a>
  <a href="pyproject.toml"><img src="docs/logo/badge-uv.svg" alt="uv: managed"></a>
  <a href="LICENSE"><img src="docs/logo/badge-license.svg" alt="license: MIT"></a>
</p>

**Document AI that shows its work, and its error rate.**

A coding agent can turn a folder of five thousand PDFs into findings in an afternoon. Commissure gives it the guardrails that make those findings defensible. Every result cites the page and passage it rests on, checked before it's saved. A reviewer grades a random sample beside the originals and gets an error rate. Nothing is overwritten. And it stays small on purpose: one machine, one SQLite file, and the scheduling, access, and network controls you already trust.

## What a Result Looks Like

From the example solution, which reads 23 fictional public comments:

```text
c21.pdf        position: support    "I support"   page 2
c21.pdf        topic: sundays       "Sunday"      page 2
c21.pdf        topic: staffing      "staff"       page 1
c23-scan.pdf   set aside: no readable text, so no result (local OCR or a person next)
```

Each quote was matched against the extracted text, character for character, before it was stored; a mismatch fails the run. In `/review`, a reviewer sees the passage highlighted beside the original and answers the stage's question ("Does this passage state the recorded position?") for a seeded random sample. The result is an error rate with its sample size and 95% interval, which a deliverable can publish with its findings.

<p align="center">
  <img src="docs/review-page.png" alt="The review page: the question 'Does this passage state the recorded position?', the stored evidence for c21.pdf page 2, the passage with 'I support' highlighted in context, page 2 of the original PDF beside it, and Correct, Wrong, and Unclear answers." width="860">
</p>

## Agent-Built From Scratch vs. Built on Commissure

| Agent-built from scratch | Built on Commissure |
| --- | --- |
| Quotes whatever the model returned | Every quote is checked against the page text before it's saved; a mismatch fails the run |
| Skips scanned pages silently | Unreadable pages are set aside with a reason, for local OCR or a person |
| "Looks right" | A random sample, graded beside the originals, gives an error rate with its interval |
| Rerun overwrites yesterday | Every input version, run, and verdict is kept; it explains what changed and what to re-check |
| Every design decision is new code to review | A small, documented core and the same rules in every solution; security left to your infrastructure |

The agent follows these practices because the rules and skills ship inside every solution: it measures the documents and writes a contract you approve, builds one stage at a time with tests it has shown can fail, and stops where a person should decide. More: [Why Commissure](docs/why-commissure.md).

## How It Works

```text
intake/ → ingest (exact bytes, versioned) → parse (per page, readability-gated) → your stages → checked records → outputs, /review
```

| You write, in Python | Commissure does |
| --- | --- |
| A Pydantic model per stage | Rejects any result that doesn't fit it exactly |
| A function per stage, over one document, a group, or the whole run | Runs, checkpoints, and resumes it, and records every outcome: valid, warning, quarantined, or skipped |
| A pointer to the passage each value came from | Checks it against the text and adds the page |

No server, no external database: one workspace folder with a SQLite file, the original files by hash, and the outputs. The details: [Under the Hood](docs/why-commissure.md#under-the-hood).

## Getting Started

Requires [`uv`](https://docs.astral.sh/uv/) (`brew install uv`, or `curl -LsSf https://astral.sh/uv/install.sh | sh`). Nothing else: no clone, no model, no service.

**Try the example (5 minutes).** A working solution over 23 fictional public comments: positions and topics, each pointing at the words it rests on, with a scan set aside and a review page.

```sh
uvx commissure new demo --example && cd demo && uv sync
uv run commissure run --step ingest --source intake/comments --role comment
uv run commissure run --step parse
uv run commissure run --step extract
uv run commissure run --step tally
uv run commissure serve      # the results, and /review to grade a random sample
```

**Start your own (5 more minutes).**

```sh
uvx commissure new my-solution && cd my-solution && git init && uv sync
```

Put documents in `intake/<batch>/`, describe the job in `docs/notes.md`, and open your coding agent in the folder: `AGENTS.md`, core's rules, and the `investigate-solution` and `build-recipe-stage` skills are already there. The lifecycle, step by step: [`solutions.md`](commissure/kit/docs/solutions.md).

## Small on Purpose

Commissure leaves to existing tools what they already do well: the operating system schedules runs, your network decides which models are reachable, a reverse proxy handles login and TLS, and your repository's pull requests and CI handle deployment. Less code to audit, and security from controls you already operate. So it isn't:

- **Hosted SaaS:** It runs on the machine you install it on; unattended runs use the OS scheduler.
- **A multi-user server:** `commissure serve` is one solution for one person on their own machine, with no login. Sharing it across people or solutions is your own infrastructure's job.
- **Unsupervised decision AI:** It produces cited evidence for people to judge, never decisions on its own.
- **No-code:** Building a solution takes someone who knows the work, directing a coding agent. Running one doesn't.

---

## Documentation & License

- **[Why Commissure](docs/why-commissure.md):** What a solution gives you that a from-scratch pipeline doesn't, how each part works, its limits, recommended deployment, and what's under the hood.
- **[Solution Developer Guide](commissure/kit/docs/solutions.md):** The lifecycle from the example to a release, operator vs. agent responsibilities, `recipe/tools/` fetchers, `intake/` curation, and roles.
- **[Operator & Recipe Reference](commissure/kit/docs/guide.md):** Solution layout, recipe authoring, CLI reference, graph entities/edges, review commands, releasing, and OCR setup.
- **[Architecture & Core Concepts](commissure/kit/docs/architecture.md):** Workspaces, source vs. parser drift, readability gates, stage staleness, `Evidence`, `Review`, and the graph of entities and edges.
- **[Rules for Recipe Authors](commissure/kit/AGENTS.md):** Vocabulary and the invariants every recipe follows.
- **[Contributing to Core](docs/contributing.md):** Setup, working with coding agents on `commissure/`, verification order, and how changes reach `dev`.

Licensed under the [MIT License](LICENSE).
