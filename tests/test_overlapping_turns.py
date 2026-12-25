import os
import threading
from types import SimpleNamespace

import pytest

import agent
import corner_graph
import phone


def _overlap(monkeypatch):
    seen = {}
    tainted_in, clean_done = threading.Event(), threading.Event()

    def tool(who):
        if who == "tainted":
            tainted_in.set()
            assert clean_done.wait(5)
        seen[who] = phone.forced()
        return {"status": "done"}

    monkeypatch.setitem(agent.TOOLS, "probe", (tool, "probe", {"who": ("string", "")}))
    monkeypatch.setattr(agent, "_held", lambda t, name, args: None)
    monkeypatch.setattr(agent, "_blocked_reason", lambda t, name, args: (None, args))
    monkeypatch.setattr(agent, "arg_feedback", lambda name, args: "")

    def turn(who, tainted):
        t = SimpleNamespace(tainted=tainted, msgs=[], tried=set(), pending=[], used=[], cut=False)
        try:
            agent._run_call(t, {"function": {"name": "probe", "arguments": {"who": who}}})
        except AttributeError:
            pass

    a = threading.Thread(target=turn, args=("tainted", True))
    a.start()
    assert tainted_in.wait(5)
    b = threading.Thread(target=turn, args=("clean", False))
    b.start()
    b.join(5)
    clean_done.set()
    a.join(5)
    return seen


def test_a_clean_turn_does_not_lift_the_ask_of_a_tainted_one(monkeypatch):
    assert _overlap(monkeypatch) == {"tainted": True, "clean": False}
    assert phone.forced() is False


def test_the_ask_is_restored_after_a_nested_call_and_an_error():
    with phone.asking(True):
        with phone.asking(False):
            assert phone.forced()
        with pytest.raises(ValueError):
            with phone.asking(False):
                raise ValueError
        assert phone.forced()
    assert not phone.forced()


def test_background_work_waits_only_while_the_companion_is_talking(tmp_path, monkeypatch):
    lease = tmp_path / "companion"
    monkeypatch.setenv("ROSIE_LLM_LEASE", str(lease))
    assert not corner_graph.llm_lease.active()
    lease.touch()
    monkeypatch.setattr(corner_graph.corner, "GPU_HOLD", "")
    assert "companion" in corner_graph.wait_reason()
    old = lease.stat().st_mtime - 91
    os.utime(lease, (old, old))
    assert not corner_graph.llm_lease.active()
