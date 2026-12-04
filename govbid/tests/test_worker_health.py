"""A worker that has lost its database must stop looking healthy.

The worker catches a failing tick and tries again (the database may come back), so from outside it looks like an
idle worker. The heartbeat file is the only thing that tells a container platform otherwise: it is touched only when
something that needed the database worked.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import time

import psycopg
import pytest

from govbid.orchestrator import worker as w


class _Ticks(w.Worker):
    """A worker whose tick is whatever the test says, so no job queue is needed."""

    def __init__(self, behaviours: list):
        super().__init__(worker_id="test-worker")
        self.behaviours = behaviours

    async def tick(self):
        what = self.behaviours.pop(0)
        if isinstance(what, BaseException):
            raise what
        return what


def _path() -> str:
    from govbid.config import get_settings

    return get_settings().WORKER_HEARTBEAT_FILE


def test_there_is_no_heartbeat_before_the_first_good_tick_so_a_new_worker_is_not_yet_healthy():
    assert not os.path.exists(_path())
    assert w.heartbeat_age_seconds() is None
    assert w.is_healthy() is False


def test_a_beat_makes_it_healthy_and_it_goes_stale():
    w.beat()
    assert w.is_healthy() is True
    assert w.heartbeat_age_seconds() < 5
    assert w.is_healthy(now=time.time() + 30) is True  # a quiet half minute is fine
    assert w.is_healthy(now=time.time() + 600) is False  # ten minutes of nothing is not


def test_the_limit_is_never_under_a_minute_and_grows_with_the_poll_interval(monkeypatch):
    from govbid.config import get_settings

    w.beat()
    monkeypatch.setenv("WORKER_POLL_SECONDS", "30")  # a slow poll: ten intervals is five minutes
    get_settings.cache_clear()
    assert w.is_healthy(now=time.time() + 200) is True
    assert w.is_healthy(now=time.time() + 400) is False


async def test_a_good_tick_records_the_heartbeat_and_a_failing_one_does_not():
    stop = asyncio.Event()
    good = _Ticks([None])
    task = asyncio.create_task(good.run_forever(stop))
    for _ in range(100):
        if os.path.exists(_path()):
            break
        await asyncio.sleep(0.02)
    stop.set()
    await asyncio.wait_for(task, 5)
    assert w.is_healthy() is True

    os.remove(_path())
    stop = asyncio.Event()
    bad = _Ticks([psycopg.OperationalError("the database is down")] * 3)
    task = asyncio.create_task(bad.run_forever(stop))
    await asyncio.sleep(0.3)  # several ticks, every one of them failing
    stop.set()
    await asyncio.wait_for(task, 5)
    assert not os.path.exists(_path()), (
        "a worker that cannot reach its database must not record a heartbeat"
    )
    assert w.is_healthy() is False


def test_the_health_command_is_what_a_container_runs(tmp_path):
    """`python -m govbid.orchestrator.worker --health` exits 1 with no heartbeat and 0 with a fresh one."""
    env = {**os.environ, "WORKER_HEARTBEAT_FILE": str(tmp_path / "hb")}
    cmd = [sys.executable, "-m", "govbid.orchestrator.worker", "--health"]
    stale = subprocess.run(cmd, env=env, capture_output=True, check=False)  # noqa: S603
    assert stale.returncode == 1
    (tmp_path / "hb").write_text("")
    fresh = subprocess.run(cmd, env=env, capture_output=True, check=False)  # noqa: S603
    assert fresh.returncode == 0
    old = time.time() - 3600
    os.utime(tmp_path / "hb", (old, old))
    gone = subprocess.run(cmd, env=env, capture_output=True, check=False)  # noqa: S603
    assert gone.returncode == 1


def test_a_heartbeat_that_cannot_be_written_never_stops_the_worker(monkeypatch):
    monkeypatch.setenv("WORKER_HEARTBEAT_FILE", os.devnull + "/not/a/directory/hb")
    from govbid.config import get_settings

    get_settings.cache_clear()
    w.beat()  # must not raise


@pytest.fixture(autouse=True)
def _settings_fresh():
    from govbid.config import get_settings

    get_settings.cache_clear()
    yield
    get_settings.cache_clear()
