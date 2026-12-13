"""Per-run execution state shared by the engine's library clients."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable


@dataclass
class RunContext:
    """Cancellation, deadline, HTTP client, and per-run source state.

    A context belongs to one review. Pass it to source and HTTP operations so concurrent
    reviews do not share rate-limit, cache, or cancellation state.
    """

    cancel_check: Callable[[], bool] = lambda: False
    deadline: float | None = None
    http_client: object | None = None
    openalex_rate_limited: bool = False
    last_call: dict[str, float] = field(default_factory=dict)
    cache_dir: str | None = None

    def __post_init__(self) -> None:
        if self.http_client is None:
            from .http import ContextHttpClient

            self.http_client = ContextHttpClient(self)

    def check(self) -> None:
        from .errors import CancelledError, DeadlineExceededError

        if self.cancel_check():
            raise CancelledError("Run cancelled")
        if self.deadline is not None and time.monotonic() >= self.deadline:
            raise DeadlineExceededError("Run deadline exceeded")
