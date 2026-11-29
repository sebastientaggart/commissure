"""The public surface is pinned: a new name is a decision, never a side effect.

`commissure.api` (recipes) and `commissure.testing` (solution tests) grow only when a name
meets the bar in `docs/contributing.md` ("Recipe surface"): a second solution from a
different engagement needs it, a recipe or test would otherwise import a core internal, or
it is a type an existing export already returns, accepts, or raises. Changing a list below
is that decision: say which bar it meets in the commit, and add a CHANGELOG entry (an
**Added** entry for a new name; an **Upgrading** entry and a minor release for a removal).
"""

import commissure.api as api
import commissure.testing as testing

API = {
    "ActionContext", "ActionError", "BusyStatus", "Check", "Completion", "Diagnostic",
    "EdgeRow", "EdgeSpec", "EntityRow", "EntitySpec", "Evidence", "EvidenceError",
    "Excluded", "Extraction", "ExtractionFailed", "GraphError", "GraphFromWorker", "Group",
    "Hit", "InputTooLarge", "Interface", "InterfaceView", "Item", "LLMConfigError",
    "LLMError", "LLMTransportError", "Limits", "MissingAPIKeyError", "OUTCOMES", "Part",
    "PreparedSource", "RecordEnvelope", "RecordInfo", "RemoteModelRefused", "RunContext",
    "SearchFromWorker", "SearchUsageError", "Source", "SourceInfo", "Stage",
    "StepRunSummary", "StepStatus", "SystematicModelFailure", "TextChunk",
    "UpstreamOutcome", "VerbatimMatch", "chunk_item", "chunk_text",
    "count_external_resource_urls", "estimate_tokens", "find_verbatim_span",
    "pack_batches", "page_external_resource_count", "prepare_source", "reduce_tree",
    "render_page", "renumber_chunks",
}  # fmt: skip
TESTING = {"Cli", "OutcomeRecord", "Pipeline", "RunReport", "commissure_run"}

BAR = (
    "the public surface changed; a new name must meet the bar in docs/contributing.md"
    " ('Recipe surface') and come with a CHANGELOG entry, then update this pin"
)


def _defined(module) -> set[str]:
    """Public names a module defines itself (what an `__all__` would have to list)."""
    return {
        name
        for name, value in vars(module).items()
        if not name.startswith("_") and getattr(value, "__module__", None) == module.__name__
    }


def test_the_recipe_surface_is_pinned():
    assert set(api.__all__) == API, BAR
    assert len(api.__all__) == len(set(api.__all__)), "commissure.api.__all__ repeats a name"
    missing = [name for name in api.__all__ if not hasattr(api, name)]
    assert missing == [], f"commissure.api.__all__ names what it does not export: {missing}"


def test_the_solution_test_surface_is_pinned():
    assert set(testing.__all__) == TESTING, BAR
    # A public class or function defined in commissure.testing but left out of __all__ is
    # still importable, so it is surface by accident: list it (and meet the bar) or
    # make it private.
    assert _defined(testing) <= set(testing.__all__), BAR
