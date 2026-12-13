import pytest
from runstore_contract import RunStoreContract

from lrai import FileRunStore, RunContext, RunNotFoundError
from lrai.config import render_template


@pytest.fixture
def store(tmp_path):
    (tmp_path / "config.yaml").write_text(render_template("topic", "2026-01-01"), encoding="utf-8")
    return FileRunStore(str(tmp_path), use_cache=False, context=RunContext())


class TestFileRunStore(RunStoreContract):
    def test_directory_layout(self, store, tmp_path):
        from conftest import paper
        ref = store.append_raw("search-", {"-openalex": [paper("Layout check paper", doi="10.1/l")]})
        assert ref == [str(tmp_path / "raw" / "search-01-openalex.jsonl")]
        store.log("x", "y")
        assert (tmp_path / "runlog.jsonl").exists() and "· x**" in (tmp_path / "log.md").read_text(encoding="utf-8")

    def test_missing_run(self, tmp_path):
        with pytest.raises(RunNotFoundError):
            FileRunStore(str(tmp_path / "nope"))
