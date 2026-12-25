import datetime as dt
import os
import time

import pytest

import automations
import config
import corner
import corner_graph
import llm_lease
import mailwatch
import paper
import vector_pod


@pytest.fixture
def lease(tmp_path, monkeypatch):
    f = tmp_path / "state" / "companion"
    monkeypatch.setenv("ROSIE_LLM_LEASE", str(f))

    def hold(age=0.0):
        f.parent.mkdir(exist_ok=True)
        f.touch()
        t = time.time() - age
        os.utime(f, (t, t))

    return hold


@pytest.mark.parametrize("age,held", [(0, True), (80, True), (95, False), (3600, False), (-60, True), (-200, False)])
def test_a_lease_is_fresh_for_ninety_seconds(lease, age, held):
    lease(age)
    assert llm_lease.active() is held


def test_no_lease_file_or_folder_means_free(lease):
    assert llm_lease.active() is False and llm_lease.wait(0) is True


def test_wait_gives_up_at_the_limit_and_returns_when_freed(lease):
    lease()
    started = time.monotonic()
    assert llm_lease.wait(0.3, poll=0.05) is False and 0.25 < time.monotonic() - started < 3
    assert llm_lease.wait(30, poll=0.05, stop=lambda: True) is False
    lease(89.8)
    assert llm_lease.wait(5, poll=0.05) is True


def test_the_scheduler_skips_model_jobs_and_keeps_the_rest(lease, monkeypatch):
    ran = []

    def job(name):
        def f(now, cfg):
            ran.append(name)
        f.__name__ = "job_" + name
        return f

    models = ["brief", "paper", "mail", "schedules", "model_scout", "scratch", "wrapup"]
    monkeypatch.setattr(automations, "JOBS", [job(n) for n in models + ["reminders"]])
    lease()
    automations.tick()
    assert ran == ["reminders"]
    ran.clear()
    lease(500)
    automations.tick()
    assert ran == models + ["reminders"]


def test_the_model_jobs_listed_are_real_jobs():
    real = {j.__name__.removeprefix("job_") for j in automations.JOBS}
    assert automations.MODEL_JOBS and automations.MODEL_JOBS <= real


def test_browsing_and_the_mind_pause(lease):
    lease()
    s = corner.settings()
    s["corner_on"] = True
    assert corner.pause_reason(s=s) == llm_lease.REASON
    assert corner.busy_reason(s=s) == llm_lease.REASON
    assert corner_graph.wait_reason() == llm_lease.REASON


def test_the_paper_makes_no_model_call(lease, monkeypatch):
    lease()
    monkeypatch.setattr(paper, "LEASE_WAIT_S", 0)
    posts = []
    m = paper.Model(post=lambda *a, **k: posts.append(a))
    assert m.ask("s", "u") is None and posts == [] and m.used == 0


def test_mail_triage_stops_and_leaves_the_mail_for_later(lease, monkeypatch):
    lease()
    monkeypatch.setattr(mailwatch, "LEASE_WAIT_S", 0)
    monkeypatch.setattr(mailwatch.gmail, "accounts", lambda: [{"name": "a"}])
    monkeypatch.setattr(mailwatch.gmail, "list_ids", lambda *a: ["m1"])
    seen = []
    monkeypatch.setattr(mailwatch, "triage", lambda *a: seen.append("triage"))
    monkeypatch.setattr(mailwatch.gmail, "get", lambda *a: seen.append("get"))
    assert mailwatch.check()["new"] == 0 and seen == [] and "m1" not in mailwatch._seen("a")


def test_vector_stays_quiet(lease, monkeypatch):
    monkeypatch.setattr(vector_pod, "rosie_voice", lambda: True)
    monkeypatch.setattr(vector_pod, "busy", lambda: False)
    monkeypatch.setattr(vector_pod, "robot", lambda: type("Bot", (), {"asleep": lambda self: False})())
    monkeypatch.setitem(vector_pod.vector_pad.status, "driving", False)
    monkeypatch.setattr(vector_pod._menu, "open", False, raising=False)
    assert vector_pod._life_can_talk() is True
    lease()
    assert vector_pod._life_can_talk() is False
