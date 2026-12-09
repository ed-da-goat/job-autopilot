"""Per-host politeness limiter in jobhunt.net."""

from __future__ import annotations

import threading
import time

from jobhunt import net


def _reset(monkeypatch, interval: float) -> None:
    monkeypatch.setattr(net, "MIN_INTERVAL_SECONDS", interval)
    monkeypatch.setattr(net, "_next_slot_by_host", {})


def test_same_host_requests_are_spaced_by_min_interval(monkeypatch):
    # A frozen clock checks the spacing the limiter asks for, not the OS timer's
    # resolution (Windows sleeps can return a few ms early).
    _reset(monkeypatch, 0.2)
    waits: list[float] = []

    class FrozenClock:
        sleep = staticmethod(lambda seconds: waits.append(round(seconds, 6)))

        @staticmethod
        def monotonic() -> float:
            return 100.0

    monkeypatch.setattr(net, "time", FrozenClock)
    net._throttle("https://a.example.com/one")
    net._throttle("https://A.example.com/two")  # host match is case-insensitive
    net._throttle("https://a.example.com/three")
    assert waits == [0.2, 0.4], waits


def test_different_hosts_do_not_wait_on_each_other(monkeypatch):
    _reset(monkeypatch, 0.5)
    t0 = time.monotonic()
    for host in ("x.wd5.myworkdayjobs.com", "y.wd5.myworkdayjobs.com", "z.wd1.myworkdayjobs.com"):
        net._throttle(f"https://{host}/wday/cxs/jobs")
    assert time.monotonic() - t0 < 0.2


def test_concurrent_callers_to_one_host_never_share_a_slot(monkeypatch):
    # A frozen clock makes this check the slots the limiter hands out, not how fast a busy
    # machine schedules threads (wall-clock gaps flaked on shared CI runners).
    _reset(monkeypatch, 0.1)
    waits: list[float] = []
    lock = threading.Lock()

    def fake_sleep(seconds: float) -> None:
        with lock:
            waits.append(round(seconds, 6))

    class FrozenClock:
        sleep = staticmethod(fake_sleep)

        @staticmethod
        def monotonic() -> float:
            return 100.0

    monkeypatch.setattr(net, "time", FrozenClock)

    threads = [threading.Thread(target=net._throttle, args=("https://one.example.com/",)) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    # One caller goes at once; the other four each get their own later slot.
    assert sorted(waits) == [0.1, 0.2, 0.3, 0.4], waits


def test_pool_of_boards_on_one_host_keeps_the_interval(monkeypatch, tmp_path):
    """The harvest thread pool overlaps requests, but request starts to one host stay
    MIN_INTERVAL apart: a frozen clock makes the reserved slots exact."""
    from types import SimpleNamespace

    from jobhunt import db as db_module
    from jobhunt import harvest as harvest_module
    from jobhunt.sources import greenhouse

    _reset(monkeypatch, 0.5)
    waits: list[float] = []
    waits_lock = threading.Lock()

    def record_sleep(seconds: float) -> None:
        with waits_lock:
            waits.append(round(seconds, 6))

    class FrozenClock:
        sleep = staticmethod(record_sleep)

        @staticmethod
        def monotonic() -> float:
            return 100.0

    class Response:
        status_code = 200
        headers: dict = {}

        @staticmethod
        def json() -> dict:
            return {"jobs": []}

    monkeypatch.setattr(net, "time", FrozenClock)
    monkeypatch.setattr(
        net, "requests",
        SimpleNamespace(get=lambda *a, **k: Response(), RequestException=Exception),
    )
    assert greenhouse.PARALLEL_BOARDS > 1
    conn = db_module.connect(tmp_path / "pool.db")
    try:
        for i in range(12):
            conn.execute(
                "INSERT INTO companies (name, platform, slug, watchlist, added_at) "
                "VALUES (?, 'greenhouse', ?, 0, '')", (f"C{i}", f"c{i}"),
            )
        conn.commit()
        harvest_module.run_harvest(conn, sources=["greenhouse"])
    finally:
        conn.close()
    # 12 request starts to one host: the first goes at once, each next one a full interval later.
    assert sorted(waits) == [round(0.5 * k, 6) for k in range(1, 12)], waits
