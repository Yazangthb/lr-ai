"""CLI output, files and exit codes recorded from the CLI before the ops refactor (E2.5-2)."""
import hashlib
import json
import re

import pytest

from conftest import paper
from lrai import cli, ops
from lrai.config import render_template


def _rec(i, title):
    return paper(title, doi=f"10.1/{i}", year=2020, citation_count=i)


def _fake_search(q, limit=20, year_min=None, year_max=None, context=None):
    return [_rec(1, "Alpha citation graph forecasting"), _rec(2, "Beta forecasting of networks")], 2


STATUS = ("Run: RUN\nTopic: citation graph forecasting\n  Seed search: 2\n  Added manually: 1\n"
          "  Records identified (total): 3\n  Duplicates removed: 0\n  Unique records: 3\n"
          "  Excluded by automatic filters: 0\n  Screened (title & abstract): 1\n  Excluded at screening: 0\n"
          "  Included: 1\n      core: 1\n      skim: 0\n  Summarized (enriched): 0\nNext: Run: snowball (then filter)\n")
SEEDS = "2020\t1\tAlpha citation graph forecasting\n2020\t2\tBeta forecasting of networks\n"
EXPECTED = [
    (["seed"], 0, "Seed search: 2 records, 2 new, 2 unique papers in the run.\n" + SEEDS,
     "  q1: 2 papers from fake (of 2 matches) — graph one\n"),
    (["seed", "--query", "adhoc q"], 0, "Seed search: 2 records, 0 new, 2 unique papers in the run.\n" + SEEDS,
     "  x1: 2 papers from fake (of 2 matches) — adhoc q\n"),
    (["add", "10.1/zz"], 0, "Added 1 papers (1 new).\n  could not resolve x\n", ""),
    (["filter"], 0, "Filters: 3 of 3 papers pass.\n3 papers await screening.\n", ""),
    (["set", "doi:10.1/1", "status=core", "priority=high"], 0, "Updated doi:10.1/1.\n", ""),
    (["set", "doi:10.1/1", "bogus=1"], 1, "",
     "Cannot set 'bogus'. Editable: status, status_reason, priority, first_level, second_level, "
     "summary, short_summary, rq_relation, code\n"),
    (["status"], 0, STATUS, ""),
]
FILE_MD5 = {"papers.jsonl": "6d0e38f2b26e4fa6845decc2e6981b3d", "raw/seed-01.jsonl": "095ca66f34c303a915e32af1bd69a700",
            "raw/seed-02.jsonl": "a7a73ca1879b544d603de24f32baf1b7", "raw/manual-01.jsonl": "d16deee301e78cb97692319b89dc5349"}
RUNLOG = [
    {"stage": "seed", "summary": "1 queries + 0 known papers → 2 records, 2 new (total 2)", "records": 2, "added": 2,
     "totals": {"q1:fake": 2}, "errors": [], "queries": ["graph one"], "adhoc": False, "metadata_completed": 0},
    {"stage": "seed", "summary": "1 queries + 0 known papers → 2 records, 0 new (total 2)", "records": 2, "added": 0,
     "totals": {"x1:fake": 2}, "errors": [], "queries": ["adhoc q"], "adhoc": True, "metadata_completed": 0},
    {"stage": "add", "summary": "1 papers added manually (1 new)", "errors": ["could not resolve x"]},
    {"stage": "filter", "summary": "3 of 3 papers pass the filters", "excluded": {}, "merged_duplicates": 0},
    {"stage": "set", "summary": "doi:10.1/1: status=core, priority=high"},
]


def test_cli_output_files_and_exit_codes_unchanged(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(ops, "SEED_SOURCES", (("fake", _fake_search),))
    monkeypatch.setattr(ops, "resolve", lambda items, kind, ctx: ([_rec(9, "Manual added paper about graphs")],
                                                                  ["could not resolve x"]))
    monkeypatch.setattr(ops._complete, "complete_metadata", lambda papers, force=False, context=None: 0)
    run = tmp_path / "run"
    run.mkdir()
    (run / "config.yaml").write_text(render_template("citation graph forecasting", "2026-01-01")
                                     + '\nseed:\n  queries: ["graph one"]\n', encoding="utf-8")
    for argv, code, out, err in EXPECTED:
        assert cli.main(argv + ["--run", str(run), "--no-cache"]) == code, argv
        captured = capsys.readouterr()
        assert captured.out.replace(str(run), "RUN") == out, argv
        assert captured.err.replace(str(run), "RUN") == err, argv
    for name, md5 in FILE_MD5.items():
        assert hashlib.md5((run / name).read_bytes()).hexdigest() == md5, name
    entries = [json.loads(line) for line in (run / "runlog.jsonl").read_text(encoding="utf-8").splitlines()]
    for e in entries:
        assert re.match(r"\d{4}-\d\d-\d\dT", e.pop("time"))
    assert entries == RUNLOG
