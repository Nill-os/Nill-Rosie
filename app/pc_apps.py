import asyncio
import base64
import json
import logging
import os
import re
import threading
import time
from pathlib import Path

HOME = Path.home()
EXTRA = Path(__file__).resolve().parent.parent / "data" / "pc_apps.json"
SHOTS = HOME / ".cache" / "rosie-apps"
WORK = HOME / "Documents"
FLATPAKS = (HOME / ".local/share/flatpak/app", Path("/var/lib/flatpak/app"))
PREFIX = "ai.storyteller."
CRAFT = {"wordcraft": "Word documents (docx, pdf, odt)", "gridcraft": "spreadsheets", "deckcraft": "slide decks (pptx)", "pdfcraft": "edit, fill, sign, OCR and merge PDFs",
         "photocraft": "photo editing", "vectorcraft": "vector drawings (svg)", "designcraft": "page layout and print design", "figcraft": "app and web interface design",
         "soundcraft": "audio editing and mixing", "texturecraft": "3D textures", "cadcraft": "2D and 3D CAD drawings", "filmcraft": "video editing",
         "effectcraft": "motion graphics and video effects", "anicraft": "animation", "lightcraft": "photo library and raw development", "materialcraft": "3D materials"}
SANDBOX_ONLY = {"gridcraft", "lightcraft", "filmcraft"}
CLOSED = [f"--nofilesystem={p}" for p in ("host", "home", "/media", "/run/media", "/mnt")]
PRINT = re.compile(r"print(?!er|_read|_color)", re.I)
PRINT_STEP = re.compile(r'"(?:id|command|tool|name)":\s*"[^"]*print(?!er|_read|_color)', re.I)
DESKTOP = HOME / ".local/bin/computer-use-linux"
START_S, CALL_S, IDLE_S, GRANT_S = 45, 300, 1200, 900
SHOTS_DAYS = 3
LIST_MAX = 60
_grants: dict = {}
_live: dict = {}
_lock = threading.Lock()
_loop = None


def servers() -> dict:
    out = {}
    if DESKTOP.exists():
        out["desktop"] = {"command": str(DESKTOP), "args": ["mcp"], "ask": "session", "about": "see and control the owner's screen: windows, clicks, typing"}
    for name, about in CRAFT.items():
        if any((d / (PREFIX + name)).exists() for d in FLATPAKS):
            out[name] = {"command": "flatpak", "ask": "print", "about": about,
                         "args": ["run", *CLOSED, f"--filesystem={WORK}", f"--command={name}-cli", PREFIX + name, "mcp"]
                         + ([] if name in SANDBOX_ONLY else ["--automation-read-root", str(WORK), "--automation-write-root", str(WORK)])}
    try:
        extra = json.loads(EXTRA.read_text())
    except (OSError, ValueError):
        extra = {}
    for name, s in extra.items() if isinstance(extra, dict) else []:
        if isinstance(s, dict) and (s.get("url") or s.get("command")):
            out[str(name)] = s
    return out


def _env() -> dict:
    import pc_tools
    path = os.environ.get("PATH", "")
    mine = str(HOME / ".local" / "bin")
    return {**pc_tools.gui_env(), "PATH": path if mine in path.split(os.pathsep) else mine + os.pathsep + path}


def _transport(s: dict):
    if s.get("url"):
        from mcp.client.streamable_http import streamable_http_client
        if not s.get("token_file"):
            return streamable_http_client(s["url"])
        from mcp.shared._httpx_utils import create_mcp_http_client
        token = Path(s["token_file"]).expanduser().read_text(encoding="utf-8").strip()
        return streamable_http_client(s["url"], http_client=create_mcp_http_client(headers={"Authorization": "Bearer " + token}))
    from mcp.client.stdio import StdioServerParameters, stdio_client
    return stdio_client(StdioServerParameters(command=s["command"], args=list(s.get("args") or []), env=_env()))


async def _serve(name: str, s: dict, q: asyncio.Queue, ready: asyncio.Future):
    from mcp.client.session import ClientSession
    waiting = None
    try:
        async with _transport(s) as streams, ClientSession(streams[0], streams[1]) as session:
            await asyncio.wait_for(session.initialize(), START_S)
            tools = (await asyncio.wait_for(session.list_tools(), START_S)).tools
            ready.set_result({t.name: t for t in tools})
            while True:
                waiting = None
                tool, args, waiting = await asyncio.wait_for(q.get(), IDLE_S)
                try:
                    res = await asyncio.wait_for(session.call_tool(tool, args), CALL_S)
                    if not waiting.done():
                        waiting.set_result(res)
                except TimeoutError:
                    raise RuntimeError(f"no answer in {CALL_S} seconds, so it was closed") from None
    except TimeoutError:
        if not ready.done():
            ready.set_exception(RuntimeError("it did not start in time"))
    except BaseException as e:
        while isinstance(e, BaseExceptionGroup) and e.exceptions:
            e = e.exceptions[0]
        err = RuntimeError(str(e)[:300] or type(e).__name__)
        for f in (ready, waiting):
            if f is not None and not f.done():
                f.set_exception(err)
        if isinstance(e, asyncio.CancelledError):
            raise
    finally:
        if (_live.get(name) or {}).get("q") is q:
            _live.pop(name, None)
        while not q.empty():
            f = q.get_nowait()[2]
            if not f.done():
                f.set_exception(RuntimeError("it closed"))


async def _open(name: str, s: dict) -> dict:
    live = _live.get(name)
    if live is None:
        q, ready = asyncio.Queue(), asyncio.get_running_loop().create_future()
        live = _live[name] = {"q": q, "ready": ready}
        live["task"] = asyncio.create_task(_serve(name, s, q, ready))
    live["tools"] = await asyncio.shield(live["ready"])
    return live


async def _call(name: str, s: dict, tool: str, args: dict):
    live = await _open(name, s)
    done = asyncio.get_running_loop().create_future()
    live["q"].put_nowait((tool, args, done))
    return await done


def _run(coro, timeout):
    global _loop
    with _lock:
        if _loop is None:
            _loop = asyncio.new_event_loop()
            threading.Thread(target=_loop.run_forever, daemon=True, name="pc-apps").start()
    f = asyncio.run_coroutine_threadsafe(coro, _loop)
    try:
        return f.result(timeout)
    except TimeoutError:
        f.cancel()
        raise RuntimeError("it took too long to answer") from None


def _tools(name: str, s: dict) -> dict:
    return _run(_open(name, s), START_S * 2 + 10)["tools"]


def _reads(tool) -> bool:
    return bool(getattr(tool.annotations, "read_only_hint", None)) if tool.annotations else False


def needs_yes(s: dict, tool, args: dict) -> str:
    ask = str(s.get("ask") or "changes")
    if ask == "none":
        return ""
    if ask == "session":
        return "" if _reads(tool) or tool.name == "screenshot" else "session"
    if ask == "print":
        return "once" if PRINT.search(tool.name) or PRINT_STEP.search(json.dumps(args)) else ""
    if ask == "changes":
        return "" if _reads(tool) else "once"
    return "once" if re.search(ask, tool.name) else ""


def _here(v):
    if isinstance(v, str):
        return str(HOME) + v[len("/host/home"):] if v == "/host/home" or v.startswith("/host/home/") else v
    if isinstance(v, list):
        return [_here(x) for x in v]
    return {k: _here(x) for k, x in v.items()} if isinstance(v, dict) else v


def _save(data: str, mime: str) -> str:
    SHOTS.mkdir(parents=True, exist_ok=True)
    SHOTS.chmod(0o700)
    for f in SHOTS.iterdir():
        if f.stat().st_mtime < time.time() - SHOTS_DAYS * 86400:
            f.unlink(missing_ok=True)
    p = SHOTS / f"{time.time_ns()}.{'jpg' if 'jpeg' in mime else 'png'}"
    p.write_bytes(base64.b64decode(data))
    return "/host/home/" + str(p.relative_to(HOME))


def _result(res) -> dict:
    text, pictures = [], []
    for c in res.content or []:
        if getattr(c, "type", "") == "image":
            pictures.append(_save(c.data, c.mime_type or ""))
        elif getattr(c, "text", None) is not None:
            text.append(c.text)
    out = {"error" if res.is_error else "result": "\n".join(text) or ("It failed without saying why." if res.is_error else "Done.")}
    if pictures:
        out["pictures"] = pictures
        out["note"] = "Look at a picture with your vision tool (vision_load) before you describe it."
    return out


def _find(app: str):
    all_ = servers()
    name = str(app or "").strip().lower()
    return (name, all_[name]) if name in all_ else (None, all_)


def app_tools(app: str = "", find: str = "") -> dict:
    name, s = _find(app)
    if not app:
        return {"apps": {k: v.get("about", "") for k, v in s.items()}, "next": "Call app_tools with an app name to see its tools."}
    if not name:
        return {"error": f"There is no app '{app}'. Apps: {', '.join(s)}."}
    try:
        tools = _tools(name, s)
    except Exception as e:
        return {"error": f"{name} didn't start: {e}"}
    find = str(find or "").strip()
    if find in tools:
        t = tools[find]
        return {"app": name, "tool": t.name, "about": t.description or "", "arguments": t.input_schema}
    words = find.lower().split()
    hits = [t for t in tools.values() if all(w in (t.name + " " + (t.description or "")).lower() for w in words)]
    out = {"app": name, "tools": {t.name: " ".join((t.description or "").split())[:110] for t in hits[:LIST_MAX]},
           "next": "Call app_tools with find = one exact tool name to see its arguments, then app_use."}
    if len(hits) > LIST_MAX:
        out["more"] = f"{len(hits) - LIST_MAX} more tools: narrow it with find."
    if name in CRAFT:
        out["files"] = f"It only opens and saves files under {WORK}. Copy a file there first."
    return out


def app_use(app: str, tool: str, args=None) -> dict:
    name, s = _find(app)
    if not name:
        return {"error": f"There is no app '{app}'. Apps: {', '.join(s)}."}
    if isinstance(args, str):
        try:
            args = json.loads(args or "{}")
        except ValueError:
            return {"error": "args must be a JSON object"}
    if not isinstance(args or {}, dict):
        return {"error": "args must be a JSON object"}
    args = _here(args or {})
    try:
        tools = _tools(name, s)
        if tool not in tools:
            return {"error": f"{name} has no tool '{tool}'. Use app_tools to see them."}
        need = needs_yes(s, tools[tool], args)
        if need and not (need == "session" and _grants.get(name, 0) > time.time()):
            return _ask(name, tool, args, need)
        return _result(_run(_call(name, s, tool, args), CALL_S + START_S * 2))
    except Exception as e:
        return {"error": f"{name}: {e}"}


def _ask(name: str, tool: str, args: dict, need: str) -> dict:
    import proposals
    detail = f"{tool} {json.dumps(args, ensure_ascii=False)}"
    if len(detail) > 380 and need == "once":
        return {"error": "That is too long for the owner to check. Split it into smaller calls."}
    payload = {"app": name, "need": need} if need == "session" else {"app": name, "need": need, "tool": tool, "args": args}
    title = f"Let Agent Zero control {name} for {GRANT_S // 60} minutes?" if need == "session" else f"Let Agent Zero do this in {name}?"
    if not any(p["kind"] == "app_use" and p["payload"] == payload for p in proposals.list_("pending")):
        proposals.add("app_use", title, payload, detail=("First step: " if need == "session" else "") + detail[:380], source="agent-zero")
    after = "Once they say yes, call this again." if need == "session" else "It runs when they say yes, and the result goes to their Inbox."
    return {"status": "waiting_for_owner", "message": f"NOT done yet. It needs the owner's Yes in Rosie's Inbox. Tell them that in one sentence. {after}"}


def approve(payload: dict) -> dict:
    name, s = _find(payload.get("app"))
    if not name:
        raise ValueError("That app isn't here anymore.")
    if payload.get("need") == "session":
        _grants[name] = time.time() + GRANT_S
        return {"allowed": name, "minutes": GRANT_S // 60}

    def work():
        import inbox
        try:
            out = _result(_run(_call(name, s, payload["tool"], payload.get("args") or {}), CALL_S + START_S * 2))
        except Exception as e:
            logging.warning("pc_apps: %s", type(e).__name__)
            out = {"error": str(e)}
        inbox.add("system", f"{name}: {payload['tool']} {'failed' if 'error' in out else 'finished'}", str(out.get("error") or out.get("result"))[:600], "#/inbox")
    threading.Thread(target=work, daemon=True).start()
    return {"started": payload["tool"]}
