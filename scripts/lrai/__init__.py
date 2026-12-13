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

__all__ = ["RunContext", "LraiError", "ConfigurationError", "RunNotFoundError",
           "ValidationError", "CancelledError", "DeadlineExceededError", "__version__"]
