"""`lr.py` commands. Progress goes to stderr; stdout carries a short summary meant to be read by Claude or a human."""
from __future__ import annotations

import argparse
import glob
import io
import os
import sys

from . import __version__, ops, report, screening
from .context import RunContext
from .errors import LraiError, ValidationError
from .config import render_template, taxonomy_names
from .models import Paper
from .store import FileRunStore
from .sources import arxiv, openalex
from .sources import semantic_scholar as s2
from .util import info, shorten, slugify, today

GOOGLE_ACCOUNT_VAR = "LR_AI_GOOGLE_ACCOUNT"


# ---------------------------------------------------------------- helpers

def google_account(explicit: str | None = None) -> str | None:
    """Composio Google account for the sheet: --account, else $LR_AI_GOOGLE_ACCOUNT, else None (the only one)."""
    return (explicit or os.environ.get(GOOGLE_ACCOUNT_VAR) or "").strip() or None

def _latest_run(root: str = "lr-runs") -> str | None:
    runs = [d for d in glob.glob(os.path.join(glob.escape(root), "*")) if os.path.isfile(os.path.join(d, "config.yaml"))]
    return max(runs, key=os.path.getmtime) if runs else None


def _run(args) -> FileRunStore:
    path = args.run or _latest_run()
    if not path:
        raise ValidationError("No run found. Create one with: lr.py init \"<topic>\" (or pass --run DIR)")
    run = FileRunStore(path, use_cache=not getattr(args, "no_cache", False))
    args.run_context = run.context
    return run


def _field(p: Paper, name: str):
    """Paper attribute by name, plus a few display aliases (citations, found, reason)."""
    if name == "citations":
        return p.citation_count
    if name == "found":
        return ",".join(p.found_kinds)
    if name == "reason":
        return p.excluded_reason or p.status_reason
    return getattr(p, name, None)


def _table(papers: list[Paper], fields: list[str], limit: int) -> str:
    lines = []
    for p in papers[:limit]:
        row = []
        for f in fields:
            v = _field(p, f)
            if isinstance(v, list):
                v = ", ".join(map(str, v[:3])) + ("…" if len(v) > 3 else "")
            row.append(shorten("" if v is None else str(v), 110 if f in ("title", "short_summary") else 300))
        lines.append("\t".join(row))
    if len(papers) > limit:
        lines.append(f"… {len(papers) - limit} more")
    return "\n".join(lines)


# ---------------------------------------------------------------- commands

def cmd_init(args) -> None:
    root = os.path.abspath(args.root)
    base = os.path.join(root, f"{slugify(args.name or args.topic)}-{today()}")
    path, k = base, 2
    while os.path.exists(path):
        path, k = f"{base}-{k}", k + 1
    os.makedirs(path)
    with open(os.path.join(path, "config.yaml"), "w", encoding="utf-8", newline="\n") as f:
        f.write(render_template(args.topic, today()))
    with open(os.path.join(path, "log.md"), "w", encoding="utf-8") as f:
        f.write(f"# Review log: {args.topic}\n\n")
    print(f"Created run: {path}\nNext: fill in config.yaml (research questions, criteria, seed queries), then run `seed`.")


def cmd_doctor(args) -> None:
    ok = True
    print(f"LR-AI {__version__} · Python {sys.version.split()[0]}")
    if sys.version_info < (3, 9):
        print("  ✗ Python 3.9+ required")
        ok = False
    for mod in ("yaml", "openpyxl"):
        try:
            __import__(mod)
            print(f"  ✓ {mod}")
        except ImportError:
            print(f"  ✗ {mod} missing — pip install -r requirements.txt")
            ok = False
    context = args.run_context = RunContext()  # one context: shared throttling, one rate-limit notice
    checks = {
        "Semantic Scholar": lambda: s2.search("literature review automation", limit=1, context=context),
        "OpenAlex (lookup)": lambda: openalex.get_work("W2741809807", select="id", context=context),
        "OpenAlex (search)": lambda: openalex.search("systematic review", limit=1, context=context),
        "arXiv": lambda: arxiv.search("systematic review", limit=1, context=context),
    }
    degraded = False
    for name, fn in checks.items():
        try:
            fn()
            print(f"  ✓ {name} reachable")
        except LraiError:
            raise  # cancellation and deadlines must reach the caller
        except Exception as e:  # noqa: BLE001 - diagnostics only
            print(f"  ⚠ {name}: {shorten(str(e), 160)}")
            degraded = True  # not fatal: every step falls back to another source
    for var, why in (("S2_API_KEY", "higher Semantic Scholar rate limit"),
                     ("OPENALEX_API_KEY", "your own OpenAlex key; otherwise LR-AI's shared key is used"),
                     ("OPENALEX_EMAIL", "OpenAlex polite pool")):
        print(f"  {'✓' if os.environ.get(var) else '·'} {var} {'set' if os.environ.get(var) else 'not set'} ({why})")
    account = google_account()
    print(f"  {'✓' if account else '·'} {GOOGLE_ACCOUNT_VAR} {'= ' + account if account else 'not set'} "
          "(Google account for the sheet when several are connected in Composio)")
    if not ok:
        print("Not ready: install the missing Python packages.")
    elif degraded:
        print("Ready. Some services are unavailable or rate-limited right now; LR-AI will fall back to the others "
              "(API keys above make this rarer).")
    else:
        print("Ready.")


def _progress(event: ops.ProgressEvent) -> None:
    info(event.message)


def _print_errors(errors) -> None:
    for e in errors:
        print(f"  error: {e}")


def cmd_seed(args) -> None:
    run = _run(args)
    res = ops.seed_search(run.context, run, args.query, args.limit, _progress)
    print(f"Seed search: {res.found} records, {res.added} new, {res.total} unique papers in the run.")
    _print_errors(res.errors)
    seeds = [p for p in run.load_papers() if any(v.startswith("seed:") for v in p.found_via)]
    print(_table(seeds, ["year", "citations", "title"], args.show))


def cmd_search(args) -> None:
    run = _run(args)
    sources = args.sources.split(",") if args.sources else None
    res = ops.database_search(run.context, run, args.query, sources, args.limit, _progress)
    print(f"Database search: {res.found} records, {res.added} new, {res.total} unique papers in the run.")
    for k, v in res.totals.items():
        print(f"  {k}: {v if v is not None else '?'} matches in the database")
    _print_errors(res.errors)


def cmd_snowball(args) -> None:
    run = _run(args)
    res = ops.snowball_round(run.context, run, args.round, args.source, args.direction, args.backend,
                             args.max_references, args.max_citations, args.max_frontier, args.force, _progress)
    stats = res.stats
    print(f"Snowball round {res.round_no}: {stats['references']} references + {stats['citations']} citing papers "
          f"→ {res.added} new unique papers (run total {res.total}).")
    print(f"  backends: {stats['backend']}; not in any database: {len(stats['unresolved'])}")
    if stats["failed"]:
        print(f"  {len(stats['failed'])} papers hit API errors and may be incomplete. Re-run "
              f"`snowball --round {res.round_no}` later to retry them (completed calls are cached, so it is cheap).")
    for e in stats["errors"][:3]:
        print(f"  error: {shorten(e, 200)}")


def cmd_complete(args) -> None:
    run = _run(args)
    res = ops.complete_metadata(run.context, run, args.all, _progress)
    print(f"Filled missing metadata for {res.filled} papers.")


def cmd_filter(args) -> None:
    run = _run(args)
    res = ops.dedup_and_filter(run.context, run, _progress)
    if res.merged_duplicates:
        print(f"Merged {res.merged_duplicates} duplicate records.")
    print(f"Filters: {res.kept} of {res.total} papers pass.")
    for reason, n in sorted(res.excluded.items(), key=lambda kv: -kv[1]):
        print(f"  excluded {n}: {reason}")
    print(f"{res.awaiting_screening} papers await screening.")


def cmd_batches(args) -> None:
    run = _run(args)
    papers = run.load()
    todo = screening.pending(papers, args.stage, args.force)
    if args.stage == "enrich" and not taxonomy_names(run.config)[0]:
        print("Warning: config.yaml has no taxonomy; categories will be free-form.")
    if not todo:
        print(f"Nothing to {args.stage}.")
        return
    size = args.size or int(run.config["screening"].get("batch_size") or 25)
    paths = screening.write_batches(run, args.stage, todo, size)
    run.log("batches", f"{len(todo)} papers → {len(paths)} {args.stage} batches")
    print(f"{len(todo)} papers → {len(paths)} {args.stage} batch files (each names its result file in _meta.output):")
    for p in paths:
        print("  " + p)


def cmd_apply(args) -> None:
    run = _run(args)
    read = screening.read_results(run, args.stage, replay_all=args.all)
    wanted = {name: b["wanted"] for name, b in read["batches"].items()}
    by_batch = {name: b["records"] for name, b in read["batches"].items()}
    merge = ops.merge_screen_results if args.stage == "screen" else ops.merge_enrich_results
    res = merge(run.context, run, by_batch, wanted, _progress)
    screening.save_state(run, args.stage, read["state"])
    print(res.summary + f" ({res.applied} new results from {read['files']} new or changed result files).")
    if res.missing:
        print("Batches with missing results (re-run these):")
        for batch, ids in res.missing.items():
            print(f"  {batch}: {len(ids)} papers")
    for label, items in (("unknown_ids", res.unknown_ids), ("problems", res.problems),
                         ("bad_lines", read["bad_lines"])):
        if items:
            print(f"{label}: " + "; ".join(map(str, items[:10])) + (" …" if len(items) > 10 else ""))


def cmd_show(args) -> None:
    run = _run(args)
    papers = run.load()
    for cond in args.where or []:
        key, _, val = cond.partition("=")
        papers = [p for p in papers if _matches(p, key.strip(), val.strip())]
    if args.sort:
        def sort_key(p: Paper):
            v = _field(p, args.sort)
            return (v is None, -v if isinstance(v, (int, float)) else 0)
        papers.sort(key=sort_key)  # descending, unknown values last
    fields = args.fields.split(",") if args.fields else ["id", "year", "citations", "title"]
    print(f"{len(papers)} papers\n" + "\t".join(fields))
    print(_table(papers, fields, args.limit))


def _matches(p: Paper, key: str, val: str) -> bool:
    if key == "included":
        return p.included == (val.lower() in ("1", "true", "yes"))
    if key == "excluded":
        return bool(p.excluded_reason) == (val.lower() in ("1", "true", "yes"))
    if key == "found":
        return val in p.found_kinds
    if key == "round":
        return str(p.round) == val
    v = getattr(p, key, None)
    if val.lower() in ("none", "null", ""):
        return v in (None, "")
    return str(v).lower() == val.lower()


def cmd_add(args) -> None:
    run = _run(args)
    res = ops.add_papers(run.context, run, args.items, _progress)
    print(f"Added {res.found} papers ({res.added} new).")
    for e in res.errors:
        print(f"  {e}")


def cmd_set(args) -> None:
    run = _run(args)
    res = ops.set_manual(run.context, run, args.id, args.assignments, _progress)
    print(f"Updated {res.paper_id}.")


def cmd_status(args) -> None:
    run = _run(args)
    papers = run.load()
    s = report.stats(run, papers)
    print(f"Run: {run.path}\nTopic: {run.config.get('topic')}")
    for label, n in report.flow_rows(s):
        print(f"  {label}: {n}")
    print(f"  Summarized (enriched): {s['enriched']}")
    print("Next: " + report.next_step(s, run.config))


def _tabs(run: FileRunStore):
    from . import layout
    papers = run.load()
    return papers, layout.build(papers, run.config, report.stats(run, papers))


def sheet_title(run: FileRunStore) -> str:
    return (run.config.get("export") or {}).get("title") or f"LR — {run.config.get('topic') or 'review'}"


def cmd_export(args) -> None:
    run = _run(args)
    path = args.out or run.file("papers.xlsx")
    buf = io.BytesIO()  # the file is only written once the workbook is complete
    res = ops.build_workbook(run.context, run, buf, _progress, os.path.basename(path))
    with open(path, "wb") as f:
        f.write(buf.getvalue())
    print(f"Wrote {path} ({res.included} papers, {res.rows} rows incl. category rows).")
    for kind, label in res.outline:
        print(("  " if kind == "group" else "      ") + label)
    print(f"Google Sheet title: {sheet_title(run)}")
    account = google_account()
    if account:
        print(f"Google account: {account} (from {GOOGLE_ACCOUNT_VAR})")
    print("Next for Google Sheets: create the spreadsheet, then run sheet-plan --spreadsheet-id <ID>.")


def cmd_sheet_plan(args) -> None:
    from .export_gsheets import build_plan, write_plan
    run = _run(args)
    _, tabs = _tabs(run)
    account = google_account(args.account)
    files = build_plan(tabs, args.spreadsheet_id, args.sheet_id, account)
    paths = write_plan(files, run.file("export", "gsheets"))
    url = f"https://docs.google.com/spreadsheets/d/{args.spreadsheet_id}/edit"
    with open(run.file("sheet_url.txt"), "w", encoding="utf-8") as f:
        f.write(url + "\n")
    run.log("sheet-plan", f"{sum(len(t) for _, _, t in files)} Composio calls in {len(paths)} files for {url}")
    print(f"Google Sheets plan: {len(paths)} files; execute them in order, one COMPOSIO_MULTI_EXECUTE_TOOL call each:")
    for path, (_, desc, tools) in zip(paths, files):
        print(f"  {path}  ({len(tools)} calls) — {desc}")
    if account:
        print(f"Google account: {account}")
    print(f"Sheet URL: {url}")


# ---------------------------------------------------------------- parser

def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="lr.py", description="LR-AI: automated literature review pipeline.")
    ap.add_argument("--version", action="version", version=f"LR-AI {__version__}")
    sub = ap.add_subparsers(dest="command", required=True)

    def cmd(name: str, fn, help_text: str, run: bool = True) -> argparse.ArgumentParser:
        p = sub.add_parser(name, help=help_text, description=help_text)
        if run:
            p.add_argument("--run", help="run directory (default: most recent under ./lr-runs)")
            p.add_argument("--no-cache", action="store_true", help="ignore cached API responses")
        p.set_defaults(func=fn)
        return p

    p = cmd("init", cmd_init, "Create a run folder with a config.yaml template.", run=False)
    p.add_argument("topic")
    p.add_argument("--root", default="lr-runs")
    p.add_argument("--name", help="short name for the folder (default: from topic)")

    cmd("doctor", cmd_doctor, "Check dependencies, API reachability and API keys.", run=False)

    p = cmd("seed", cmd_seed, "Step 1: seed queries (Semantic Scholar, falling back to OpenAlex / arXiv) + known papers (seed.papers).")
    p.add_argument("--query", action="append", help="run this query instead of seed.queries (repeatable; ad hoc)")
    p.add_argument("--limit", type=int, help="papers per query (default: seed.per_query)")
    p.add_argument("--show", type=int, default=30, help="how many seed papers to list")

    p = cmd("search", cmd_search, "Step 2: boolean keyword search in databases (search.queries).")
    p.add_argument("--query", action="append", help="run this boolean query instead of search.queries (repeatable)")
    p.add_argument("--sources", help="comma-separated: openalex,semantic_scholar,arxiv")
    p.add_argument("--limit", type=int, help="papers per query per source (default: search.per_query)")

    p = cmd("snowball", cmd_snowball, "Step 3: one round of backward/forward snowballing.")
    p.add_argument("--round", type=int, help="round number (default: next round)")
    p.add_argument("--from", dest="source", choices=["all", "included"], help="default: snowball.from")
    p.add_argument("--direction", choices=["backward", "forward", "both"])
    p.add_argument("--backend", choices=["auto", "openalex", "semantic_scholar"])
    p.add_argument("--max-references", type=int)
    p.add_argument("--max-citations", type=int)
    p.add_argument("--max-frontier", type=int, default=300)
    p.add_argument("--force", action="store_true", help="allow a frontier larger than --max-frontier")

    p = cmd("complete", cmd_complete, "Fill missing abstracts/citation counts (Semantic Scholar, then OpenAlex).")
    p.add_argument("--all", action="store_true", help="also retry sources that already answered for a paper")

    cmd("filter", cmd_filter, "Step 4a: apply the deterministic filters from config.yaml.")

    p = cmd("batches", cmd_batches, "Write batch files for screening/enrichment subagents.")
    p.add_argument("--stage", choices=screening.STAGES, required=True)
    p.add_argument("--size", type=int, help="papers per batch (default: screening.batch_size)")
    p.add_argument("--force", action="store_true", help="include papers that already have results")

    p = cmd("apply", cmd_apply, "Merge new subagent result files into papers.jsonl (manual `set` edits win).")
    p.add_argument("--stage", choices=screening.STAGES, required=True)
    p.add_argument("--all", action="store_true", help="re-apply result files that were already applied")

    p = cmd("show", cmd_show, "List papers (filter with --where key=value).")
    p.add_argument("--where", action="append", help="e.g. status=core, included=true, found=forward, round=1")
    p.add_argument("--fields", help="comma-separated, e.g. id,year,citations,title,short_summary,reason")
    p.add_argument("--sort", help="citations | year | relevance | hits")
    p.add_argument("--limit", type=int, default=50)

    p = cmd("add", cmd_add, "Add papers by DOI, arXiv id or exact title (never filtered out).")
    p.add_argument("items", nargs="+")

    p = cmd("set", cmd_set, "Manually set fields on one paper, e.g. status=exclude status_reason='off topic'.")
    p.add_argument("id")
    p.add_argument("assignments", nargs="+", metavar="key=value")

    cmd("status", cmd_status, "Show counts per stage and the suggested next step.")

    p = cmd("export", cmd_export, "Step 6a: write the styled .xlsx (Papers, Overview, Method).")
    p.add_argument("--out", help="output path (default: <run>/papers.xlsx)")

    p = cmd("sheet-plan", cmd_sheet_plan, "Step 6b: write Composio calls that build the Google Sheet.")
    p.add_argument("--spreadsheet-id", required=True)
    p.add_argument("--sheet-id", type=int, default=0, help="sheetId of the new spreadsheet's first tab")
    p.add_argument("--account", help="Composio account alias or id, if several Google accounts are connected "
                                     f"(default: ${GOOGLE_ACCOUNT_VAR})")
    return ap


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    args = build_parser().parse_args(argv)
    try:
        args.func(args)
    except KeyboardInterrupt:
        info("Interrupted. Completed API calls are cached; re-run the command to resume.")
        return 130
    except LraiError as exc:
        print(str(exc), file=sys.stderr)
        return 1  # same exit code as the former SystemExit(message)
    finally:
        context = getattr(args, "run_context", None)
        if context and context.openalex_rate_limited:
            print("\n" + openalex.rate_limit_notice())
    return 0


if __name__ == "__main__":
    sys.exit(main())
