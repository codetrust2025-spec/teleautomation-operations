"""Employment processes are cached against what they are computed from.

Past the one-minute TTL, an index whose alerts and reviews have not changed is
served at once and refreshed in the background (Phase 4, 12 Dec 2026): the
first AI Mail Review or Mail Alerts read after a quiet minute paid about a
second for a recomputation that changed nothing. A changed fingerprint still
recomputes before answering.
"""
import contextlib
import time

import pytest

from core import recruitment_mail_store as store

KEY = ("public", (10, "2026-12-12", "2026-12-12", 0), ())
INDEX = object()


class NoSQL:
    """A cursor that fails the test if the index is recomputed."""

    def execute(self, *_a, **_k):
        raise AssertionError("recomputed")


@pytest.fixture
def cache(monkeypatch):
    refreshes: list[tuple] = []
    monkeypatch.setattr(store, "_process_fingerprint", lambda cur: KEY)
    monkeypatch.setattr(store, "_refresh_process_index_in_background", refreshes.append)
    monkeypatch.setattr(store, "_process_cache", {"at": None, "key": None, "value": None})

    def seed(age: float, key=KEY):
        store._process_cache.update(at=time.monotonic() - age, key=key, value=INDEX)

    return seed, refreshes


def test_a_fresh_index_is_served_without_a_refresh(cache):
    seed, refreshes = cache
    seed(age=10)
    assert store.employment_process_index(NoSQL()) is INDEX
    assert refreshes == []


def test_an_unchanged_index_past_its_minute_is_served_and_refreshed_behind(cache):
    seed, refreshes = cache
    seed(age=120)
    assert store.employment_process_index(NoSQL()) is INDEX
    assert refreshes == [KEY]


def test_a_changed_fingerprint_recomputes_before_answering(cache):
    seed, refreshes = cache
    seed(age=10, key=("public", (9, "older", "older", 0), ()))
    with pytest.raises(AssertionError, match="recomputed"):
        store.employment_process_index(NoSQL())
    assert refreshes == []


def test_an_index_too_old_to_trust_is_recomputed(cache):
    seed, refreshes = cache
    seed(age=store._PROCESS_STALE_SECONDS + 1)
    with pytest.raises(AssertionError, match="recomputed"):
        store.employment_process_index(NoSQL())


def test_an_explicit_refresh_always_recomputes(cache):
    seed, _refreshes = cache
    seed(age=1)
    with pytest.raises(AssertionError, match="recomputed"):
        store.employment_process_index(NoSQL(), refresh=True)


def test_clearing_the_resolution_forgets_the_index(cache):
    seed, refreshes = cache
    seed(age=120)
    store.clear_resolved_companies()
    with pytest.raises(AssertionError, match="recomputed"):
        store.employment_process_index(NoSQL())
    assert refreshes == []


# ── The background refresh itself ───────────────────────────────────────────

def _wait_for_refresh_to_finish():
    deadline = time.monotonic() + 5
    while not store._process_refresh_lock.acquire(blocking=False):
        assert time.monotonic() < deadline, "the background refresh never finished"
        time.sleep(0.01)
    store._process_refresh_lock.release()


@pytest.fixture
def background(monkeypatch):
    seen = {"fingerprint": KEY, "recomputed": 0}

    @contextlib.contextmanager
    def connection():
        class Conn:
            def cursor(self):
                return contextlib.nullcontext(object())
        yield Conn()

    def recompute(cur, refresh=False):
        assert refresh is True
        seen["recomputed"] += 1

    monkeypatch.setattr(store, "get_connection", connection)
    monkeypatch.setattr(store, "_process_fingerprint", lambda cur: seen["fingerprint"])
    monkeypatch.setattr(store, "employment_process_index", recompute)
    return seen


def test_the_background_refresh_recomputes_when_nothing_changed(background):
    store._refresh_process_index_in_background(KEY)
    _wait_for_refresh_to_finish()
    assert background["recomputed"] == 1


def test_the_background_refresh_stores_nothing_once_the_alerts_moved(background):
    background["fingerprint"] = ("public", (11, "newer", "newer", 0), ())
    store._refresh_process_index_in_background(KEY)
    _wait_for_refresh_to_finish()
    assert background["recomputed"] == 0


def test_only_one_background_refresh_runs_at_a_time(background):
    assert store._process_refresh_lock.acquire(blocking=False)
    try:
        store._refresh_process_index_in_background(KEY)
    finally:
        store._process_refresh_lock.release()
    _wait_for_refresh_to_finish()
    assert background["recomputed"] == 0
