import io
import json
import os

import pytest

from conftest import paper
from lrai import (CancelledError, FileRunStore, ProgressEvent, RunContext, ValidationError, ops)
from lrai.config import render_template
from lrai.http import HttpError


def make_store(tmp_path, extra="", ctx=None):
    (tmp_path / "config.yaml").write_text(render_template("citation graph forecasting", "2026-01-01") + "\n" + extra,
                                          encoding="utf-8")
    return FileRunStore(str(tmp_path), use_cache=False, context=ctx or RunContext())


def rec(i, title):
    return paper(title, doi=f"10.1/{i}", year=2020, citation_count=i)


def fake_search(q, limit=20, year_min=None, year_max=None, context=None):
    return [rec(1, "Alpha citation graph forecasting"), rec(2, "Beta forecasting of networks")], 2


@pytest.fixture
def fakes(monkeypatch):
    monkeypatch.setattr(ops, "SEED_SOURCES", (("fake", fake_search),))
    monkeypatch.setattr(ops, "SEARCHERS", {"fake": fake_search})
    monkeypatch.setattr(ops._complete, "complete_metadata", lambda papers, force=False, context=None: 0)


def collect():
    events = []
    return events, events.append


def test_seed_search(tmp_path, fakes):
    ctx = RunContext()
    store = make_store(tmp_path, 'seed:\n  queries: ["graph one"]\n', ctx)
    events, cb = collect()
    res = ops.seed_search(ctx, store, progress=cb)
    assert (res.found, res.added, res.total) == (2, 2, 2)
    assert res.totals == {"q1:fake": 2} and res.raw_refs == (str(tmp_path / "raw" / "seed-01.jsonl"),)
    assert events and isinstance(events[0], ProgressEvent) and events[0].stage == "seed" and events[0].total == 1
    assert len(store.load_papers()) == 2
    again = ops.seed_search(ctx, store, ["adhoc"])
    assert again.adhoc and again.added == 0 and again.raw_refs[0].endswith("seed-02.jsonl")


def test_seed_search_needs_queries(tmp_path, fakes):
    ctx = RunContext()
    store = make_store(tmp_path, "seed:\n  queries: []\n  papers: []\n", ctx)
    with pytest.raises(ValidationError):
        ops.seed_search(ctx, store)


def test_seed_search_falls_back_on_http_error(tmp_path, monkeypatch):
    def broken(*a, **k):
        raise HttpError(500, "boom")
    monkeypatch.setattr(ops, "SEED_SOURCES", (("bad", broken), ("fake", fake_search)))
    monkeypatch.setattr(ops._complete, "complete_metadata", lambda papers, force=False, context=None: 0)
    ctx = RunContext()
    store = make_store(tmp_path, "", ctx)
    events, cb = collect()
    res = ops.seed_search(ctx, store, ["q"], progress=cb)
    assert res.found == 2 and not res.errors
    assert any("bad failed" in e.message for e in events)


def test_database_search(tmp_path, fakes):
    ctx = RunContext()
    store = make_store(tmp_path, 'search:\n  queries: ["a AND b"]\n  sources: [fake]\n', ctx)
    events, cb = collect()
    res = ops.database_search(ctx, store, progress=cb)
    assert (res.found, res.added, res.total) == (2, 2, 2) and res.sources == ("fake",)
    assert res.raw_refs == (str(tmp_path / "raw" / "search-01-fake.jsonl"),) and events
    with pytest.raises(ValidationError):
        ops.database_search(ctx, store, sources=["nope"])


def test_snowball_round(tmp_path, monkeypatch):
    ctx = RunContext()
    store = make_store(tmp_path, "", ctx)
    store.save_papers([rec(1, "Seed paper about citation graphs")])
    stats = {"references": 1, "citations": 0, "backend": {}, "unresolved": [], "failed": [], "errors": []}
    child = rec(5, "Reference paper of the seed")
    child.round = 1
    monkeypatch.setattr(ops._snowball, "snowball_round", lambda *a, **k: ([child], stats))
    monkeypatch.setattr(ops._complete, "complete_metadata", lambda papers, force=False, context=None: 0)
    events, cb = collect()
    res = ops.snowball_round(ctx, store, progress=cb)
    assert (res.round_no, res.frontier, res.found, res.added, res.total) == (1, 1, 1, 1, 2)
    assert res.raw_ref.endswith("snowball-r1-01.jsonl") and events
    with pytest.raises(ValidationError):
        ops.snowball_round(ctx, store, round_no=5)  # empty frontier


def test_complete_and_filter(tmp_path, monkeypatch):
    ctx = RunContext()
    store = make_store(tmp_path, "", ctx)
    store.save_papers([rec(1, "Alpha citation graph forecasting"), rec(2, "Beta forecasting of networks")])
    monkeypatch.setattr(ops._complete, "complete_metadata", lambda papers, force=False, context=None: 2)
    assert ops.complete_metadata(ctx, store).filled == 2
    res = ops.dedup_and_filter(ctx, store)
    assert (res.kept, res.total, res.merged_duplicates, res.awaiting_screening) == (2, 2, 0, 2)
    assert [e["stage"] for e in store.runlog()] == ["complete", "filter"]


def test_add_papers(tmp_path, monkeypatch):
    ctx = RunContext()
    store = make_store(tmp_path, "", ctx)
    monkeypatch.setattr(ops, "resolve", lambda items, kind, c: ([rec(9, "Manual added paper")], ["unresolved x"]))
    res = ops.add_papers(ctx, store, ["10.1/9", "x"])
    assert (res.found, res.added, res.total, res.errors) == (1, 1, 1, ("unresolved x",))
    assert res.raw_ref.endswith("manual-01.jsonl")


def test_merge_results_and_set_manual(tmp_path):
    ctx = RunContext()
    store = make_store(tmp_path, "", ctx)
    a, b = rec(1, "Alpha citation graph forecasting"), rec(2, "Beta forecasting of networks")
    store.save_papers([a, b])
    res = ops.merge_screen_results(ctx, store, {"batch_001.jsonl": [{"id": a.id, "status": "core", "reason": "fits"},
                                                              {"id": "nope"}, {"id": b.id, "status": "bogus"}]},
                                   {"batch_001.jsonl": [a.id, b.id]})
    assert res.applied == 1 and res.unknown_ids == ("nope",) and len(res.problems) == 1
    assert res.missing == {"batch_001.jsonl": [b.id]} and "1 core" in res.summary
    papers = {p.id: p for p in store.load_papers()}
    assert papers[a.id].status == "core"
    ops.set_manual(ctx, store, a.id, ["status=skim"])
    enr = ops.merge_enrich_results(ctx, store, {"b.jsonl": [{"id": a.id, "summary": "s", "short_summary": "ss"}]})
    assert enr.applied == 1 and enr.summary.startswith("enrichment applied")
    assert {p.id: p for p in store.load_papers()}[a.id].status == "skim"
    sres = ops.set_manual(ctx, store, a.id, ["priority=HIGH"])
    assert sres.fields == ("priority",)
    with pytest.raises(ValidationError):
        ops.set_manual(ctx, store, a.id, ["bogus=1"])
    with pytest.raises(ValidationError):
        ops.set_manual(ctx, store, "missing", ["status=core"])


def test_merge_missing_is_judged_per_batch(tmp_path):
    # Like the CLI before E2.5-2: batch A expects X but only batch B returns it, so A is still reported.
    ctx = RunContext()
    store = make_store(tmp_path, "", ctx)
    x = rec(1, "Alpha citation graph forecasting")
    store.save_papers([x])
    res = ops.merge_screen_results(ctx, store, {"a.jsonl": [], "b.jsonl": [{"id": x.id, "status": "core"}]},
                                   {"a.jsonl": [x.id], "b.jsonl": []})
    assert res.applied == 1 and res.missing == {"a.jsonl": [x.id]}


def test_build_workbook(tmp_path):
    ctx = RunContext()
    store = make_store(tmp_path, "", ctx)
    out = io.BytesIO()
    with pytest.raises(ValidationError):
        ops.build_workbook(ctx, store, out)
    assert out.getvalue() == b""
    p = rec(1, "Alpha citation graph forecasting")
    p.status, p.first_level = "core", "Graphs"
    store.save_papers([p])
    events, cb = collect()
    res = ops.build_workbook(ctx, store, out, cb, "out.xlsx")
    assert out.getvalue()[:2] == b"PK" and res.included == 1
    assert store.runlog()[-1]["summary"] == "1 papers → out.xlsx"


def test_cancelled(tmp_path, fakes):
    cancelled = RunContext(cancel_check=lambda: True)
    store = make_store(tmp_path, 'seed:\n  queries: ["q"]\nsearch:\n  queries: ["q"]\n  sources: [fake]\n')
    store.save_papers([rec(1, "Alpha citation graph forecasting")])
    calls = [
        lambda: ops.seed_search(cancelled, store),
        lambda: ops.database_search(cancelled, store),
        lambda: ops.snowball_round(cancelled, store),
        lambda: ops.complete_metadata(cancelled, store),
        lambda: ops.dedup_and_filter(cancelled, store),
        lambda: ops.add_papers(cancelled, store, ["x"]),
        lambda: ops.merge_screen_results(cancelled, store, {}),
        lambda: ops.merge_enrich_results(cancelled, store, {}),
        lambda: ops.set_manual(cancelled, store, "x", ["status=core"]),
        lambda: ops.build_workbook(cancelled, store, io.BytesIO()),
    ]
    for call in calls:
        with pytest.raises(CancelledError):
            call()
    assert store.runlog() == [] and len(store.load_papers()) == 1
