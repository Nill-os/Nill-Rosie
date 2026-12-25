import datetime as dt
import os
import sys
import types
import threading
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import a0
import actions
import agent
import config
import corner
import gcal
import inbox
import pchealth
import proposals
import workqueue
import llm_lease
import workqueue_api


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(corner, "STAGE_FLAG", workqueue.DB.parent / "no-staging")
    monkeypatch.setattr(corner, "_busy_probe", None)
    monkeypatch.setattr(corner, "GPU_HOLD", "")
    monkeypatch.setattr(corner, "owner_recent", lambda s: False)
    monkeypatch.setitem(corner.state, "running", False)
    monkeypatch.setattr(corner, "_health", {"hot": False, "ram_held": False, "freed": 0, "unload": False})
    monkeypatch.setattr(os, "getloadavg", lambda: (0.0, 0.0, 0.0))
    monkeypatch.setattr(a0, "turn_active", lambda: False)
    monkeypatch.setitem(a0._late, "until", 0.0)
    llm_lease.path().unlink(missing_ok=True)
    monkeypatch.setattr(workqueue, "runner", lambda prompt, chat_id, untrusted: ("Done it.", [], []))
    monkeypatch.setattr(workqueue, "_current", None)
    monkeypatch.setattr(workqueue, "_executing", set())
    monkeypatch.setattr(workqueue, "_last_error", "")
    monkeypatch.setattr(workqueue, "_busy", threading.Event())
    agent.TURN_OUTSIDE.clear()


@pytest.fixture
def ran(monkeypatch):
    calls = []
    monkeypatch.setitem(actions._executors, "tool", lambda name, args: calls.append((name, args)) or {"status": "done"})
    return calls


def now():
    return dt.datetime.now(gcal.TZ)


def tick():
    workqueue.job(now(), config.load())
    for t in threading.enumerate():
        if t.name == "workqueue":
            t.join(10)


def wants(*summaries):
    def run(prompt, chat_id, untrusted):
        cards = [actions.queue_tool("add_task", {"title": s}, s) for s in summaries]
        return "Ready.", [{"token": c["token"], "summary": c["summary"], "risk_text": c["risk_text"]} for c in cards], []
    return run


def waiting():
    return sorted(proposals.list_(), key=lambda p: p["id"])


def status(job):
    return workqueue.get(job["id"])["status"]


def test_jobs_survive_a_reopened_database():
    job = workqueue.add("x" * 100)
    workqueue._ready.clear()
    got = workqueue.get(job["id"])
    assert got["prompt"] == "x" * 100 and got["title"] == "x" * 80 and got["status"] == "queued" and got["source"] == "owner"


@pytest.mark.parametrize("args", [("",), ("   ",), ("y" * 2001,), ("ok", "soon")])
def test_add_refuses_bad_input(args):
    with pytest.raises(ValueError):
        workqueue.add(*args)


def test_at_most_100_queued():
    for i in range(100):
        workqueue.add(f"job {i}")
    with pytest.raises(ValueError):
        workqueue.add("one more")


def test_one_job_at_a_time(monkeypatch):
    gate, started = threading.Event(), []

    def slow(prompt, chat_id, untrusted):
        started.append(chat_id)
        gate.wait(10)
        return "Done it.", [], []
    monkeypatch.setattr(workqueue, "runner", slow)
    a, b = workqueue.add("a"), workqueue.add("b")
    workqueue.job(now(), config.load())
    workqueue.job(now(), config.load())
    assert started in ([], [f"queue-{a['id']}"]) and status(a) == "running" and status(b) == "queued"
    gate.set()
    tick()
    tick()
    assert started == [f"queue-{a['id']}", f"queue-{b['id']}"] and status(b) == "done"


def test_order_and_move():
    a, b, c = (workqueue.add(p) for p in "abc")
    workqueue.move(c["id"], "up")
    workqueue.move(a["id"], "down")
    assert [j["prompt"] for j in workqueue.list_("queued")] == ["c", "a", "b"]
    workqueue.move(c["id"], "up")
    with pytest.raises(ValueError):
        workqueue.move(a["id"], "sideways")
    seen = []
    workqueue.runner = lambda p, c_, u: seen.append(p) or ("ok", [], [])
    for _ in range(3):
        tick()
    assert seen == ["c", "a", "b"]


def test_result_is_saved_and_announced():
    job = workqueue.add("sum up my week")
    workqueue.runner = lambda p, c, u: ("z" * 30000, [], [])
    tick()
    got = workqueue.get(job["id"])
    assert got["status"] == "done" and len(got["result"]) == 20000 and got["finished"] and got["attempts"] == 1
    item = inbox.list_items()[0]
    assert "sum up my week" in item["title"] and item["body"] == "z" * 300
    assert workqueue.summary()["done_today"] == 1


def lease(monkeypatch, age):
    llm_lease.path().parent.mkdir(parents=True, exist_ok=True)
    llm_lease.path().write_text("x")
    os.utime(llm_lease.path(), (time.time() - age, time.time() - age))


def stage(monkeypatch):
    corner.STAGE_FLAG.parent.mkdir(parents=True, exist_ok=True)
    corner.STAGE_FLAG.write_text("")


BLOCKS = [
    ("off", lambda m: config.save({**config.load(), "workqueue_on": False}), "off"),
    ("battery", lambda m: m.setattr(pchealth, "on_battery", lambda: True), "battery"),
    ("stage", stage, "new version"),
    ("load", lambda m: m.setattr(os, "getloadavg", lambda: (999.0, 0, 0)), "busy"),
    ("probe", lambda m: m.setattr(corner, "_busy_probe", lambda n: "Checking mail."), "mail"),
    ("gpu", lambda m: m.setattr(corner, "GPU_HOLD", "Held for tuning."), "tuning"),
    ("hot", lambda m: m.setattr(pchealth, "cpu_temp", lambda: 999.0), "cool"),
    ("a0", lambda m: m.setattr(a0, "turn_active", lambda: True), "Agent Zero"),
    ("a0 late", lambda m: m.setitem(a0._late, "until", time.time() + 100), "Agent Zero"),
    ("companion", lambda m: lease(m, 10), "companion"),
    ("browsing", lambda m: m.setitem(corner.state, "running", True), "browsing"),
    ("owner in Rosie", lambda m: m.setattr(corner, "owner_recent", lambda s: True), "away"),
    ("owner at PC", lambda m: m.setattr(pchealth, "input_idle_s", lambda: 30.0), "away"),
    ("idle unknown", lambda m: m.setattr(pchealth, "input_idle_s", lambda: None), "away"),
]


@pytest.mark.parametrize("name,setup,word", BLOCKS, ids=[b[0] for b in BLOCKS])
def test_blocked(name, setup, word, monkeypatch):
    job = workqueue.add("a")
    setup(monkeypatch)
    assert word.lower() in workqueue.blocked_reason(now(), config.load()).lower()
    tick()
    assert status(job) == "queued"
    assert word.lower() in workqueue.summary()["paused_reason"].lower()


def test_a_broken_lease_module_blocks(monkeypatch):
    monkeypatch.setattr(llm_lease, "active", boom)
    assert "could not check" in workqueue.blocked_reason(now(), config.load()).lower()


def test_nothing_blocks_a_quiet_pc(monkeypatch):
    lease(monkeypatch, 200)
    assert workqueue.blocked_reason(now(), config.load()) == ""


def test_idle_minutes_setting_counts(monkeypatch):
    monkeypatch.setattr(pchealth, "input_idle_s", lambda: 9 * 60.0)
    assert workqueue.blocked_reason(now(), config.load())
    config.save({**config.load(), "workqueue_idle_min": 5})
    assert workqueue.blocked_reason(now(), config.load()) == ""


def boom(*a, **k):
    raise RuntimeError("nope")


@pytest.mark.parametrize("target,name", [(pchealth, "on_battery"), (pchealth, "cpu_temp"), (pchealth, "input_idle_s"), (corner, "_load_probe"),
                                         (corner, "health_reason"), (corner, "owner_recent"), (corner, "settings"), (a0, "turn_active")])
def test_a_raising_check_blocks_and_says_so(target, name, monkeypatch):
    job = workqueue.add("a")
    monkeypatch.setattr(target, name, boom)
    tick()
    assert status(job) == "queued"
    assert "could not check" in workqueue.summary()["paused_reason"].lower()


def test_a_broken_tick_shows_in_paused_reason(monkeypatch):
    workqueue.add("a")
    real = workqueue._pick
    monkeypatch.setattr(workqueue, "_pick", boom)
    workqueue.job(now(), config.load())
    assert "RuntimeError" in workqueue.summary()["paused_reason"]
    monkeypatch.setattr(workqueue, "_pick", real)
    tick()
    assert workqueue.summary()["paused_reason"] == ""


def test_now_skips_only_the_owner_away_check(monkeypatch):
    monkeypatch.setattr(corner, "owner_recent", lambda s: True)
    monkeypatch.setattr(pchealth, "input_idle_s", lambda: 0.0)
    later, soon = workqueue.add("later"), workqueue.add("soon", run_when="now")
    monkeypatch.setattr(pchealth, "on_battery", lambda: True)
    tick()
    assert status(soon) == "queued"
    monkeypatch.setattr(pchealth, "on_battery", lambda: False)
    tick()
    assert status(soon) == "done" and status(later) == "queued"


def test_pending_actions_wait_for_approval(ran):
    workqueue.runner = wants("Add one", "Add two")
    job = workqueue.add("plan")
    before = set(actions._pending)
    tick()
    assert set(actions._pending) == before and ran == []
    got = workqueue.get(job["id"])
    assert got["status"] == "needs_approval" and got["result"] == "Ready."
    cards = waiting()
    assert [c["kind"] for c in cards] == ["queued_action", "queued_action"]
    assert cards[0]["payload"]["job"] == job["id"] and cards[0]["payload"]["name"] == "add_task" and cards[0]["payload"]["args"] == {"title": "Add one"}
    assert cards[0]["source"] == f"workqueue:{job['id']}" and cards[0]["key"] == f"queue:{job['id']}:0" and "risk" in cards[0]["detail"]
    tick()
    assert ran == [] and status(job) == "needs_approval"


def test_approving_runs_exactly_once(ran):
    workqueue.runner = wants("Add one", "Add two")
    job = workqueue.add("plan")
    tick()
    one, two = waiting()
    assert proposals.approve(one["id"])["status"] == "approved"
    assert "error" in proposals.approve(one["id"])
    again = workqueue.approve_action(one["payload"])
    assert again["status"] == "error" and ran == [("add_task", {"title": "Add one"})] and status(job) == "needs_approval"
    proposals.approve(two["id"])
    got = workqueue.get(job["id"])
    assert got["status"] == "done" and len(ran) == 2 and "Add two" in got["result"]


def test_an_action_that_reports_failure_is_recorded_not_reoffered(monkeypatch):
    monkeypatch.setitem(actions._executors, "tool", lambda n, a: {"status": "refused", "message": "Those never move."})
    workqueue.runner = wants("Move it")
    job = workqueue.add("plan")
    tick()
    out = proposals.approve(waiting()[0]["id"])
    assert out["status"] == "approved" and out["result"]["status"] == "error" and waiting() == []
    got = workqueue.get(job["id"])
    assert got["status"] == "done" and "Those never move." in got["error"]


def test_delete_actions_use_the_same_executor(monkeypatch):
    gone = []
    monkeypatch.setattr(gcal, "delete_event", gone.append)

    def run(p, c, u):
        card = actions._queue("delete", "Delete event: x", {"event_id": "e1"})
        return "Ready.", [{"token": card["token"], "summary": card["summary"]}], []
    workqueue.runner = run
    job = workqueue.add("plan")
    tick()
    card = waiting()[0]
    assert card["payload"]["kind"] == "delete" and card["payload"]["payload"] == {"event_id": "e1"} and gone == []
    proposals.approve(card["id"])
    assert gone == ["e1"] and status(job) == "done"


def test_an_action_that_cannot_be_kept_never_runs():
    workqueue.runner = lambda p, c, u: ("Ready.", [{"token": "gone", "summary": "Send it"}], [])
    job = workqueue.add("plan")
    tick()
    got = workqueue.get(job["id"])
    assert got["status"] == "failed" and "nothing ran" in got["error"] and waiting() == []


def test_dismissing_settles_the_job(ran):
    workqueue.runner = wants("Add one", "Add two")
    job = workqueue.add("plan")
    tick()
    one, two = waiting()
    proposals.dismiss(one["id"])
    assert status(job) == "needs_approval" and workqueue.list_()[0]["status"] == "needs_approval"
    proposals.dismiss(two["id"])
    assert workqueue.list_()[0]["status"] == "done" and ran == []
    assert "turned it down" in workqueue.get(job["id"])["error"]


def test_job_tick_also_settles_dismissed(ran):
    workqueue.runner = wants("Add one")
    job = workqueue.add("plan")
    tick()
    proposals.dismiss(waiting()[0]["id"])
    tick()
    with workqueue._db() as c:
        assert c.execute("SELECT status FROM jobs WHERE id=?", (job["id"],)).fetchone()["status"] == "done"


def test_cancel_waiting_job_withdraws_its_actions(ran):
    workqueue.runner = wants("Add one")
    job = workqueue.add("plan")
    tick()
    card = waiting()[0]
    workqueue.cancel(job["id"])
    assert waiting() == [] and "error" in proposals.approve(card["id"])
    with pytest.raises(ValueError):
        workqueue.approve_action(card["payload"])
    assert ran == [] and status(job) == "cancelled"


def test_retry_asks_again_with_a_new_key(ran):
    workqueue.runner = wants("Add one")
    job = workqueue.add("plan")
    tick()
    workqueue.cancel(job["id"])
    workqueue.retry(job["id"])
    tick()
    assert [c["key"] for c in waiting()] == [f"queue:{job['id']}:1"] and status(job) == "needs_approval"


def test_cancel_while_running_discards_the_result(ran):
    gate, inside = threading.Event(), threading.Event()
    inner = wants("Add one")

    def slow(p, c, u):
        inside.set()
        gate.wait(10)
        return inner(p, c, u)
    workqueue.runner = slow
    job = workqueue.add("a")
    before = set(actions._pending)
    workqueue.job(now(), config.load())
    assert inside.wait(10)
    workqueue.cancel(job["id"])
    gate.set()
    tick()
    got = workqueue.get(job["id"])
    assert got["status"] == "cancelled" and got["result"] == "" and waiting() == [] and set(actions._pending) == before


def test_retry_and_clear_rules():
    a, b = workqueue.add("a"), workqueue.add("b")
    with pytest.raises(ValueError):
        workqueue.retry(a["id"])
    workqueue.cancel(a["id"])
    with pytest.raises(ValueError):
        workqueue.cancel(a["id"])
    assert workqueue.retry(a["id"])["status"] == "queued"
    assert [j["prompt"] for j in workqueue.list_("queued")] == ["b", "a"]
    workqueue.cancel(b["id"])
    assert workqueue.clear_finished() == 1 and workqueue.get(b["id"]) is None and workqueue.get(a["id"])


def test_a_job_left_running_after_a_restart_is_failed_not_rerun():
    job = workqueue.add("a")
    with workqueue._db() as c:
        c.execute("UPDATE jobs SET status='running' WHERE id=?", (job["id"],))
    seen = []
    workqueue.runner = lambda p, c_, u: seen.append(p) or ("ok", [], [])
    tick()
    tick()
    got = workqueue.get(job["id"])
    assert seen == [] and got["status"] == "failed"
    assert got["error"] == "Rosie restarted while this was running. Check what was done before you run it again."


def test_restart_sweep_happens_even_when_blocked():
    job = workqueue.add("a")
    with workqueue._db() as c:
        c.execute("UPDATE jobs SET status='running' WHERE id=?", (job["id"],))
    config.save({**config.load(), "workqueue_on": False})
    tick()
    assert status(job) == "failed"


def test_an_approval_cut_off_by_a_restart_is_not_repeated(ran):
    workqueue.runner = wants("Add one")
    job = workqueue.add("plan")
    tick()
    card = waiting()[0]
    with workqueue._db() as c:
        c.execute("UPDATE jobs SET actions=replace(actions, '\"waiting\"', '\"running\"') WHERE id=?", (job["id"],))
    tick()
    got = workqueue.get(job["id"])
    assert got["status"] == "failed" and "Check what was done" in got["error"]
    assert workqueue.approve_action(card["payload"])["status"] == "error" and ran == []


def test_an_exception_fails_the_job_and_does_not_retry():
    seen = []

    def bad(p, c, u):
        seen.append(p)
        raise RuntimeError("model fell over")
    workqueue.runner = bad
    job = workqueue.add("a")
    tick()
    tick()
    got = workqueue.get(job["id"])
    assert seen == ["a"] and got["status"] == "failed" and "model fell over" in got["error"]
    assert inbox.list_items()[0]["title"].startswith("Failed")


@pytest.mark.parametrize("reply,error", [
    ("Agent Zero is still working on that. Ask me again in a few minutes for the result.", "This took too long. Check what was done before you run it again."),
    ("Agent Zero stopped partway. It already used: add_task. I didn't redo anything, so check what it finished before asking again.", "stopped partway"),
    ("(Agent Zero isn't answering, so my own model answered: x) The language model did not answer (timeout). Try again in a moment.", "did not answer"),
    ("I got stuck. Please rephrase.", "got stuck"),
])
def test_an_unfinished_reply_is_never_done_and_never_rerun(reply, error):
    seen = []
    workqueue.runner = lambda p, c, u: seen.append(p) or (reply, [], [])
    job = workqueue.add("a")
    tick()
    tick()
    got = workqueue.get(job["id"])
    assert seen == ["a"] and got["status"] == "failed" and error in got["error"]


def test_unfinished_run_offers_no_approvals(ran):
    inner = wants("Add one")
    workqueue.runner = lambda p, c, u: ("Agent Zero is still working on that. Ask me again in a few minutes for the result.", inner(p, c, u)[1], [])
    job = workqueue.add("a")
    before = set(actions._pending)
    tick()
    got = workqueue.get(job["id"])
    assert waiting() == [] and set(actions._pending) == before and got["status"] == "failed" and "Add one" in got["error"]


def test_outside_jobs_run_untrusted():
    seen = []
    workqueue.runner = lambda p, c, u: seen.append(u) or ("ok", [], [])
    workqueue.add("mine", source="owner")
    workqueue.add("theirs", source="other")
    workqueue.add("unknown", source="mail")
    for _ in range(3):
        tick()
    assert seen == [False, True, True]


def test_the_real_runner_calls_agent_chat(monkeypatch):
    got = {}

    def fake(history, text, **kw):
        got.update(history=history, text=text, **kw)
        agent.TURN_OUTSIDE[kw["chat_id"]] = True
        return "ok", [], []
    monkeypatch.setattr(agent, "chat", fake)
    monkeypatch.setattr(workqueue, "runner", None)
    job = workqueue.add("a", source="other")
    tick()
    assert got == {"history": [], "text": got["text"], "chat_id": f"queue-{job['id']}", "untrusted": True}
    assert got["text"].endswith("a") and not got["text"].startswith("a") and f"queue-{job['id']}" not in agent.TURN_OUTSIDE


def test_tools():
    out = workqueue.tool_queue_add("tidy notes", _confirmed=True)
    assert out["status"] == "queued" and workqueue.get(out["id"])["source"] == "other"
    assert workqueue.tool_queue_add("x", when="now", _confirmed=True)["run_when"] == "now"
    assert "error" in workqueue.tool_queue_add("") and "error" in workqueue.tool_queue_add("x", when="later")
    listed = workqueue.tool_queue_list()
    assert [j["title"] for j in listed["jobs"]] == ["tidy notes", "x"] and "result" not in listed["jobs"][0]


def test_a_job_from_chat_always_needs_a_yes_that_shows_all_of_it():
    words = "tidy my notes " + "and more " * 150 + "then the last part"
    asked = workqueue.tool_queue_add(words, when="now")
    assert asked["status"] == "needs_confirmation" and words in asked["summary"] and workqueue.list_() == []
    assert words in agent.guard("queue_add", {"job": words}, True)["summary"]
    kept = actions._pending[asked["token"]]["payload"]
    made = agent._run_confirmed(kept["name"], kept["args"])
    job = workqueue.get(made["id"])
    assert (job["prompt"], job["run_when"], job["source"]) == (words, "now", "other")


def test_one_approval_never_starts_twice():
    workqueue.runner = lambda p, c, u: (_ for _ in ()).throw(RuntimeError("lost"))
    job = workqueue.add("apply", run_when="now", once=True)
    workqueue.cancel(job["id"])
    assert workqueue.retry(job["id"])["status"] == "queued"
    tick()
    assert workqueue.get(job["id"])["status"] == "failed"
    with pytest.raises(ValueError, match="one try"):
        workqueue.retry(job["id"])


def test_a_cancelled_job_waits_for_its_old_run_to_end(monkeypatch):
    job = workqueue.add("slow")
    workqueue.cancel(job["id"])
    monkeypatch.setattr(workqueue, "_current", job["id"])
    with pytest.raises(ValueError, match="still ending"):
        workqueue.retry(job["id"])


def test_an_older_queue_file_gets_the_new_column(tmp_path, monkeypatch):
    import sqlite3
    old = tmp_path / "old.db"
    monkeypatch.setattr(workqueue, "DB", old)
    job = workqueue.add("kept")
    c = sqlite3.connect(old)
    c.execute("ALTER TABLE jobs DROP COLUMN once")
    c.commit()
    c.close()
    workqueue._ready.discard(str(old))
    assert workqueue.get(job["id"])["once"] == 0


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(workqueue_api.router)
    return TestClient(app)


def test_api(client):
    r = client.post("/api/workqueue", json={"prompt": "a", "run_when": "now"})
    assert r.status_code == 200 and r.json()["source"] == "owner"
    jid = r.json()["id"]
    b = client.post("/api/workqueue", json={"prompt": "b", "source": "other"}).json()
    assert b["source"] == "owner"
    assert client.post(f"/api/workqueue/{b['id']}/move", json={"dir": "up"}).status_code == 200
    got = client.get("/api/workqueue").json()
    assert [j["prompt"] for j in got["jobs"]] == ["b", "a"]
    assert got["settings"] == {"workqueue_on": True, "workqueue_idle_min": 10}
    assert set(got["summary"]) == {"queued", "running", "needs_approval", "done_today", "paused_reason", "enabled"}
    assert client.post(f"/api/workqueue/{jid}/cancel").json()["status"] == "cancelled"
    assert client.post(f"/api/workqueue/{jid}/retry").json()["status"] == "queued"
    client.post(f"/api/workqueue/{jid}/cancel")
    assert client.post("/api/workqueue/clear").json() == {"removed": 1}


@pytest.mark.parametrize("path,body", [
    ("", {"prompt": ""}), ("", {"prompt": "x" * 2001}), ("", {"prompt": "a", "run_when": "later"}), ("", {}),
    ("/99/cancel", None), ("/99/retry", None), ("/99/move", {"dir": "up"}),
    ("/settings", {"workqueue_idle_min": 0}), ("/settings", {"workqueue_idle_min": 241}), ("/settings", {"workqueue_idle_min": "5"}),
    ("/settings", {"workqueue_idle_min": 2.5}), ("/settings", {"workqueue_on": "no"}), ("/settings", {"workqueue_on": False, "workqueue_idle_min": 999}),
])
def test_api_refuses(client, path, body):
    r = client.post("/api/workqueue" + path, json=body)
    assert r.status_code in (400, 422)
    assert config.load()["workqueue_on"] is True and config.load()["workqueue_idle_min"] == 10


def test_api_settings(client):
    r = client.post("/api/workqueue/settings", json={"workqueue_on": False, "workqueue_idle_min": 240})
    assert r.json() == {"workqueue_on": False, "workqueue_idle_min": 240}
    assert client.post("/api/workqueue/settings", json={"workqueue_idle_min": 1}).json() == {"workqueue_on": False, "workqueue_idle_min": 1}


def test_registered_in_the_tick_and_the_app():
    import automations
    import jobs
    import server
    assert automations.job_workqueue in automations.JOBS[:2]
    assert "workqueue" in {m[0] for m in jobs.MARKED}
    assert "/api/workqueue" in {r.path for r in workqueue_api.router.routes} and server.workqueue_api is workqueue_api


def test_browsing_waits_while_a_queued_job_runs():
    import automations
    workqueue._busy.set()
    assert "queued job" in automations.corner_busy(now())


def test_a_job_approved_after_outside_content_still_runs_as_outside():
    made = agent._run_confirmed("queue_add", {"job": "sum up the page"}) if "queue_add" in agent.TOOLS else workqueue.tool_queue_add("sum up the page", _confirmed=True)
    assert workqueue.get(made["id"])["source"] == "other"


def test_a_given_title_is_used_and_kept_short():
    assert workqueue.add("long instructions", title="Apply to\nAnalyst  at Acme")["title"] == "Apply to Analyst at Acme"
    assert len(workqueue.add("x", title="t" * 300)["title"]) == 80
    assert workqueue.add("plain job")["title"] == "plain job"
