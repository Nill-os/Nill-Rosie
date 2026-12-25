import json
import subprocess
import time
from pathlib import Path

import httpx
import pytest

import a0
import a0_mcp
import agentboard
import board_link
import claude_plan
import config
import local_only
import peer_tasks
import proposals
import selfdev
import terminals

APP = Path(a0.__file__).parent


@pytest.fixture
def no_way_out(monkeypatch):
    def stop(*a, **k):
        pytest.fail(f"tried to start or contact something: {str(a)[:200]}")
    config.save({**config.load(), "claude_planning": True, "groq_api_key": "SECRETGROQ", "gemini_api_key": "SECRETGEM"})
    monkeypatch.setenv("GROQ_API_KEY", "SECRETGROQ")
    monkeypatch.setenv("GEMINI_API_KEY", "SECRETGEM")
    monkeypatch.setattr(subprocess, "Popen", stop)
    monkeypatch.setattr(subprocess, "run", stop)
    monkeypatch.setattr(httpx, "post", stop)
    monkeypatch.setattr(httpx, "get", stop)
    monkeypatch.setattr(claude_plan, "context", lambda *a, **k: "Now")
    monkeypatch.setattr(claude_plan, "team_notes", lambda qs: ["note"])


def test_local_only_is_the_default():
    assert config.DEFAULTS["local_only"] is True and local_only.on()


def test_no_outside_ai_is_asked_even_with_keys_and_the_old_switch_on(no_way_out, monkeypatch):
    asked = []

    def local(system, user, schema=None):
        asked.append(system)
        return {"ok": True, "problems": [], "fix": "", "text": "t", "path": "", "answers": []} if schema else "1. Do it."
    monkeypatch.setattr(claude_plan, "_local", local)
    assert not claude_plan.enabled() and not claude_plan.can_ask() and not claude_plan.available()
    assert claude_plan.ask("x") is None
    assert a0_mcp.plan({"request": "fix the build"})["by"] == "rosie"
    assert a0_mcp.solve({"request": "fix the build"})["by"] == "rosie"
    assert a0_mcp.check({"request": "q", "answer": "a", "evidence": "e"})["by"] == "rosie"
    assert a0_mcp.write({"request": "write it"})["by"] == "rosie"
    assert claude_plan.tool_plan("plan my week")["by"] == "rosie"
    claude_plan.tool_ask_team("What is the address?")
    claude_plan.model_check_job(time.time(), config.load())
    assert len(asked) >= 5
    with pytest.raises(OSError):
        claude_plan._run(["claude", "-p"], "x", 5)


@pytest.mark.parametrize("command", ["claude", "claude -p hi", "/home/x/.local/bin/claude --resume", "cd ~/a && codex", "nohup gemini -p x",
                                     "bash -c 'claude -p hi'", "FOO=1 opencode run", "timeout 60 claude -p x", "npx codex"])
def test_commands_that_start_an_outside_ai_are_refused(command):
    assert local_only.refuses(command) == local_only.WHY


@pytest.mark.parametrize("command", ["ls ~/.claude", "grep -r claude app", "qc -i 'fix it'", "cat claude.md", "git log --grep=codex", "echo gemini"])
def test_other_commands_are_left_alone(command):
    assert local_only.refuses(command) == ""


def test_the_switch_off_allows_them(outside_ai):
    assert local_only.refuses("claude -p hi") == ""


def test_only_the_local_coding_agent_can_be_launched(no_way_out):
    assert list(terminals.templates()) == [local_only.LOCAL_AGENT]
    assert terminals.templates()[local_only.LOCAL_AGENT].startswith("qc ")


@pytest.fixture
def a0_answers(monkeypatch):
    seen = []
    monkeypatch.setattr(a0, "chat", lambda history, text, **k: (seen.append((text, k)) or a0_answers.reply, a0_answers.pending, []))
    monkeypatch.setattr(peer_tasks, "_kick", lambda: peer_tasks._loop())
    a0_answers.reply, a0_answers.pending = "The answer is 42.", []
    return seen


def waiting(kind):
    return [p for p in proposals.list_("pending") if p["kind"] == kind]


def outbound():
    return [p for p in agentboard.recent(50) if board_link.outgoing(p)]


def test_a_linked_pcs_task_waits_for_the_owner_even_from_an_allowed_pc_and_nothing_goes_back_alone(no_way_out, a0_answers):
    config.save({**config.load(), "board_link_trust": ["office"]})
    assert peer_tasks.received("office", "claude-1", 5, "work out the answer") == "ask"
    with pytest.raises(ValueError):
        peer_tasks.start("office", "claude-1", 5, "work out the answer", "trusted")
    assert a0_answers == []
    assert proposals.approve(waiting("peer_task")[0]["id"])["status"] == "approved"
    assert "work out the answer" in a0_answers[0][0] and a0_answers[0][1]["untrusted"] is True
    assert "42" in peer_tasks.output(peer_tasks.listing()[0]["id"]) and outbound() == []
    offer = waiting("peer_message")[0]
    assert offer["detail"] == offer["payload"]["text"] == "The answer is 42."
    assert proposals.approve(offer["id"])["status"] == "approved"
    assert [(p["to_agent"], p["text"]) for p in outbound()] == [("claude-1@office", "The answer is 42.")]


def test_a_result_with_a_secret_or_an_open_step_is_never_offered(no_way_out, a0_answers, monkeypatch):
    globals()["a0_answers"].reply = "token ghp_" + "a" * 36
    peer_tasks.start("office", "claude-1", 6, "x", "approved")
    import actions
    dropped = []
    monkeypatch.setattr(actions, "cancel", dropped.append)
    globals()["a0_answers"].reply, globals()["a0_answers"].pending = "Almost", [{"token": "t1", "summary": "Delete a file"}]
    peer_tasks.start("office", "claude-1", 7, "y", "approved")
    assert waiting("peer_message") == [] and dropped == ["t1"]
    assert peer_tasks.listing()[0]["status"] == "failed" and "Delete a file" in peer_tasks.listing()[0]["summary"]


def test_a_github_result_is_posted_whole_and_only_after_the_owner_sends_it(no_way_out, a0_answers, monkeypatch):
    posted = []
    monkeypatch.setattr(peer_tasks, "_comment", lambda r, ok, out, strict=False: posted.append((r["issue"], out.strip())))
    globals()["a0_answers"].reply = "first\n\nsecond"
    peer_tasks.start("office", "github", 9, "part one\n\npart two", "approved", 9, "me/team")
    assert posted == []
    proposals.approve(waiting("peer_message")[0]["id"])
    assert posted == [(9, "first\n\nsecond")]


def test_the_brain_can_message_the_other_pc_only_through_the_owners_ok():
    assert agentboard.tool_post("hello there", "note", "claude@office")["status"] == "waiting_for_owner"
    assert outbound() == []
    assert "error" in agentboard.tool_post("key ghp_" + "a" * 36, "note", "claude@office")
    assert "error" in agentboard.tool_post("x" * 401, "note", "claude@office")
    assert "error" in agentboard.tool_post("hi", "note", "@office")
    assert len(waiting("peer_message")) == 1
    proposals.approve(waiting("peer_message")[0]["id"])
    assert [p["text"] for p in outbound()] == ["hello there"]


def test_what_agent_zero_is_told_fits_and_names_no_outside_ai():
    text = a0.include_text() + a0.tools_text() + a0.WORK_RULES
    assert "with_claude" not in text and "ask Claude" not in text and "Claude plans" not in text
    assert "[truncated" not in a0.include_text() and len(a0.WORK_RULES) < 7000


def test_autopilot_never_starts_claude(monkeypatch, tmp_path):
    import importlib.util
    spec = importlib.util.spec_from_file_location("autopilot_local", APP.parent / "ops" / "autopilot.py")
    ap = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ap)
    said = []
    monkeypatch.setattr(ap, "CHATS", tmp_path / "chats.db")
    monkeypatch.setattr(ap, "log", said.append)
    monkeypatch.setattr(ap, "sh", lambda *a, **k: pytest.fail("autopilot ran a command"))
    ap.run_audit({}, [], {})
    (tmp_path / "config.json").write_text('{"local_only": true}')
    ap.run_audit({}, [], {})
    assert len(said) == 2 and "local only" in said[0]


def test_the_check_log_keeps_no_chat_text(monkeypatch, tmp_path):
    monkeypatch.setattr(claude_plan, "VERIFY_LOG", tmp_path / "v.jsonl")
    monkeypatch.setattr(claude_plan, "_local", lambda *a: {"ok": True, "problems": [], "fix": ""})
    claude_plan.verify("my private question", "done", "")
    row = (tmp_path / "v.jsonl").read_text()
    assert "private question" not in row and json.loads(row)["by"] == "rosie"


def test_the_local_model_address_is_on_this_pc():
    import workflows
    assert httpx.URL(workflows.OLLAMA).host in ("127.0.0.1", "localhost")
