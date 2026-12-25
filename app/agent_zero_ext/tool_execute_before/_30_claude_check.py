# board #703 owner-claude-checks-results
import asyncio
import json
import os
import re
import time
import urllib.request
import zipfile

from helpers.errors import RepairableException
from helpers.extension import Extension

PLAN_AT, ESCALATE_AT, MAX_CHECKS = 3, 2, 5
TIMEOUT_S = 900  # board #703 why-timeout-claude-300s
EVIDENCE_CHARS, ITEM_CHARS, CODE_CHARS, REQUEST_CHARS = 9000, 1500, 600, 2000
SETTINGS = "/a0/usr/settings.json"
PC_TOOLS = {"run_command", "read_file", "write_file", "list_dir", "term_run", "term_read"}
PLAN_TOOLS = {"plan_task", "check_work", "solve_hard_part"}
PLANNED, CHECKS, ASKED = "rosie_planned", "rosie_checks", "rosie_asked_team"
SAME_RESULTS = 3
STUCK_MARK = "Calling it again won't change that"
NOT_RESULTS = {"user", "agent", "code_exe", "util", "response", "info", "hint", "progress", "input"}
REQUEST_WORDS = 8  # board #703 why-long-request-checked
WROTE = "rosie_wrote"
WORKDIR, JOBS = "/a0/usr/workdir/", "/a0/usr/workdir/jobs/"  # board #703 safety-replace-only-job-folders
TEXT_FILES = (".md", ".txt", ".csv", ".json", ".yaml", ".yml", ".html")
WORK_PATH = re.compile(r"/a0/usr/workdir/[\w./-]+")
MATERIAL_CHARS, FILE_CHARS = 40000, 20000
ERROR_LINE = re.compile(r"^[^\w\n]*(\w*(?:Error|Exception)\b.*|.*: (?:command not found|No such file or directory|Permission denied)|.*no CLI client connected.*)$", re.M)
NO_SUCH_TOOL = re.compile(r"^Tool (\S+) not found")
CODE_TOOLS = {"code_execution_tool", "code_execution_remote"}
LOCAL = "the local model on this PC"
RAN, MAX_RUN_NOTES = "rosie_told_to_run", 3
CODE_FILES = (".py", ".rs", ".js", ".mjs", ".ts", ".sh", ".go", ".c", ".cpp", ".java", ".kt", ".rb", ".sql", ".scad", ".ino", "platformio.ini")
PLAIN_TEXT = (".md", ".txt", ".csv", ".tsv", ".ini", ".yaml", ".yml")
UNMADE, MAX_UNMADE_NOTES = "rosie_told_to_make", 2
MAKE = re.compile(r"\b(?:save|create|make|write|export|generate|build|produce|put|store)\b", re.I)
FILE_NAME = re.compile(r"(?<![\w/.@-])([\w-][\w.-]*\.(?:step|stp|stl|3mf|glb|scad|dxf|xlsx|docx|pptx|pdf|csv|json|html|svg|png|jpg|md|txt|py|rs|sh|sql|wav|zip))\b", re.I)
NAMED_DIR = re.compile(r"(?<![\w/:.])(/(?:host/home|a0/usr/workdir)(?:/[^\s`'\"<>|*?,;:()\[\]]+)*)")
EDITS = ("patch", "write", "create", "replace", "append")
EDIT_FAILED = re.compile(r"^\s*error\b", re.I)
FILE_PATH = re.compile(r"(?<![\w/:.])(/(?:host/home|a0/usr/workdir)/[^\s`'\"<>|*?,;()\[\]]*?\.[A-Za-z0-9]{1,6})(?=[\s`'\"),;:.\]*]|$)")
MADE = re.compile(r"\b(?:created|saved|written|wrote|made|generated|stored|exported|built|is (?:now )?(?:at|in)|located)\b", re.I)
NOT_MADE = re.compile(r"\b(?:not|never|no such|missing|couldn't|could not|can't|cannot|didn't|failed|doesn't|would|will)\b", re.I)
OFFER = re.compile(r"(?:would you like me to|do you want me to|shall i|should i|let me know if you(?:'d| would) like me to)\b[^?.]*\b(?:check|look|run|find|search|open|list|count|get|read|use)\b", re.I)


CUT_ECHO = re.compile(r"^\s*(?:bash|python|node|\w+)> ?[^\n]*\.\.\.[ \t]*\n+")
MAX_FACT_FILES = 8
LOOKUP, LOOKED = "owner_lookup", "owner_lookup_asked"
NO_ACCESS = re.compile(r"\b(?:don'?t|do not|can'?t|cannot|can not|unable to)\b[^.\n]{0,40}\b(?:access|check|see|read|view)\b", re.I)
RUN_IT = re.compile(r"\byou (?:can|could|may|should|need to|will need to)\b[^.\n]{0,40}\b(?:run|use|check|open|type)\b", re.I)
QUIET = {"user", "agent", "util", "response", "info", "hint", "progress", "input", "warning", "error"}
PART_FILES = (".step", ".stp", ".stl")
PART_CODE = ("from build123d import Box, Cylinder, Pos, export_step, export_stl\n"
             "part = Box(60, 30, 8) - Cylinder(radius=2.5, height=8)\n"
             "export_step(part, 'FOLDER/plate.step'); export_stl(part, 'FOLDER/plate.stl')\n"
             "print(part.volume, part.bounding_box().size)")
PARTS = "rosie_part_facts"
SLIPS, MAX_SLIP_NOTES = "rosie_told_data_slips", 2
NAMED = "customer|client|user|worker|employee|member|person|product|item|supplier|vendor|category|store|project|account"
ID_ANSWER = re.compile(rf"\b({NAMED})(?:'s)?[\s_]+id\b[^\w\n]{{0,6}}(?:is|of)?[^\w\n]{{0,6}}\d+", re.I)
ASKS_ID = re.compile(r"\bids?\b", re.I)
WHICH_GROUP = re.compile(r"\b(?:which|what)\s+([a-z]+)\b[^.?!\n]*\b(?:most|least|highest|lowest|largest|smallest|biggest|best|worst|top|total)\b", re.I)
ONE_ROW = re.compile(r"\.(?:idxmax|idxmin|nlargest|nsmallest|sort_values)\(|\border\s+by\b[\s\S]*?\blimit\b", re.I)
READS_TABLE = re.compile(r"\bread_(?:csv|excel|sql|parquet|json)|\bselect\b[\s\S]*?\bfrom\b", re.I)
GROUPED = re.compile(r"\bgroup\s?by\b|\bvalue_counts\b|\bpivot|\bcounter\b|\bdefaultdict\b|\bcrosstab\b|\bresample\b", re.I)
STATUS = re.compile(r"\b(paid|unpaid|refunded|cancel?led|completed|pending|shipped|delivered|returned|overdue|approved|rejected|active|inactive|sold|unsold)\b", re.I)
NOT_CODE = re.compile(r"^\s*(?:#|--).*$|\s#[^'\"\n]*$|\bprint\(.*$", re.M)
ONE_THING = {"row", "line", "sale", "order", "entry", "file", "folder", "record", "payment", "transaction"}


def _rosie(route: str) -> tuple[str, str]:
    with open(SETTINGS) as f:
        servers = json.loads(json.load(f).get("mcp_servers") or "{}")
    rosie = servers["mcpServers"]["rosie"]
    return rosie["url"].rsplit("/mcp", 1)[0] + route, rosie["headers"]["Authorization"]


def _post(route: str, payload: dict) -> dict:
    url, auth = _rosie(route)
    req = urllib.request.Request(url, json.dumps(payload).encode(), {"Content-Type": "application/json", "Authorization": auth})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
        out = json.loads(r.read() or b"{}")
    return out if isinstance(out, dict) else {}


async def ask(route: str, payload: dict) -> dict:
    try:
        return await asyncio.to_thread(_post, route, payload)
    except Exception as e:
        return {"skip": f"Rosie could not be reached ({type(e).__name__})."}


def turn_items(logs) -> tuple[str, list]:
    for i in range(len(logs) - 1, -1, -1):
        if getattr(logs[i], "type", "") == "user":
            return str(getattr(logs[i], "content", "") or "")[-REQUEST_CHARS:], list(logs[i + 1:])
    return "", list(logs)


def _tool(item) -> str:
    kv = getattr(item, "kvps", None) or {}
    return str(kv.get("tool") or "") if isinstance(kv, dict) else ""


def is_task(items, steps: int, request: str = "") -> bool:
    words = len(request.rsplit("\n\n", 1)[-1].split())
    return (steps >= PLAN_AT - 1 or words >= REQUEST_WORDS
            or any(i.type == "code_exe" or (i.type == "mcp" and _tool(i) in PC_TOOLS) for i in items))


def _code(item) -> str:
    kv = getattr(item, "kvps", None) or {}
    code = str(kv.get("code") or "").strip() if isinstance(kv, dict) and item.type == "code_exe" else ""
    return f"$ {code[:CODE_CHARS]}\n" if code else ""


def _output(item) -> str:
    text = str(getattr(item, "content", "") or "")
    return CUT_ECHO.sub("", text, count=1) if _code(item) else text


def file_facts(text: str) -> str:
    lines = []
    for path in list(dict.fromkeys(FILE_PATH.findall(text)))[:MAX_FACT_FILES]:
        try:
            st = os.stat(path)
            lines.append(f"{path} exists, {st.st_size} bytes, last changed {max(0, int(time.time() - st.st_mtime))} seconds ago")
        except FileNotFoundError:
            lines.append(f"{path} does not exist")
        except OSError:
            continue
    return "[files on disk, read by the checking program just now]\n" + "\n".join(lines) if lines else ""


def evidence(items) -> str:
    parts = [f"[{i.type}] {getattr(i, 'heading', '') or ''}\n{_code(i)}{_output(i)[:ITEM_CHARS]}"
             for i in items if i.type == "code_exe" or i.type not in NOT_RESULTS]
    return "\n\n".join(parts)[-EVIDENCE_CHARS:]


def _called(item) -> str:
    c = str(getattr(item, "content", "") or "")
    m = re.search(r'"tool_name"\s*:\s*"([^"]+)"', c)
    name = m.group(1) if m else ""
    sub = re.search(r'"tool_args"\s*:\s*\{\s*"tool"\s*:\s*"([^"]+)"', c) if "." in name else None
    return f"{name}:{sub.group(1)}" if sub else name


def _key(name: str, tool_args) -> str:
    sub = tool_args.get("tool") if "." in name and isinstance(tool_args, dict) else ""
    return f"{name}:{sub}" if sub else name


def results(items) -> list[tuple[str, str]]:
    out, cur = [], ""
    for i in items:
        c = str(getattr(i, "content", "") or "").strip()
        if i.type == "agent":
            cur = _called(i)
        elif i.type == "code_exe":
            cur = ""
        elif cur and c and i.type not in NOT_RESULTS:
            if STUCK_MARK not in c:
                out.append((cur, c[-300:] if i.type == "warning" else c[:300]))
            cur = ""
    return out


def code_error(text: str) -> str:
    found = ERROR_LINE.findall(text)
    return found[-1].strip()[:300] if found else ""


def stuck_code(items) -> str:
    at = [n for n, i in enumerate(items) if i.type == "code_exe"]
    if not at or any(STUCK_MARK in str(getattr(i, "content", "") or "") for i in items[at[-1] + 1:]):
        return ""
    errors = [code_error(str(getattr(items[n], "content", "") or "")) for n in at[-SAME_RESULTS:]]
    return errors[0] if len(errors) == SAME_RESULTS and errors[0] and len(set(errors)) == 1 else ""


def stuck(items, tool_name: str, tool_args) -> str:
    name = _key(tool_name or "", tool_args)
    if name in CODE_TOOLS:
        return stuck_code(items)
    if not name:
        return ""
    seen = results(items)
    gone = NO_SUCH_TOOL.match(seen[-1][1]) if seen and seen[-1][0] == name else None
    if gone and gone.group(1) in name.split(":") and gone.group(1) != "rosie.call":
        return seen[-1][1]
    last = seen[-SAME_RESULTS:]
    if len(last) < SAME_RESULTS or any(t != name for t, _ in last) or len({r for _, r in last}) != 1:
        return ""
    return last[0][1]


def data_slips(request: str, answer: str, items) -> list[str]:
    kvps = [getattr(i, "kvps", None) for i in items if i.type == "code_exe"]
    code = "\n".join(str(k.get("code") or "") for k in kvps if isinstance(k, dict))
    out = []
    m = ID_ANSWER.search(answer)
    if m and f"{m.group(1).lower()}_id" in code.lower() and not ASKS_ID.search(request):
        out.append(f"You gave a {m.group(1).lower()} ID, but the owner needs the name. Look at the other tables or columns, find the name "
                   "that belongs to this ID, and answer with the name.")
    real = NOT_CODE.sub("", code).lower()
    unused = [w for w in dict.fromkeys(x.lower() for x in STATUS.findall(request)) if w[:5] not in real]
    if unused and READS_TABLE.search(code):
        out.append(f"The request has a condition that your code never uses: {', '.join(unused)}. Look at the columns and their values, filter on the "
                   "column that holds it, and run the whole calculation again from the start. If no column holds it, say so.")
    m = WHICH_GROUP.search(request)
    if m and m.group(1).lower() not in ONE_THING and READS_TABLE.search(code) and ONE_ROW.search(code) and not GROUPED.search(code):
        thing = m.group(1).lower()
        out.append(f"The question asks which {thing}, but your code compared single rows. One {thing} can have many rows: add up all rows of "
                   f"each {thing} first (group by {thing} and sum), print every total, and answer from that list. If each {thing} really has "
                   "only one row, show that.")
    return out


def part_slips(answer: str, parts) -> list[str]:
    if not parts or "volume" not in answer.lower():
        return []
    said = [float(x.replace(",", "")) for x in re.findall(r"\d[\d,]*(?:\.\d+)?", answer)]
    if any(abs(n - v) <= 0.01 * v for v, _ in parts.values() for n in [m * f for m in said for f in (1, 1000)]):
        return []
    real = "; ".join(f"{p} measures {v} mm3 and {' x '.join(str(x) for x in size)} mm" for p, (v, size) in parts.items())
    return [f"The volume in your answer is not the volume of the part you saved: {real}. If your number is what the owner's design should have, the "
            "part is wrong (often a hole in the wrong place: shapes start with their middle at 0,0,0, so a hole through the middle needs no "
            "move). Fix the part, save it again, and measure it."]


def formula_slips(request: str, answer: str) -> list[str]:
    if not re.search(r"\bformulas?\b", request, re.I):
        return []
    out = []
    for path in list(dict.fromkeys(p for p in FILE_PATH.findall(f"{request}\n{answer}") if p.lower().endswith(".xlsx")))[:3]:
        try:
            if time.time() - os.stat(path).st_mtime > 1800:
                continue
            with zipfile.ZipFile(path) as z:
                sheets = [i for i in z.infolist() if i.filename.startswith("xl/worksheets/") and i.file_size < 20_000_000]
                if not sheets or any(re.search(rb"<f[ >]", z.read(i)) for i in sheets):
                    continue
        except (OSError, ValueError, zipfile.BadZipFile):
            continue
        out.append(f"The owner asked for a formula, but {path} holds only fixed numbers. Open it with openpyxl, write the formula as text that starts "
                   'with = (for example ws["B5"] = "=SUM(B2:B4)", with the cells of this sheet), save it, then load it again and print that cell.')
    return out


def team_note(answers: list) -> str:
    lines = []
    for a in answers:
        q = str(a.get("question") or "").strip()
        if a.get("known") and str(a.get("answer") or "").strip():
            lines.append(f"- {q} -> {a['answer']} (from {a.get('source') or 'their notes'}; confirm it with a real command)")
        elif str(a.get("how_to_find") or "").strip() and "ask the owner" not in str(a["how_to_find"]).lower():
            lines.append(f"- {q} -> nobody knew; find it out: {a['how_to_find']}")
    return "\n".join(lines)


def label(by) -> str:
    return LOCAL if by in ("rosie", "code", None, "") else f"{str(by).capitalize()}, an outside AI"


def verdict_note(v: dict) -> str:
    if v.get("skip"):
        return f"(Not checked: {v['skip']})"
    if v.get("ok"):
        return f"(Checked by {label(v.get('by'))}.)"
    problems = "; ".join(str(p).rstrip(". ") for p in (v.get("problems") or [])[:5]) or "it could not confirm this from the evidence"
    return f"(The check by {label(v.get('by'))} did not pass: {problems}. Treat this answer as unverified.)"


def material(logs) -> str:
    parts, seen = [], set()

    def add(head, text):
        text = str(text or "").strip()
        if text and text not in seen:
            seen.add(text)
            parts.append(f"[{head}]\n{text}")
    asked = [str(getattr(i, "content", "") or "") for i in logs if getattr(i, "type", "") == "user"]
    for path in dict.fromkeys(os.path.normpath(m.rstrip(".,;:)")) for u in asked for m in WORK_PATH.findall(u)):
        if not path.startswith(WORKDIR):
            continue
        files = [path] if os.path.isfile(path) else sorted(os.path.join(path, f) for f in os.listdir(path)) if os.path.isdir(path) else []
        for f in files[:20]:
            if f.endswith(TEXT_FILES) and os.path.isfile(f):
                try:
                    with open(f, errors="replace") as fh:
                        add(f, fh.read(FILE_CHARS))
                except OSError:
                    pass
    for i in reversed(logs):
        t = getattr(i, "type", "")
        if t == "user" or t not in NOT_RESULTS:
            add(t, getattr(i, "content", ""))
    out, left = [], MATERIAL_CHARS
    for part in parts:
        if left <= 0:
            break
        out.append(part[:left])
        left -= len(part)
    return "\n\n".join(out)


def save(path: str, text: str) -> str:
    path = os.path.normpath(str(path or ""))
    if (not path.startswith(WORKDIR) or not path.endswith(TEXT_FILES) or path.endswith(".promptinclude.md")
            or (os.path.exists(path) and not path.startswith(JOBS))):
        return ""
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path + ".tmp", "w") as f:
            f.write(text + "\n")
        os.replace(path + ".tmp", path)
        return path
    except OSError:
        return ""


def written_note(w: dict, saved: str) -> str:
    where = f" Saved to {saved}." if saved else (f" Not saved: {w['path']} is outside Agent Zero's job files." if w.get("path") else "")
    return f"(Rewritten by {label(w.get('by'))} because the first draft did not pass the check; the rewrite is not checked.{where})"


def missing_files(answer: str) -> list[str]:
    out = []
    for line in re.split(r"\n|(?<=[.!?])\s", answer):
        if MADE.search(line) and not NOT_MADE.search(line):
            out += [p for p in FILE_PATH.findall(line) if not os.path.exists(p)]
    return list(dict.fromkeys(out))[:5]


def not_made(request: str) -> list[str]:
    dirs = [d for d in (p.rstrip(".") for p in NAMED_DIR.findall(request)) if os.path.isdir(d)]
    out = [p for line in re.split(r"\n|(?<=[.!?])\s", request) if MAKE.search(line) for p in FILE_PATH.findall(line) if not os.path.exists(p)]
    if len(set(dirs)) == 1:
        there = set()
        for folder, below, files in os.walk(dirs[0]):
            if folder.count(os.sep) - dirs[0].count(os.sep) >= 3 or len(there) > 3000:
                below[:] = []
            there.update(files)
        out += [os.path.join(dirs[0], n) for line in re.split(r"\n|(?<=[.!?])\s", request) if MAKE.search(line)
                for n in FILE_NAME.findall(line) if n not in there]
    return list(dict.fromkeys(out))[:5]


def file_is_the_work(request: str) -> bool:
    return any(os.path.exists(p) and not (p.startswith(JOBS) and p.endswith(TEXT_FILES))
               for line in re.split(r"\n|(?<=[.!?])\s", request) if MAKE.search(line) for p in FILE_PATH.findall(line))


def hands_it_back(answer: str, items) -> bool:
    return bool(NO_ACCESS.search(answer) and RUN_IT.search(answer)) and not any(i.type not in QUIET for i in items)


def only_offers(answer: str, items) -> bool:
    return bool(OFFER.search(answer)) and not evidence(items)


def ran(item) -> bool:
    return item.type == "code_exe" or (item.type == "mcp" and _tool(item) in PC_TOOLS)


def edits_code(item) -> str:
    kv = getattr(item, "kvps", None) or {}
    if item.type != "text_editor" or not isinstance(kv, dict) or str(kv.get("action") or "").lower() not in EDITS:
        return ""
    path = str(kv.get("path") or "")
    return path if path.endswith(CODE_FILES) and not EDIT_FAILED.match(str(getattr(item, "content", "") or "")) else ""


def edited_not_run(items) -> list[str]:
    out = []
    for i in items:
        out = [] if ran(i) else out + [p for p in [edits_code(i)] if p]
    return list(dict.fromkeys(out))[:5]


def compile_note(paths) -> str:
    for p in paths:
        folder = os.path.dirname(p)
        for d in (folder, os.path.dirname(folder)):
            if p.endswith(("platformio.ini", ".ino")) or os.path.isfile(os.path.join(d, "platformio.ini")):
                root = d if os.path.isfile(os.path.join(d, "platformio.ini")) else folder
                call = json.dumps({"tool_name": "code_execution_tool", "tool_args": {"runtime": "terminal", "session": 0, "reset": False, "code": f"pio run -d {root}"}})
                return ("This is firmware, so compile it now. The code must be in src/main.cpp and start with #include <Arduino.h>. Don't upload or "
                        f"flash it. Your next message must be this tool call:\n{call}\nFix every error and compile again until it says SUCCESS. ")
    return ""


def facts(answer: str, items) -> list[str]:
    out = [f"{p} does not exist: the answer says it was made. Make it there and run ls -l on it." for p in missing_files(answer)]
    if hands_it_back(answer, items):
        out.append("You said you have no access and told the owner to do it, but you did not try. Your terminal reads this PC's memory, processor "
                   "and the owner's files under /host/home, and rosie.call reaches the rest. Run it yourself now.")
    if only_offers(answer, items):
        out.append("You offered to look instead of looking. The owner already asked: use a tool now and answer with what it shows. "
                   "For windows, apps or the screen of the owner's PC use rosie.call app_tools, then app_use; for files use your terminal.")
    return out


def no_tool_note(items, wanted: str) -> str:
    if any(i.type not in QUIET for i in items):
        return ""
    part = any(e in wanted.lower() for e in PART_FILES)
    code = PART_CODE if part else "the full program that does the job, with real paths"
    call = json.dumps({"tool_name": "code_execution_tool", "tool_args": {"runtime": "python", "session": 0, "reset": False, "code": code}})
    return ("\nYou have not used any tool in this turn, so nothing has happened yet: writing that you did it changes nothing. Your next message "
            f"must be a tool call, not a response. It looks like this:\n{call}\n"
            + ("That example is tested. Shapes start with their middle at 0,0,0; Pos(x, y, z) * shape moves one. " if part else "")
            + "Put the owner's own values, names and folder in it.")


def text_file_note(unmade: list[str]) -> str:
    if not unmade or not all(p.lower().endswith(PLAIN_TEXT) for p in unmade):
        return ""
    call = json.dumps({"tool_name": "text_editor", "tool_args": {"action": "write", "path": unmade[0], "content": "the whole finished text"}})
    return ("This is a plain text file, so you write it yourself: no library or program does it for you. Read the files the owner named if you "
            f"have not yet, then your next message must be this call, with the real finished text as the content:\n{call}\n"
            "Then read the file back, and answer everything the owner asked from what it shows.")


def not_looked_up(found, items) -> str:
    if not isinstance(found, dict) or not found.get("tools"):
        return ""
    seen = " ".join(f"{getattr(i, 'heading', '')} {json.dumps(getattr(i, 'kvps', None) or {}, default=str)}" for i in items if i.type not in QUIET)
    if any(t in seen for t in found["tools"]):
        return ""
    return (f"Not done yet: you did not look this up, so the answer is a guess. The owner asked: {found['request']}\n"
            f"Your next message must be this tool call, not a response:\n{found['call']}\nThen answer the owner's question with only what it returns.")


class LocalLoop(Extension):
    async def execute(self, tool_name: str = "", tool_args: dict | None = None, **kwargs):
        if not self.agent:
            return
        main = getattr(self.agent, "number", 0) == 0
        loop = self.agent.loop_data
        request, items = turn_items(self.agent.context.log.logs)
        if "[Spoken turn" in request:
            return
        if tool_name == "response":
            if main:
                await self.check(loop, request, items, tool_args)
            return
        same = stuck(items, tool_name, tool_args)
        if same:
            if NO_SUCH_TOOL.match(same):
                raise RepairableException(
                    f"{same[:200]}\nThat name is not a tool of its own. Rosie's tools (corner_memory, memory_search, get_schedule, ...) are "
                    'called through the one MCP tool rosie.call: {"tool_name": "rosie.call", "tool_args": {"tool": "corner_memory", '
                    '"args": {"query": "..."}}}. Use that now.')
            if "no CLI client connected" in same:
                raise RepairableException(
                    f"{same}\nThe remote terminal (code_execution_remote, text_editor remote) has no client and will not get one: stop using "
                    "it. Run commands in your own terminal (code_execution_tool) and call Rosie's tools through rosie.call.")
            if tool_name in CODE_TOOLS:
                raise RepairableException(
                    f"Your last {SAME_RESULTS} terminal runs all ended with the same error:\n{same}\n{STUCK_MARK}: running the same idea "
                    "again won't change it. Change approach: read the error, use the tool made for the job (memory_load for your memory, "
                    "rosie.call for Rosie's tools; Agent Zero's own code can't be imported in your terminal), or solve_hard_part.")
            raise RepairableException(
                f"Your last {SAME_RESULTS} calls of this tool all returned the same thing:\n{same}\n{STUCK_MARK}. "
                "Change approach: another tool (your own terminal for commands), find_known_fact for a fact you lack, or solve_hard_part.")
        if main and tool_name not in PLAN_TOOLS and loop.iteration + 1 >= PLAN_AT and not loop.params_persistent.get(PLANNED):
            await self.plan(loop, request, items)

    async def plan(self, loop, request, items):
        loop.params_persistent[PLANNED] = True
        if "[Plan from " in request or any(i.type == "mcp" and _tool(i) == "plan_task" for i in items):
            return
        p = await ask("/plan", {"request": request, "found": evidence(items)})
        if p.get("plan"):
            self.agent.hist_add_warning(
                f"[Plan from {LOCAL} for this task. The owner already asked for it: follow it step by step now with real commands and "
                f"tools, changing course only when the output shows the plan is wrong. Never delete, move, overwrite, send or buy anything "
                f"without the owner's Yes. Your answer is checked against the real output before the owner sees it.]\n{p['plan']}")

    async def check(self, loop, request, items, tool_args):
        if not isinstance(tool_args, dict):
            return
        key = "text" if isinstance(tool_args.get("text"), str) and tool_args["text"].strip() else "message"
        answer = str(tool_args.get(key) or "").strip()
        if not answer:
            return
        n = loop.params_persistent.get(CHECKS, 0) + 1
        wrong = facts(answer, items)
        if wrong and n < MAX_CHECKS:
            loop.params_persistent[CHECKS] = n
            raise RepairableException("Not done yet:\n" + "\n".join(f"- {w}" for w in wrong) + "\nNever delete, move, overwrite, send or buy "
                                      "anything without the owner's Yes. Then answer again with only what the output shows."
                                      + no_tool_note(items, f"{request} {answer}"))
        if wrong:
            self.show(loop, tool_args, key, f"{answer}\n\n(Not true yet: {' '.join(wrong)[:600]})")
            return
        guess = "" if loop.params_persistent.get(LOOKED) else not_looked_up(loop.params_persistent.get(LOOKUP), items)
        if guess and n < MAX_CHECKS:
            loop.params_persistent[LOOKED] = True
            loop.params_persistent[CHECKS] = n
            raise RepairableException(guess)
        told, runs_then = loop.params_persistent.get(RAN, (0, -1))
        runs = sum(ran(i) for i in items)
        unrun = edited_not_run(items) if told < MAX_RUN_NOTES and runs > runs_then else []
        if unrun and n < MAX_CHECKS:
            loop.params_persistent[RAN] = (told + 1, runs)
            loop.params_persistent[CHECKS] = n
            raise RepairableException(
                f"Not done yet: you changed {', '.join(unrun)} and did not run anything after that, so you don't know that it works. "
                + (compile_note(unrun) or
                "Run the tests in that folder now with code_execution_tool (if there are none, run the program itself). ") + "Read every failure, "
                "open the test file to see what it expects, fix the code, and run them again until they pass. Never change a test to make "
                "it pass. Then answer with only what the last run shows.")
        unmade = not_made(request)
        told = loop.params_persistent.get(UNMADE, 0)
        if unmade and told < MAX_UNMADE_NOTES and n < MAX_CHECKS:
            loop.params_persistent[UNMADE] = told + 1
            loop.params_persistent[CHECKS] = n
            raise RepairableException(
                f"Not done yet: the owner asked for {', '.join(unmade)} and it does not exist. Don't explain, offer or give up: try another "
                "way yourself now. " + (text_file_note(unmade) or
                "Read your program notes for the right Python and a working example, use another library if one is "
                "missing, run it, then run ls -l on the file. Then answer with only what the output shows."
                + no_tool_note(items, " ".join(unmade))))
        told = int(loop.params_persistent.get(SLIPS) or 0)
        measured = formula_slips(request, answer) + part_slips(answer, loop.params_persistent.get(PARTS))
        slips = measured + ([] if told else data_slips(request, answer, items))
        if slips and told < MAX_SLIP_NOTES and n < MAX_CHECKS:
            loop.params_persistent[SLIPS] = told + 1
            loop.params_persistent[CHECKS] = n
            raise RepairableException("Not done yet:\n" + "\n".join(f"- {x}" for x in slips)
                                      + ("\nYour next message must be a code_execution_tool call that fixes this, not a response." if told else ""))
        if measured:
            self.show(loop, tool_args, key, f"{answer}\n\n(Not right yet: {' '.join(x.split('. ')[0] + '.' for x in measured)[:600]})")
            return
        if not is_task(items, loop.iteration, request):
            return
        found = "\n\n".join(x for x in (evidence(items), file_facts(f"{request}\n{answer}")) if x)
        asked = bool(loop.params_persistent.get(ASKED))
        v = await ask("/check", {"request": request, "answer": answer, "evidence": found, "asked": asked})
        redo = not v.get("skip") and not v.get("ok")
        if redo and v.get("writing") and not loop.params_persistent.get(WROTE) and not unmade and not file_is_the_work(request) \
                and not any(i.type == "code_exe" or edits_code(i) for i in items):
            loop.params_persistent[WROTE] = True
            problems = "\n".join(f"- {p}" for p in (v.get("problems") or [])) + "\n" + str(v.get("fix") or "")
            w = await ask("/write", {"request": request, "material": material(self.agent.context.log.logs), "draft": answer,
                                     "problems": problems})
            if w.get("text") and not str(w.get("path") or "").endswith(CODE_FILES) and not missing_files(w["text"]):
                self.show(loop, tool_args, key, f"{w['text']}\n\n{written_note(w, save(w.get('path'), w['text']))}")
                return
        team = "" if asked else team_note(v.get("team") or [])
        if (redo or team) and n < MAX_CHECKS:
            loop.params_persistent[CHECKS] = n
            msg = ""
            if redo:
                problems = "\n".join(f"- {p}" for p in (v.get("problems") or [])) or "- (none listed)"
                msg = (f"The local check read your answer before the owner saw it: NOT done yet (check {n} of {MAX_CHECKS}).\n"
                       f"Problems:\n{problems}\nFix: {v.get('fix') or 'redo it from real output'}\n")
                if n >= ESCALATE_AT:
                    s = await ask("/solve", {"request": request, "found": found, "stuck_on": problems + "\n" + str(v.get("fix") or "")})
                    if s.get("solution"):
                        msg += f"\nA separate careful pass worked out the hard part. Carry out exactly these steps now:\n{s['solution']}\n"
            if team:
                loop.params_persistent[ASKED] = True
                msg += ("\nYour answer asks the owner for things. Rosie searched what is already known first (her memory, the agent board, "
                        f"their notes):\n{team}\nUse this and carry on; ask the owner only for what is still unknown.\n")
            raise RepairableException(msg + "\nDo it with real commands and tools now (never delete, move, overwrite, send or buy anything "
                                      "without the owner's Yes), then answer again with only what the output shows.")
        self.show(loop, tool_args, key, f"{answer}\n\n{verdict_note(v)}")

    def show(self, loop, tool_args, key, text):
        tool_args[key] = text
        shown = loop.params_temporary.get("log_item_response")
        if shown is not None:
            try:
                shown.update(content=text)
            except Exception:
                pass


ClaudeCheck = ClaudeLoop = LocalLoop
