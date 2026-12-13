import time

import pytest

import lrai
from lrai.context import RunContext
from lrai.errors import CancelledError, DeadlineExceededError, RunNotFoundError


def test_public_package_exposes_version_and_context():
    assert lrai.__version__
    assert lrai.RunContext is RunContext


def test_context_cancellation_is_typed():
    context = RunContext(cancel_check=lambda: True)
    with pytest.raises(CancelledError):
        context.check()


def test_context_deadline_is_typed():
    context = RunContext(deadline=time.monotonic() - 1)
    with pytest.raises(DeadlineExceededError):
        context.check()


def test_missing_run_raises_typed_library_error(tmp_path):
    from lrai.run import Run

    with pytest.raises(RunNotFoundError):
        Run(str(tmp_path / "missing"))


def test_http_contexts_keep_rate_limit_and_cache_state_separate(tmp_path):
    first, second = RunContext(), RunContext()
    from lrai.http import set_cache_dir

    set_cache_dir(str(tmp_path / "first"), first)
    set_cache_dir(str(tmp_path / "second"), second)
    first.openalex_rate_limited = True
    first.last_call["api.example.org"] = 1.0

    assert first.cache_dir != second.cache_dir
    assert first.openalex_rate_limited and not second.openalex_rate_limited
    assert first.last_call != second.last_call


def test_throttling_state_survives_between_requests_of_one_operation(monkeypatch):
    """A library call without a context must still throttle its own requests and notify once."""
    import io

    from conftest import REAL_REQUEST
    from lrai import http
    from lrai.sources import openalex

    sleeps, urls = [], []

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def urlopen(req, timeout=None):
        urls.append(req.full_url)
        return Resp(b'{"results": []}')

    monkeypatch.setattr(http, "request", REAL_REQUEST)
    monkeypatch.setattr(http.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(http.time, "sleep", sleeps.append)
    monkeypatch.setattr(http.time, "monotonic", lambda: 100.0)  # frozen clock: no time passes between calls

    openalex.lookup_dois([f"10.1/{i}" for i in range(120)])  # 3 batches, no context given

    assert len(urls) == 3
    assert len(sleeps) == 2 and all(s == pytest.approx(openalex.MIN_INTERVAL) for s in sleeps)
