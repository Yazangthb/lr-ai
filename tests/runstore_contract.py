"""Reusable contract any RunStore must pass. Subclass it in a test module and provide a `store` fixture
that returns a fresh store whose config is the default template (see tests/test_runstore.py)."""
from conftest import paper


class RunStoreContract:
    def test_config_access(self, store):
        assert isinstance(store.config, dict)
        assert "filters" in store.config and "search" in store.config

    def test_papers_round_trip(self, store):
        assert store.load_papers() == []
        papers = [paper("First paper on graphs", doi="10.1/a", year=2020),
                  paper("Second paper on forecasting", arxiv_id="2001.00001", year=2021)]
        store.save_papers(papers)
        back = store.load_papers()
        assert [p.to_dict() for p in back] == [p.to_dict() for p in papers]
        store.save_papers(papers[:1])  # save replaces
        assert [p.id for p in store.load_papers()] == [papers[0].id]

    def test_raw_seq_increments(self, store):
        assert store.next_raw_seq("seed-") == 1
        ref = store.save_raw("seed-01", [paper("A raw record about graphs", doi="10.1/r")])
        assert isinstance(ref, str) and ref
        assert store.next_raw_seq("seed-") == 2
        assert store.next_raw_seq("search-") == 1  # prefixes are independent
        store.save_raw("seed-02", [])
        assert store.next_raw_seq("seed-") == 3

    def test_log_order(self, store):
        assert store.runlog() == []
        store.log("seed", "first", records=2)
        store.log("filter", "second")
        entries = store.runlog()
        assert [e["stage"] for e in entries] == ["seed", "filter"]
        assert [e["summary"] for e in entries] == ["first", "second"]
        assert entries[0]["records"] == 2
        assert all("time" in e for e in entries)
