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
