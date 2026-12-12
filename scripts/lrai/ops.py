"""Domain operations of a review run, independent of argparse, printing and storage.

Each operation takes a RunContext (cancellation, deadline, HTTP state) and a RunStore, raises LraiError
subclasses on bad input, and returns a frozen result. `progress` receives ProgressEvent values.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from . import complete as _complete
from . import filters, layout, report, screening
from . import snowball as _snowball
from .config import taxonomy_names
from .context import RunContext
from .dedup import dedup, merge_into
from .errors import ValidationError
from .http import HttpError
from .models import PRIORITIES, STATUSES, Paper
from .query import keywords
from .resolve import resolve
from .sources import arxiv, openalex
from .sources import semantic_scholar as s2
from .store import RunStore
from .util import shorten


@dataclass(frozen=True)
class ProgressEvent:
    stage: str
    message: str
    done: Optional[int] = None
    total: Optional[int] = None


Progress = Optional[Callable[[ProgressEvent], None]]


def _emit(progress: Progress, stage: str, message: str, done: Optional[int] = None,
          total: Optional[int] = None) -> None:
    if progress is not None:
        progress(ProgressEvent(stage, message, done, total))


SEARCHERS: Dict[str, Callable[..., Any]] = {
    "openalex": openalex.search, "semantic_scholar": s2.search, "arxiv": arxiv.search}


def _arxiv_keywords(query: str, **kw: Any) -> Any:
    return arxiv.search(keywords(query), **kw)


# Seed search: relevance-ranked engines, first one that answers wins.
SEED_SOURCES: Tuple[Tuple[str, Callable[..., Any]], ...] = (
    ("semantic_scholar", s2.search), ("openalex", openalex.search_relevance), ("arxiv", _arxiv_keywords))

EDITABLE = ("status", "status_reason", "priority", "first_level", "second_level", "summary", "short_summary",
            "rq_relation", "code")
CHOICES = {"status": STATUSES, "priority": PRIORITIES}


# ---------------------------------------------------------------- results

@dataclass(frozen=True)
class SearchResult:
    """Outcome of seed_search / database_search."""
    found: int
    added: int
    total: int
    raw_refs: Tuple[str, ...]
    totals: Dict[str, Optional[int]]
    errors: Tuple[str, ...]
    queries: Tuple[str, ...]
    sources: Tuple[str, ...] = ()
    adhoc: bool = False
    metadata_completed: int = 0


@dataclass(frozen=True)
class SnowballResult:
    round_no: int
    frontier: int
    found: int
    added: int
    total: int
    raw_ref: str
    stats: Dict[str, Any]


@dataclass(frozen=True)
class CompleteResult:
    filled: int


@dataclass(frozen=True)
class FilterResult:
    kept: int
    total: int
    merged_duplicates: int
    excluded: Dict[str, int]
    awaiting_screening: int


@dataclass(frozen=True)
class AddResult:
    found: int
    added: int
    total: int
    raw_ref: str
    errors: Tuple[str, ...]


@dataclass(frozen=True)
class MergeResult:
    stage: str
    applied: int
    summary: str
    unknown_ids: Tuple[Any, ...] = ()
    problems: Tuple[str, ...] = ()
    missing: Dict[str, List[str]] = field(default_factory=dict)


@dataclass(frozen=True)
class SetResult:
    paper_id: str
    fields: Tuple[str, ...]


@dataclass(frozen=True)
class WorkbookResult:
    path: str
    included: int
    rows: int
    outline: Tuple[Tuple[str, str], ...]  # (kind, label) of the category rows, kind "group" or "subgroup"


# ---------------------------------------------------------------- helpers

def _year_bounds(store: RunStore) -> Tuple[Optional[int], Optional[int]]:
    f = store.config["filters"]
    return f.get("year_min"), f.get("year_max")


def _finish(ctx: RunContext, store: RunStore, papers: List[Paper], new: Sequence[Paper], stage: str,
            summary: str, **data: Any) -> int:
    completed = 0
    if new:
        completed = data["metadata_completed"] = _complete.complete_metadata(papers, context=ctx)
    store.save_papers(papers)
    store.log(stage, summary, **data)
    return completed


# ---------------------------------------------------------------- operations

def seed_search(ctx: RunContext, store: RunStore, queries: Optional[Sequence[str]] = None,
                limit: Optional[int] = None, progress: Progress = None) -> SearchResult:
    """Seed queries (first source that answers wins) plus the known papers in seed.papers.
    `queries` given = ad hoc: only those queries run, and seed.papers is ignored."""
    cfg = store.config["seed"]
    adhoc = bool(queries)
    qs: List[str] = list(queries or []) if adhoc else list(cfg.get("queries") or [])
    known = [] if adhoc else cfg.get("papers") or []
    tag = "x" if adhoc else "q"
    if not qs and not known:
        raise ValidationError("config.yaml has no seed.queries or seed.papers (or pass --query).")
    y0, y1 = _year_bounds(store)
    per_query = limit or int(cfg.get("per_query") or 20)
    found: List[Paper] = []
    totals: Dict[str, Optional[int]] = {}
    errors: List[str] = []
    for i, q in enumerate(qs, 1):
        ctx.check()
        res: List[Paper] = []
        failures: List[str] = []
        for name, search in SEED_SOURCES:
            ctx.check()
            try:
                res, total = search(q, limit=per_query, year_min=y0, year_max=y1, context=ctx)
            except HttpError as e:
                failures.append(f"{name}: {shorten(str(e), 150)}")
                _emit(progress, "seed", f"  {tag}{i}: {name} failed, trying the next source", i - 1, len(qs))
                continue
            if res:
                totals[f"{tag}{i}:{name}"] = total
                _emit(progress, "seed", f"  {tag}{i}: {len(res)} papers from {name} (of {total} matches) — {q}",
                      i, len(qs))
                break
        if not res:
            errors.append(f"{tag}{i} returned nothing" + (" (" + "; ".join(failures) + ")" if failures else ""))
        for p in res:
            p.found_via = [f"seed:{tag}{i}"]
        found.extend(res)
    if known:
        ctx.check()
        resolved, errs = resolve(known, "seed:known", ctx)
        found.extend(resolved)
        errors.extend(errs)
    ctx.check()
    raw_ref = store.save_raw(f"seed-{store.next_raw_seq('seed-'):02d}", found)
    papers, added = merge_into(store.load_papers(), found)
    completed = _finish(ctx, store, papers, found, "seed", f"{len(qs)} queries + {len(known)} known papers → "
                        f"{len(found)} records, {added} new (total {len(papers)})", records=len(found),
                        added=added, totals=totals, errors=errors, queries=qs, adhoc=adhoc)
    return SearchResult(len(found), added, len(papers), (raw_ref,), totals, tuple(errors), tuple(qs),
                        adhoc=adhoc, metadata_completed=completed)


def database_search(ctx: RunContext, store: RunStore, queries: Optional[Sequence[str]] = None,
                    sources: Optional[Sequence[str]] = None, limit: Optional[int] = None,
                    progress: Progress = None) -> SearchResult:
    """Boolean keyword search in each source (search.sources unless `sources` is given)."""
    cfg = store.config["search"]
    adhoc = bool(queries)
    qs: List[str] = list(queries or []) if adhoc else list(cfg.get("queries") or [])
    tag = "x" if adhoc else "q"
    if not qs:
        raise ValidationError("config.yaml has no search.queries (or pass --query).")
    srcs: List[str] = list(sources) if sources else list(cfg.get("sources") or [])
    unknown = [s for s in srcs if s not in SEARCHERS]
    if unknown:
        raise ValidationError(f"Unknown source(s): {', '.join(unknown)}. Choose from: {', '.join(SEARCHERS)}")
    y0, y1 = _year_bounds(store)
    per_query = limit or int(cfg.get("per_query") or 100)
    by_source: Dict[str, List[Paper]] = {s: [] for s in srcs}
    totals: Dict[str, Optional[int]] = {}
    errors: List[str] = []
    for qi, q in enumerate(qs, 1):
        for src in srcs:
            ctx.check()
            try:
                res, total = SEARCHERS[src](q, limit=per_query, year_min=y0, year_max=y1, context=ctx)
            except HttpError as e:
                msg = str(e)
                errors.append(f"{src} {tag}{qi}: {msg}")
                _emit(progress, "search", f"  {src} {tag}{qi} failed: {shorten(msg, 200)}", qi - 1, len(qs))
                continue
            for p in res:
                p.found_via = [f"search:{src}:{tag}{qi}"]
            by_source[src].extend(res)
            totals[f"{src}:{tag}{qi}"] = total
            _emit(progress, "search", f"  {src} {tag}{qi}: kept {len(res)} of "
                  f"{total if total is not None else '?'} matches", qi, len(qs))
    seq = store.next_raw_seq("search-")
    found: List[Paper] = []
    refs: List[str] = []
    for src, res in by_source.items():
        if res:
            refs.append(store.save_raw(f"search-{seq:02d}-{src}", res))
            found.extend(res)
    papers, added = merge_into(store.load_papers(), found)
    completed = _finish(ctx, store, papers, found, "search", f"{len(qs)} queries × {len(srcs)} sources → "
                        f"{len(found)} records, {added} new (total {len(papers)})", records=len(found),
                        added=added, totals=totals, errors=errors, queries=qs, sources=srcs, adhoc=adhoc)
    return SearchResult(len(found), added, len(papers), tuple(refs), totals, tuple(errors), tuple(qs),
                        tuple(srcs), adhoc, completed)


def snowball_round(ctx: RunContext, store: RunStore, round_no: Optional[int] = None,
                   source: Optional[str] = None, direction: Optional[str] = None, backend: Optional[str] = None,
                   max_references: Optional[int] = None, max_citations: Optional[int] = None,
                   max_frontier: int = 300, force: bool = False, progress: Progress = None) -> SnowballResult:
    """One round of backward/forward snowballing from the previous round's papers."""
    cfg = store.config["snowball"]
    papers = store.load_papers()
    if not papers:
        raise ValidationError("No papers yet. Run seed/search first.")
    rounds_done = max((p.round for p in papers), default=0)
    rnd = round_no or rounds_done + 1
    src = source or cfg.get("from") or "all"

    def eligible(p: Paper) -> bool:
        if p.round != rnd - 1 or p.excluded_reason:
            return False
        return p.included if src == "included" else p.status != "exclude"

    frontier = [p for p in papers if eligible(p)]
    if not frontier:
        raise ValidationError(f"No papers to snowball from for round {rnd} (from: {src}).")
    if len(frontier) > max_frontier and not force:
        raise ValidationError(f"{len(frontier)} papers in the frontier (> {max_frontier}). Screen first "
                              f"(snowball.from: included), tighten filters, or re-run with --force.")
    direction = direction or cfg.get("direction") or "both"
    backend = backend or cfg.get("backend") or "auto"
    max_refs = cfg.get("max_references") if max_references is None else max_references
    max_cites = cfg.get("max_citations") if max_citations is None else max_citations
    _emit(progress, "snowball", f"Snowballing round {rnd}: {len(frontier)} papers, {direction}, backend {backend}",
          0, len(frontier))
    ctx.check()
    found, stats = _snowball.snowball_round(frontier, rnd, direction, backend, max_refs, max_cites, context=ctx)
    ctx.check()
    raw_ref = store.save_raw(f"snowball-r{rnd}-{store.next_raw_seq(f'snowball-r{rnd}-'):02d}", found)
    papers, added = merge_into(papers, found)
    _finish(ctx, store, papers, found, "snowball", f"round {rnd} from {len(frontier)} papers → {len(found)} "
            f"records ({stats['references']} refs, {stats['citations']} citing), {added} new "
            f"(total {len(papers)})", records=len(found), added=added, round=rnd, stats=stats)
    return SnowballResult(rnd, len(frontier), len(found), added, len(papers), raw_ref, stats)


def complete_metadata(ctx: RunContext, store: RunStore, force: bool = False,
                      progress: Progress = None) -> CompleteResult:
    """Fill missing abstracts and citation counts; `force` retries sources that already answered."""
    ctx.check()
    papers = store.load_papers()
    filled = _complete.complete_metadata(papers, force=force, context=ctx)
    store.save_papers(papers)
    store.log("complete", f"metadata completed for {filled} papers")
    return CompleteResult(filled)


def dedup_and_filter(ctx: RunContext, store: RunStore, progress: Progress = None) -> FilterResult:
    """Merge duplicate records, then apply the deterministic filters from the config."""
    ctx.check()
    before = store.load_papers()
    papers = dedup(before)  # cheap and idempotent; catches duplicates left by older runs
    counts = filters.apply(papers, store.config["filters"])
    kept = sum(1 for p in papers if not p.excluded_reason)
    store.save_papers(papers)
    merged = len(before) - len(papers)
    store.log("filter", f"{kept} of {len(papers)} papers pass the filters", excluded=counts,
              merged_duplicates=merged)
    return FilterResult(kept, len(papers), merged, dict(counts), len(screening.pending(papers, "screen")))


def add_papers(ctx: RunContext, store: RunStore, items: Sequence[str], progress: Progress = None) -> AddResult:
    """Add papers by DOI, arXiv id or exact title; they are never filtered out."""
    ctx.check()
    found, errors = resolve(list(items), "manual", ctx)
    raw_ref = store.save_raw(f"manual-{store.next_raw_seq('manual-'):02d}", found)
    papers, added = merge_into(store.load_papers(), found)
    store.save_papers(papers)
    store.log("add", f"{len(found)} papers added manually ({added} new)", errors=errors)
    return AddResult(len(found), added, len(papers), raw_ref, tuple(errors))


def _merge_results(stage: str, ctx: RunContext, store: RunStore, results: Sequence[Mapping[str, Any]],
                   wanted: Optional[Mapping[str, Sequence[str]]],
                   batch_results: Optional[Mapping[str, Sequence[Mapping[str, Any]]]] = None) -> MergeResult:
    ctx.check()
    papers = store.load_papers()
    by_id = screening.index_papers(papers)
    firsts, _ = taxonomy_names(store.config)
    rep: Dict[str, Any] = {"applied": 0, "unknown_ids": [], "problems": []}
    missing: Dict[str, List[str]] = {}

    def _note_missing(batch: str, got: Any) -> None:
        ids = (wanted or {}).get(batch, ())
        gone = [i for i in ids if i in by_id and by_id[i].id not in got and screening._still_pending(by_id[i], stage)]
        if gone:
            missing[batch] = gone

    got = screening.apply_records(papers, stage, list(results), firsts, rep, by_id)
    if batch_results is None:
        for batch in (wanted or {}):
            _note_missing(batch, got)
    else:
        # Batch by batch, as the CLI always did: a batch's missing papers are judged right after that batch.
        for batch in dict.fromkeys([*(wanted or {}), *batch_results]):
            ctx.check()
            _note_missing(batch, screening.apply_records(papers, stage, list(batch_results.get(batch, ())),
                                                         firsts, rep, by_id))
    store.save_papers(papers)
    live = [p for p in papers if not p.excluded_reason]
    if stage == "screen":
        counts = {s: sum(1 for p in live if p.status == s) for s in ("core", "skim", "exclude")}
        summary = f"screening applied: {counts['core']} core, {counts['skim']} skim, {counts['exclude']} excluded"
    else:
        done = sum(1 for p in live if p.included and p.summary)
        summary = f"enrichment applied: {done} of {sum(1 for p in live if p.included)} included papers summarized"
    store.log(f"apply {stage}", summary, applied=rep["applied"], missing=missing, problems=rep["problems"][:50])
    return MergeResult(stage, rep["applied"], summary, tuple(rep["unknown_ids"]), tuple(rep["problems"]), missing)


def merge_screen_results(ctx: RunContext, store: RunStore, results: Sequence[Mapping[str, Any]],
                         wanted: Optional[Mapping[str, Sequence[str]]] = None,
                         progress: Progress = None,
                         batch_results: Optional[Mapping[str, Sequence[Mapping[str, Any]]]] = None) -> MergeResult:
    """Merge parsed screening result rows ({"id", "status", ...}); manual edits win. `wanted` maps a batch
    name to the paper ids it expects, to report which are still missing."""
    return _merge_results("screen", ctx, store, results, wanted, batch_results)


def merge_enrich_results(ctx: RunContext, store: RunStore, results: Sequence[Mapping[str, Any]],
                         wanted: Optional[Mapping[str, Sequence[str]]] = None,
                         progress: Progress = None,
                         batch_results: Optional[Mapping[str, Sequence[Mapping[str, Any]]]] = None) -> MergeResult:
    """Merge parsed enrichment result rows ({"id", "summary", ...}); manual edits win."""
    return _merge_results("enrich", ctx, store, results, wanted, batch_results)


def set_manual(ctx: RunContext, store: RunStore, paper_id: str, assignments: Sequence[str],
               progress: Progress = None) -> SetResult:
    """Manual edits win: fields set here are recorded in extra["manual"] and never overwritten by results."""
    ctx.check()
    papers = store.load_papers()
    p = {q.id: q for q in papers}.get(paper_id)
    if p is None:
        raise ValidationError(f"No paper with id {paper_id} (see `show`).")
    manual = set(p.extra.get("manual") or [])
    keys: List[str] = []
    for assignment in assignments:
        key, _, val = assignment.partition("=")
        if key not in EDITABLE:
            raise ValidationError(f"Cannot set {key!r}. Editable: {', '.join(EDITABLE)}")
        value = None if val.lower() in ("", "none", "null") else val
        if value is not None and key in CHOICES:
            value = value.lower()
            if value not in CHOICES[key]:
                raise ValidationError(f"{key} must be one of: {', '.join(CHOICES[key])}")
        setattr(p, key, value)
        keys.append(key)
    if "status" in keys and "status_reason" not in keys:
        p.status_reason = "set manually"
    p.extra["manual"] = sorted(manual | set(keys))
    store.save_papers(papers)
    store.log("set", f"{paper_id}: {', '.join(assignments)}")
    return SetResult(paper_id, tuple(keys))


def build_workbook(ctx: RunContext, store: RunStore, out_path: str, progress: Progress = None) -> WorkbookResult:
    """Write the styled .xlsx (Papers, Overview, Method, phase tabs) to `out_path`."""
    from .export_xlsx import write_xlsx
    ctx.check()
    papers = store.load_papers()
    stats = report.stats(store, papers)
    tabs = layout.build(papers, store.config, stats)
    included = [p for p in papers if p.included]
    if not included:
        raise ValidationError("No included papers yet (screen first).")
    write_xlsx(tabs + layout.phase_tabs(papers, store.config, report.stats(store, papers)), out_path)
    store.log("export", f"{len(included)} papers → {os.path.basename(out_path)}")
    outline = tuple((kind, str(row[0])) for row, kind in zip(tabs[0].rows, tabs[0].kinds)
                    if kind in ("group", "subgroup"))
    return WorkbookResult(out_path, len(included), len(tabs[0].rows) - 1, outline)
