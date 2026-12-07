# Commissure Documentation

[`AGENTS.md`](../AGENTS.md) holds the rules for working on core. What every solution follows ships inside the package, in [`commissure/kit/`](../commissure/kit/), and `commissure new` copies it into each solution's `.agents/commissure/`:

- [`commissure/kit/AGENTS.md`](../commissure/kit/AGENTS.md): **Rules for Recipe Authors:** vocabulary, evidence and verdicts, boundaries and upstream requests, verification, data sovereignty, the lifecycle and skills, and tests.
- [`commissure/kit/docs/guide.md`](../commissure/kit/docs/guide.md): **Solution Guide:** the lifecycle, layout and workspace, getting documents in (fetchers, curation, roles, sources, parsing), writing stages (subjects, outcomes, evidence, model calls, deliverables, the graph), running and inspecting, reviewing, keeping verdicts, testing, upgrading, releasing, and optional tools.

In this folder:

- [`why-commissure.md`](why-commissure.md): **Why Commissure:** the case for it, for evaluators and leadership: each guarantee, how to see it, its limits, recommended deployment, and what's under the hood.
- [`contributing.md`](contributing.md): **Contributing to Core:** setup, working with coding agents on `commissure/`, the verification order, the recipe surface, and how changes reach `dev`.
- [`logo/README.md`](logo/README.md): **Brand & Badge Assets:** SVG marks, wordmarks, and badges with dark-mode support, plus `build_logo.py`.
