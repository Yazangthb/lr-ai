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

    def test_append_raw_allocates_sequence(self, store):
        first = store.append_raw("seed-", {"": [paper("A raw record about graphs", doi="10.1/r")]})
        assert len(first) == 1 and isinstance(first[0], str) and first[0]
        second = store.append_raw("seed-", {"": []})
        assert second != first
        other = store.append_raw("search-", {"-a": [paper("Another raw record", doi="10.1/s")], "-b": []})
        assert len(other) == 2 and len(set(other + first + second)) == 4  # prefixes are independent

    def test_raw_provenance(self, store):
        assert store.raw_provenance() == {}
        a = paper("Seeded paper on graphs", doi="10.1/a", found_via=["seed:q1"])
        b = paper("Searched paper on graphs", doi="10.1/b", found_via=["search:openalex:q1"])
        c = paper("Added paper on graphs", doi="10.1/c")
        store.append_raw("seed-", {"": [a]})
        store.append_raw("seed-", {"": [a]})  # re-running a step does not inflate the sets
        store.append_raw("search-", {"-openalex": [b]})
        store.append_raw("manual-", {"": [c]})
        assert store.raw_provenance() == {"seed": {a.id}, "openalex": {b.id}, "manual": {c.id}}

    def test_log_order(self, store):
        assert store.runlog() == []
        store.log("seed", "first", records=2)
        store.log("filter", "second")
        entries = store.runlog()
        assert [e["stage"] for e in entries] == ["seed", "filter"]
        assert [e["summary"] for e in entries] == ["first", "second"]
        assert entries[0]["records"] == 2
        assert all("time" in e for e in entries)
