"""LR-AI: automated literature reviews (seed search, database search, snowballing, filtering, export)."""

__version__ = "0.2.8"
__url__ = "https://github.com/YAZANGTHB/lr-ai"

from .context import RunContext
from .errors import (
    CancelledError,
    ConfigurationError,
    DeadlineExceededError,
    LraiError,
    RunNotFoundError,
    ValidationError,
)
from .store import FileRunStore, RunStore  # noqa: E402  (after RunContext: run.py imports it from here)
from .ops import (  # noqa: E402
    AddResult,
    CompleteResult,
    FilterResult,
    MergeResult,
    ProgressEvent,
    SearchResult,
    SetResult,
    SnowballResult,
    WorkbookResult,
    add_papers,
    build_workbook,
    complete_metadata,
    database_search,
    dedup_and_filter,
    merge_enrich_results,
    merge_screen_results,
    seed_search,
    set_manual,
    snowball_round,
)

__all__ = ["RunContext", "LraiError", "ConfigurationError", "RunNotFoundError",
           "ValidationError", "CancelledError", "DeadlineExceededError", "__version__",
           "RunStore", "FileRunStore", "ProgressEvent", "SearchResult", "SnowballResult", "CompleteResult",
           "FilterResult", "AddResult", "MergeResult", "SetResult", "WorkbookResult",
           "seed_search", "database_search", "snowball_round", "complete_metadata", "dedup_and_filter",
           "add_papers", "merge_screen_results", "merge_enrich_results", "set_manual", "build_workbook"]
