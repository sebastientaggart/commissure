# Contributing to Commissure

Core changes happen in `commissure/` and `tests/`. [`AGENTS.md`](../AGENTS.md) holds the rules for core work, and [`commissure/kit/AGENTS.md`](../commissure/kit/AGENTS.md) the vocabulary and invariants core shares with every recipe.

## Setup

```sh
git clone https://github.com/sebastientaggart/commissure && cd commissure
uv sync --all-extras
uv run pytest
brew install tesseract && brew pin tesseract   # optional: needed for tests/test_ocr.py
```

- **Try a core change against a solution** without touching its lock, from the solution's folder: `uv run --with-editable ../commissure pytest` (or `... commissure run ...`). The next plain `uv run` is back on the locked version.
- **Change the templates or the kit** (`commissure/scaffold/`, `commissure/kit/`): `COMMISSURE_SCAFFOLD_INTEGRATION=1 uv run pytest tests/test_scaffold.py` builds the wheel, scaffolds both templates from it, and runs their `uv sync`, tests, and ruff. The example's corpus is generated: `uv run python tests/fixtures/make_example_corpus.py`.

## Work with your agent like this

1. **Point the agent at the right rules first:**
   - **Core substrate (`commissure/`):** [`AGENTS.md`](../AGENTS.md), [`commissure/kit/AGENTS.md`](../commissure/kit/AGENTS.md), and [`architecture.md`](../commissure/kit/docs/architecture.md).
   - **Dependencies or vendored browser assets:** [`AGENTS.md` Section 2](../AGENTS.md) and [`commissure/tools/licenses.toml`](../commissure/tools/licenses.toml).
   - **Core bug uncovered during solution work:** Stop the solution task ([`build-recipe-stage` Boundaries](../commissure/kit/skills/build-recipe-stage/SKILL.md)) and handle the core fix here, with a synthetic test.
2. **Follow this order on every change:**
   1. **Plan:** Agree on the minimal change in `commissure/` (and [`commissure/api.py`](../commissure/api.py) if recipes need it). Stop if it conflicts with [`AGENTS.md`](../AGENTS.md).
   2. **Proven-to-fail test:** Write a synthetic test in `tests/` ([`AGENTS.md` Section 3](../AGENTS.md)), run `uv run pytest <test>` before editing `commissure/`, and confirm it fails for the expected reason ([`commissure/kit/AGENTS.md` Section 4](../commissure/kit/AGENTS.md)).
   3. **Change:** Implement the fix and leave a short comment at any non-obvious threshold, lock, or refusal guarded by the test.
   4. **Equivalence check:** Before replacing an existing parser, query, or code path, prove matching or intentionally improved outputs on fixtures and parse goldens ([`commissure/kit/AGENTS.md` Section 4](../commissure/kit/AGENTS.md) and [`AGENTS.md` Section 3](../AGENTS.md)).
   5. **Verify:** Run the suite and report commands and results verbatim:
      ```sh
      uv run pytest
      uv run ruff check .
      uv run ruff format --check .
      uv run commissure licenses
      ```

## Boundaries

- **Core vs. solution boundary:** `commissure/` and `tests/` never contain a client, office, solution name, corpus name, or machine path ([`AGENTS.md` Section 1](../AGENTS.md); `tests/test_repository.py` checks paths and credentials).
- **Rule of Two:** Keep new helpers inside a solution's `recipe/` on first use and graduate them to `commissure/patterns/` only when a second recipe needs them ([`commissure/kit/AGENTS.md` Section 3](../commissure/kit/AGENTS.md)).
- **Recipe surface:** a new name in `commissure.api` or `commissure.testing` meets the bar in "Recipe surface" below: an independent second consumer, internals otherwise, or already on the surface.
- **One solution per process:** `commissure serve` mounts one recipe `INTERFACE` and `/review/*` for one workspace. Multi-solution serving, path-prefix mounts, reverse proxies, authentication, and multi-tenant review are non-goals; clients configure shared hosting themselves ([`commissure/kit/AGENTS.md` Section 3](../commissure/kit/AGENTS.md)).

## Recipe surface

`commissure.api` (what recipes import) and `commissure.testing` (what solution tests import) are the public surface. Everything on them is something every solution may come to depend on, so it grows only on evidence. A new public name meets one of these, and the request or pull request says which:

1. **Independent second consumer:** a second solution needs it, from a different engagement than the first. Two recipes of one engagement count as one consumer: they share an author, a domain, and a way of reading their corpus, so their agreement is not a second need.
2. **Internals otherwise:** without it, a recipe or solution test has to import a core internal (any `commissure.*` module other than `api`, `patterns`, and `testing`; `commissure.workspace.open_workspace` and `commissure.recipes.load_recipe` are allowed in tests). Name the import it replaces.
3. **Already on the surface:** a type an existing export returns, accepts, or raises, or a constant it takes. It comes with that export and needs no case of its own.

Before any of these, prefer, in order:

- **Keep it in the recipe.** A helper starts in `recipe/` and stays there while one solution uses it.
- **Graduate it to `commissure/patterns/`** under the Rule of Two ([`commissure/kit/AGENTS.md` Section 3](../commissure/kit/AGENTS.md)): a second recipe needs it, or the operator asks. Patterns are opt-in helpers over the surface, not part of it, so the bar for them stays "a second recipe".
- **Use what the surface already has.** A judgment a reviewer samples is a payload field with `Evidence` under a `Check`; it does not need a new export. For example, which action decides an authority's status is a field on the graph stage, with its deciding quote as `Evidence`: `patterns.currency` already owns the rule, and one engagement's two recipes are not a second consumer (#15, #17).

A name on the surface stays for the whole minor version. Removing or renaming one is a minor release with an **Upgrading** entry; adding one is an **Added** entry. `tests/test_api_surface.py` pins both surfaces, so a new name fails until the pin, this bar, and the changelog agree.

## How a change reaches `dev`

Day-to-day work lands on `dev`; `main` receives only release pull requests from `dev` ([`AGENTS.md` Section 2](../AGENTS.md)). Commits must be signed. Confirm the verification commands above exit `0`, then commit and open a PR to `dev` (the operator runs `git` commands unless explicitly delegated). A change a solution must act on adds an **Upgrading** entry to `CHANGELOG.md`, and a change to the recipe API or a shared rule updates `commissure/kit/` in the same commit.
