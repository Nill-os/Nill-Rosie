import sys
import types

import inbox
import pytest
import proposals


@pytest.fixture
def fake(monkeypatch):
    calls = []
    m = types.ModuleType("fake_once")
    m.behave = lambda pl: {"ok": True}

    def run(pl):
        calls.append(pl)
        return m.behave(pl)
    m.run = run
    monkeypatch.setitem(sys.modules, "fake_once", m)
    monkeypatch.setitem(proposals.ONCE, "fake", ("fake_once", "run"))
    return m, calls


def test_an_approved_action_runs_once(fake):
    m, calls = fake
    pid = proposals.add("fake", "Do it", {"id": 1})
    assert proposals.approve(pid)["result"] == {"ok": True}
    assert "error" in proposals.approve(pid)
    assert calls == [{"id": 1}]


def test_a_refused_action_waits_again(fake):
    m, calls = fake

    def refuse(pl):
        raise ValueError("Too early.")
    m.behave = refuse
    pid = proposals.add("fake", "Do it", {"id": 1})
    assert proposals.approve(pid) == {"error": "Too early."}
    assert proposals.get(pid)["status"] == "pending"


def test_an_action_that_breaks_partway_never_runs_twice(fake):
    m, calls = fake

    def crash(pl):
        raise RuntimeError("lost the line")
    m.behave = crash
    pid = proposals.add("fake", "Do it", {"id": 1})
    assert "won't run again" in proposals.approve(pid)["error"]
    assert proposals.get(pid)["status"] == "failed"
    assert "error" in proposals.approve(pid)
    assert len(calls) == 1
    assert any(i["title"].startswith("Check this") for i in inbox.list_items())


def test_declined_history_never_hides_a_new_request(fake):
    for n in range(8):
        proposals.dismiss(proposals.add("fake", f"No {n}", {"id": n}))
    assert proposals.add("fake", "Still shown", {"id": 99})
