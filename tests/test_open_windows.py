import subprocess

import agent
import open_windows
import pytest


@pytest.fixture(autouse=True)
def desktop(monkeypatch):
    monkeypatch.setattr(open_windows.pc_tools, "gui_env", lambda: {"DISPLAY": ":7", "XAUTHORITY": "/x/auth"})


ROOT = "_NET_CLIENT_LIST(WINDOW): window id # 0x1, 0x2, 0x3, 0x4\n_NET_ACTIVE_WINDOW(WINDOW): window id # 0x2\n"
WINS = {
    "0x1": '_NET_WM_NAME(UTF8_STRING) = "Desktop"\nWM_CLASS(STRING) = "ding", "Ding"\n_NET_WM_WINDOW_TYPE(ATOM) = _NET_WM_WINDOW_TYPE_DESKTOP\n',
    "0x2": '_NET_WM_NAME(UTF8_STRING) = "A \\"quoted\\" page (1)"\nWM_CLASS(STRING) = "browser", "Browser"\n_NET_WM_WINDOW_TYPE(ATOM) = _NET_WM_WINDOW_TYPE_NORMAL\n',
    "0x3": '_NET_WM_NAME:  not found.\nWM_NAME(STRING) = "Notes"\nWM_CLASS(STRING) = "notes", "Notes"\n_NET_WM_STATE(ATOM) = _NET_WM_STATE_HIDDEN\n',
}


def fake(args, **k):
    if args[1] == "-root":
        return subprocess.CompletedProcess(args, 0, ROOT, "")
    out = WINS.get(args[2])
    return subprocess.CompletedProcess(args, 0 if out else 1, out or "", "")


def test_it_counts_real_windows_only(monkeypatch):
    monkeypatch.setattr(open_windows.subprocess, "run", fake)
    r = open_windows.tool()
    assert r["count"] == 2
    assert r["windows"][0] == {"app": "Browser", "title": 'A "quoted" page (1)', "minimized": False, "in_front": True}
    assert r["windows"][1] == {"app": "Notes", "title": "Notes", "minimized": True, "in_front": False}


def test_no_desktop_is_an_error_not_zero(monkeypatch):
    monkeypatch.setattr(open_windows.subprocess, "run", lambda a, **k: subprocess.CompletedProcess(a, 1, "", "unable to open display"))
    assert "error" in open_windows.tool() and "count" not in open_windows.tool()

    def gone(*a, **k):
        raise FileNotFoundError("xprop")
    monkeypatch.setattr(open_windows.subprocess, "run", gone)
    assert "error" in open_windows.tool()


def test_an_empty_desktop_is_zero(monkeypatch):
    monkeypatch.setattr(open_windows.subprocess, "run", lambda a, **k: subprocess.CompletedProcess(a, 0, "_NET_CLIENT_LIST(WINDOW): window id # \n", ""))
    assert open_windows.tool() == {"count": 0, "windows": []}


def test_titles_are_outside_text_and_looking_needs_no_yes():
    import a0_mcp
    assert agent.is_untrusted("open_windows", {})
    assert "open_windows" not in a0_mcp.RISKY


def test_it_uses_the_desktop_settings_a_service_does_not_have(monkeypatch):
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("XAUTHORITY", raising=False)
    seen = []

    def run(args, **k):
        seen.append((k["env"].get("DISPLAY"), k["env"].get("XAUTHORITY")))
        return fake(args)
    monkeypatch.setattr(open_windows.subprocess, "run", run)
    assert open_windows.tool()["count"] == 2
    assert set(seen) == {(":7", "/x/auth")}
