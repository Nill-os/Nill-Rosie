import os
import time
import types

import pytest

import pc_apps
import proposals


def tool(name, read_only=None):
    ann = None if read_only is None else types.SimpleNamespace(read_only_hint=read_only)
    return types.SimpleNamespace(name=name, description=f"{name} things", input_schema={"type": "object"}, annotations=ann)


@pytest.fixture(autouse=True)
def fake(monkeypatch, tmp_path):
    monkeypatch.setattr(proposals, "DB", tmp_path / "p.db", raising=False)
    monkeypatch.setattr(pc_apps, "servers", lambda: {
        "desktop": {"command": "x", "ask": "session", "about": "screen"},
        "wordcraft": {"command": "x", "ask": "print", "about": "docs"},
        "radio": {"url": "http://127.0.0.1:1/mcp", "about": "radio"}})
    monkeypatch.setattr(pc_apps, "_tools", lambda n, s: {t.name: t for t in (tool("look", True), tool("click", False), tool("doc_print"), tool("screenshot"))})
    calls = []

    async def call(name, s, t, args):
        calls.append((name, t, args))
        return types.SimpleNamespace(content=[types.SimpleNamespace(type="text", text="ok")], is_error=False)
    monkeypatch.setattr(pc_apps, "_call", call)
    pc_apps._grants.clear()
    asked = []
    monkeypatch.setattr(proposals, "add", lambda kind, title, payload, **k: asked.append((kind, title, payload)) or 1)
    monkeypatch.setattr(proposals, "list_", lambda status="pending": [])
    return types.SimpleNamespace(calls=calls, asked=asked)


def test_lists_apps_then_tools_then_arguments():
    assert set(pc_apps.app_tools()["apps"]) == {"desktop", "wordcraft", "radio"}
    assert "click" in pc_apps.app_tools("desktop")["tools"]
    assert pc_apps.app_tools("desktop", "click")["arguments"] == {"type": "object"}
    assert "error" in pc_apps.app_tools("nope")


def test_screen_control_waits_for_yes_then_works_for_a_while(fake):
    assert pc_apps.app_use("desktop", "look")["result"] == "ok"
    assert pc_apps.app_use("desktop", "click", {"x": 1})["status"] == "waiting_for_owner"
    assert [c[1] for c in fake.calls] == ["look"]
    pc_apps.approve(fake.asked[0][2])
    assert pc_apps.app_use("desktop", "click", {"x": 1})["result"] == "ok"
    pc_apps._grants["desktop"] = time.time() - 1
    assert pc_apps.app_use("desktop", "click", {"x": 1})["status"] == "waiting_for_owner"


def test_changes_in_unknown_servers_wait_each_time(fake):
    assert pc_apps.app_use("radio", "click")["status"] == "waiting_for_owner"
    assert pc_apps.app_use("radio", "look")["result"] == "ok"
    assert fake.asked[0][2]["tool"] == "click"


def test_craft_apps_are_free_except_printing(fake):
    assert pc_apps.app_use("wordcraft", "click")["result"] == "ok"
    assert pc_apps.app_use("wordcraft", "doc_print")["status"] == "waiting_for_owner"
    assert pc_apps.app_use("wordcraft", "click", {"steps": [{"id": "file.print"}]})["status"] == "waiting_for_owner"
    assert pc_apps.app_use("wordcraft", "click", {"text": "print this"})["result"] == "ok"


def test_container_paths_become_pc_paths(fake):
    pc_apps.app_use("wordcraft", "look", '{"path": "/host/home/Documents/a.docx"}')
    assert fake.calls[0][2]["path"] == str(pc_apps.HOME / "Documents/a.docx")


def test_bad_arguments_and_unknown_tools_are_refused(fake):
    assert "error" in pc_apps.app_use("wordcraft", "look", "[1]")
    assert "error" in pc_apps.app_use("wordcraft", "nope")
    assert not fake.calls


def test_a_token_file_reaches_the_server_as_a_header(tmp_path, monkeypatch):
    import mcp.client.streamable_http as http
    seen = {}
    monkeypatch.setattr(http, "streamable_http_client", lambda url, http_client=None: seen.update(url=url, client=http_client))
    (tmp_path / "token").write_text("abc\n")
    pc_apps._transport({"url": "http://127.0.0.1:1/mcp", "token_file": str(tmp_path / "token")})
    assert seen["client"].headers["Authorization"] == "Bearer abc"
    pc_apps._transport({"url": "http://127.0.0.1:1/mcp"})
    assert seen["client"] is None


def test_apps_find_programs_in_the_owners_bin_folder(monkeypatch):
    import pc_tools
    monkeypatch.setattr(pc_tools, "gui_env", lambda: {"DISPLAY": ":7"})
    mine = str(pc_apps.HOME / ".local" / "bin")
    monkeypatch.setenv("PATH", "/usr/bin")
    assert pc_apps._env() == {"DISPLAY": ":7", "PATH": mine + os.pathsep + "/usr/bin"}
    monkeypatch.setenv("PATH", mine)
    assert pc_apps._env()["PATH"] == mine
