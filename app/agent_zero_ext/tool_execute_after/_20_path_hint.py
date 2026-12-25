import asyncio
import glob
import os
import re

from helpers.extension import Extension

MISSING = re.compile(r"No such file or directory|FileNotFoundError|does not exist|File not found|cannot find the path", re.I)
PATH = re.compile(r"(?<![\w/:.])(/(?:host/home|a0/usr/workdir)(?:/[^\s`'\"<>|*?,;:()\[\]{}\\]+)+)")
SKIP = {".git", "node_modules", "__pycache__", ".venv", "venv", "target", ".cache"}
MAX_DIRS, MAX_HITS, DEPTH = 400, 4, 4
NO_MATCH = re.compile(r"error patching (/[^\n]+?): .*?(?:not found|matches|matched|multiple)", re.I)
NO_MODULE = re.compile(r"No module named '([A-Za-z0-9_]+)")
TOOLS_PYTHON = "/a0/usr/tools-env/venv/bin/python"
SHOW_CHARS, WHOLE_BYTES, AROUND = 6000, 400_000, 6


def paths(text: str) -> list[str]:
    return list(dict.fromkeys(p.rstrip(".") for p in PATH.findall(text or "")))


def exists(p: str) -> bool:
    try:
        return os.path.lexists(p)
    except (OSError, ValueError):
        return False


def nearby(missing: str) -> list[str]:
    name, top = os.path.basename(missing), os.path.dirname(missing)
    while top not in ("/", "") and not os.path.isdir(top):
        top = os.path.dirname(top)
    if top in ("/", "/host", "/host/home", "/a0", "/a0/usr"):
        return []
    hits, seen, level = [], 0, [top]
    for _ in range(DEPTH):
        below = []
        for folder in level:
            seen += 1
            if seen > MAX_DIRS:
                return hits
            try:
                with os.scandir(folder) as entries:
                    for e in sorted(entries, key=lambda e: e.name):
                        if e.name == name:
                            hits.append(e.path)
                            if len(hits) >= MAX_HITS:
                                return hits
                        elif e.is_dir(follow_symlinks=False) and e.name not in SKIP:
                            below.append(e.path)
            except OSError:
                continue
        level = below
    return hits


def hint(output: str, args: str, request: str) -> str:
    if not MISSING.search(output or ""):
        return ""
    gone = [p for p in paths(args + "\n" + output) if not exists(p)][:3]
    if not gone:
        return ""
    named = [p for p in paths(request) if exists(p) and p not in args][:3]
    found = [h for g in gone for h in nearby(g)][:MAX_HITS]
    if not named and not found:
        return ""
    out = ["[Path check] This path does not exist: " + ", ".join(gone) + ". Do not try it again."]
    if named:
        out.append("The request names: " + ", ".join(named) + ". Copy it exactly.")
    if found:
        out.append("Files with that name: " + ", ".join(dict.fromkeys(found)) + ".")
    return "\n\n" + " ".join(out)


def current_text(output: str, old_text: str) -> str:
    m = NO_MATCH.match((output or "").strip())
    if not m or not os.path.isfile(m.group(1)) or os.path.getsize(m.group(1)) > WHOLE_BYTES:
        return ""
    with open(m.group(1), encoding="utf-8", errors="replace") as f:
        text = f.read()
    if "\0" in text or not text.strip():
        return ""
    lines = text.split("\n")
    start = 0
    if len(text) > SHOW_CHARS:
        want = set(re.findall(r"\w{3,}", old_text or ""))
        best = max(range(len(lines)), key=lambda i: len(want & set(re.findall(r"\w{3,}", lines[i]))))
        start = max(0, best - AROUND)
        lines = lines[start:best + AROUND + 1]
    shown = "\n".join(f"{start + n + 1}: {l}" for n, l in enumerate(lines))[:SHOW_CHARS]
    return ("\n\n[Edit check] Nothing was changed. This is the file's real text now, with line numbers. Copy old_text from it without the "
            f"line number, and don't guess:\n{shown}")


def other_python(output: str, args: str, python: str = TOOLS_PYTHON) -> str:
    names = list(dict.fromkeys(NO_MODULE.findall(output or "")))[:3]
    if not names or python in args.split("ModuleNotFoundError")[0] and "python3" not in args.replace(python, ""):
        return ""
    libs = glob.glob(os.path.join(os.path.dirname(os.path.dirname(python)), "lib", "python*", "site-packages"))
    have = [n for n in names if any(os.path.exists(os.path.join(d, n)) or os.path.exists(os.path.join(d, n + ".py")) for d in libs)]
    if not have:
        return ""
    return (f"\n\n[Python check] {', '.join(have)} is installed, but only for this Python: {python}\n"
            "Run the same script again with that full path in place of python or python3. Don't install it and don't give up.")


class PathHint(Extension):
    async def execute(self, response=None, tool_name="", **kwargs):
        try:
            text = getattr(response, "message", None)
            if not isinstance(text, str) or not text or not self.agent:
                return
            logs = self.agent.context.log.logs
            request = next((str(i.content or "") for i in reversed(logs) if i.type == "user"), "")
            tool = getattr(self.agent.loop_data, "current_tool", None)
            args = str(getattr(tool, "args", "") or "")
            given = getattr(tool, "args", None)
            old = str(given.get("old_text") or "") if isinstance(given, dict) else ""
            more = await asyncio.to_thread(hint, text, args, request) or await asyncio.to_thread(current_text, text, old) or await asyncio.to_thread(other_python, text, args)
            response.message = text + more
        except Exception as e:
            print(f"path hint skipped: {type(e).__name__}: {e}")
