import datetime as dt
import os
import threading
import time

import pytest

import automations
import config
import gcal
import inbox
import jobs
import workflows

NOW = dt.datetime(2026, 12, 24, 18, 0, tzinfo=gcal.TZ)


@pytest.fixture
def hang(monkeypatch):
    release, started = threading.Event(), []

    def slow(name, answer):
        def run(*a, **k):
            started.append(name)
            release.wait(20)
            return answer
        return run
    monkeypatch.setattr(workflows, "sync", slow("sync", "Sync done."))
    monkeypatch.setattr(workflows, "wrap_up", slow("wrap", "Wrapped."))
    monkeypatch.setattr(automations, "_scratch_tried", {})
    monkeypatch.setattr(automations, "_attempts", {})
    monkeypatch.setattr(automations, "_slow", {}, raising=False)
    monkeypatch.setattr(automations, "_slow_failed", set(), raising=False)
    monkeypatch.setattr(automations, "job_corner", lambda now, cfg: None)
    monkeypatch.setattr(automations, "_events_today", lambda now: [{"id": "e1", "title": "Math class", "start": (NOW + dt.timedelta(minutes=10)).isoformat()}])
    workflows.SCRATCH.parent.mkdir(parents=True, exist_ok=True)
    workflows.SCRATCH.write_text("buy milk\ncall mom\nfix bike\n")
    old = time.time() - 7200
    os.utime(workflows.SCRATCH, (old, old))
    config.save({**config.load(), "scratch_mode": "auto", "wrapup_mode": "auto", "wrapup_time": "17:00", "scratch_min_lines": 3,
                 "scratch_idle_min": 30, "remind_events": True, "remind_lead_min": 15})
    yield release, started
    release.set()
    for t in list(getattr(automations, "_slow", {}).values()):
        t.join(5)


def _tick_in_time(monkeypatch):
    monkeypatch.setattr(automations, "JOBS", [automations.job_scratch, automations.job_wrapup, automations.job_reminders, automations.job_events])
    t = threading.Thread(target=automations.tick, args=(NOW,), daemon=True)
    t.start()
    t.join(5)
    return not t.is_alive()


def test_reminders_and_alerts_fire_while_slow_jobs_hang(hang, monkeypatch):
    release, started = hang
    monkeypatch.setattr(inbox, "_now", lambda: NOW - dt.timedelta(hours=1))
    inbox.add_reminder("take the bins out", (NOW - dt.timedelta(minutes=1)).isoformat())
    assert _tick_in_time(monkeypatch), "the tick waited for a slow job"
    titles = [i["title"] for i in inbox.list_items()]
    assert any("take the bins out" in t for t in titles) and any("Math class" in t for t in titles)
    inbox.add_reminder("second one", (NOW - dt.timedelta(minutes=1)).isoformat())
    assert _tick_in_time(monkeypatch)
    assert any("second one" in i["title"] for i in inbox.list_items())
    assert started.count("sync") == 1 and started.count("wrap") == 1
    assert automations.corner_busy(NOW)


def test_a_slow_job_that_fails_stays_marked_as_failed(hang, monkeypatch):
    release, _ = hang

    def broken():
        raise RuntimeError("model is down")
    monkeypatch.setattr(workflows, "sync", broken)
    release.set()
    for _n in range(2):
        assert _tick_in_time(monkeypatch)
        for t in list(automations._slow.values()):
            t.join(5)
    assert jobs._marks["scratch"]["ok"] is False and "model is down" in jobs._marks["scratch"]["err"]
    assert jobs._marks["wrapup"]["ok"] is True


