import os
import re
import subprocess

import pc_tools

SKIP = ("_NET_WM_WINDOW_TYPE_DESKTOP", "_NET_WM_WINDOW_TYPE_DOCK")
MAX_WINDOWS = 60


def _xprop(env, *args):
    return subprocess.run(["xprop", *args], capture_output=True, text=True, errors="replace", timeout=5, env=env)


def _strings(line):
    return [re.sub(r"\\(.)", r"\1", s) for s in re.findall(r'"((?:[^"\\]|\\.)*)"', line)]


def tool():
    try:
        env = {**os.environ, **pc_tools.gui_env()}
        r = _xprop(env, "-root", "_NET_CLIENT_LIST", "_NET_ACTIVE_WINDOW")
    except (OSError, subprocess.TimeoutExpired):
        return {"error": "The desktop did not answer, so the open windows are unknown."}
    lines = dict(x.split("(", 1) for x in r.stdout.splitlines() if "(" in x)
    if r.returncode or "#" not in lines.get("_NET_CLIENT_LIST", ""):
        return {"error": "The desktop did not answer, so the open windows are unknown."}
    active = re.findall(r"0x[0-9a-f]+", lines.get("_NET_ACTIVE_WINDOW", ""))
    out = []
    for wid in re.findall(r"0x[0-9a-f]+", lines["_NET_CLIENT_LIST"])[:MAX_WINDOWS]:
        try:
            p = _xprop(env, "-id", wid, "_NET_WM_NAME", "WM_NAME", "WM_CLASS", "_NET_WM_WINDOW_TYPE", "_NET_WM_STATE")
        except (OSError, subprocess.TimeoutExpired):
            continue
        if p.returncode or any(s in p.stdout for s in SKIP):
            continue
        found = {x.split("(", 1)[0]: _strings(x) for x in p.stdout.splitlines() if "(" in x}
        title = (found.get("_NET_WM_NAME") or found.get("WM_NAME") or [""])[0]
        out.append({"app": (found.get("WM_CLASS") or ["unknown"])[-1][:60], "title": title[:160],
                    "minimized": "_NET_WM_STATE_HIDDEN" in p.stdout, "in_front": wid in active})
    return {"count": len(out), "windows": out}
