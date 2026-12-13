"""Storage contract for a review run, and the directory-backed implementation."""
from __future__ import annotations

import glob
import os
from typing import TYPE_CHECKING, Any, Dict, List, Mapping, Protocol, Sequence, Set

from .models import read_jsonl
from .run import Run

if TYPE_CHECKING:  # a structural implementation needs no concrete classes at runtime
    from .models import Paper


class RunStore(Protocol):
    """The minimal operations the domain operations (`lrai.ops`) need from a run's storage.

    A store serialises the writes of one run (one worker per run holds a lease), so these methods need no
    cross-run locking. Writing screening/enrichment batch files and reading their results is the
    FileRunStore/CLI adapter's job (`lrai.screening`), not part of this protocol.
    """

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

    def append_raw(self, prefix: str, parts: Mapping[str, Sequence[Paper]]) -> List[str]:
        """Keep exactly what a search returned, as one new numbered save under `prefix` (e.g. "seed-").

        The sequence number (1 + the saves already made under `prefix`) is allocated by the store, once per
        call; each key of `parts` is a name suffix ("" or e.g. "-openalex") and gets its own opaque
        reference, returned in the order of `parts`.
        """
        ...

    def raw_provenance(self) -> Dict[str, Set[str]]:
        """Paper ids returned so far per provenance kind (seed, openalex, backward, ...; "manual" when a
        record has none), over every raw save and before cross-source de-duplication."""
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

    def append_raw(self, prefix: str, parts: Mapping[str, Sequence[Paper]]) -> List[str]:
        raw = self.file("raw")
        seq = len(glob.glob(os.path.join(glob.escape(raw), glob.escape(prefix) + "*.jsonl"))) + 1
        refs = []
        for suffix, papers in parts.items():
            refs.append(self.save_raw(f"{prefix}{seq:02d}{suffix}", papers))
        return refs

    def raw_provenance(self) -> Dict[str, Set[str]]:
        seen: Dict[str, Set[str]] = {}
        for path in sorted(glob.glob(os.path.join(glob.escape(self.file("raw")), "*.jsonl"))):
            for p in read_jsonl(path):
                kinds = p.found_kinds
                seen.setdefault(kinds[0] if kinds else "manual", set()).add(p.id)
        return seen
