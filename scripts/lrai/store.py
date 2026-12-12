"""Storage contract for a review run, and the directory-backed implementation."""
from __future__ import annotations

import glob
import os
from typing import Any, Dict, List, Protocol, Sequence

from .models import Paper
from .run import Run


class RunStore(Protocol):
    """The minimal operations the domain operations (`lrai.ops`) need from a run's storage."""

    @property
    def config(self) -> Dict[str, Any]:
        """The run's configuration (what config.yaml holds)."""
        ...

    def load_papers(self) -> List[Paper]:
        """Every unique paper in the run (empty before the first search)."""
        ...

    def save_papers(self, papers: Sequence[Paper]) -> None:
        """Replace the run's master paper list."""
        ...

    def save_raw(self, name: str, papers: Sequence[Paper]) -> str:
        """Keep exactly what a search returned; `name` is e.g. "search-01-openalex". Returns an opaque reference."""
        ...

    def next_raw_seq(self, prefix: str) -> int:
        """1 + the number of raw saves whose name starts with `prefix` (e.g. "seed-")."""
        ...

    def log(self, stage: str, summary: str, **data: Any) -> None:
        """Append one step to the run log."""
        ...

    def runlog(self) -> List[Dict[str, Any]]:
        """The run log entries in the order they were written."""
        ...


class FileRunStore(Run):
    """A run directory (config.yaml, papers.jsonl, raw/, runlog.jsonl, log.md, cache/) as a RunStore.

    Cache setup (`use_cache`) stays here, not in the protocol.
    """

    def load_papers(self) -> List[Paper]:
        return self.load()

    def save_papers(self, papers: Sequence[Paper]) -> None:
        self.save(list(papers))

    def next_raw_seq(self, prefix: str) -> int:
        return len(glob.glob(os.path.join(glob.escape(self.file("raw")), prefix + "*.jsonl"))) + 1
