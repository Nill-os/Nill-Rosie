import jobs
import when as when_mod
import contextlib
import datetime as dt
import json
import sqlite3
import threading
from pathlib import Path

DB = Path(__file__).resolve().parent.parent / "data" / "schedules.db"
MAX_ACTIVE = 20
STALE_ONCE_HOURS = 24
STALE_PAUSED_DAYS = 30
MAX_FAILS = 5
MAX_PROMPT = 1000
DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
DAY_ALIASES = {d[:3]: i for i, d in enumerate(DAYS)} | {d: i for i, d in enumerate(DAYS)} | {"tues": 1, "thur": 3, "thurs": 3}
_lock = threading.Lock()


_ready: set[str] = set()


def _init(c):
    c.execute("""CREATE TABLE IF NOT EXISTS schedules (id INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT NOT NULL, prompt TEXT NOT NULL,
                 when_text TEXT NOT NULL, spec TEXT NOT NULL, next_run TEXT, status TEXT NOT NULL DEFAULT 'active', created TEXT NOT NULL,
                 paused_at TEXT, last_run TEXT, runs INTEGER NOT NULL DEFAULT 0, fails INTEGER NOT NULL DEFAULT 0)""")
    c.execute("""CREATE TABLE IF NOT EXISTS schedule_runs (id INTEGER PRIMARY KEY AUTOINCREMENT, schedule_id INTEGER NOT NULL, at TEXT NOT NULL,
                 status TEXT NOT NULL, missed INTEGER NOT NULL DEFAULT 0, note TEXT NOT NULL DEFAULT '')""")


@contextlib.contextmanager
def _db():
    import testguard
    testguard.check(DB)
    DB.parent.mkdir(exist_ok=True)
    c = sqlite3.connect(DB)
    try:
        c.row_factory = sqlite3.Row
        if str(DB) not in _ready:
            _init(c)
            _ready.add(str(DB))
        yield c
        c.commit()
    except BaseException:
        c.rollback()
        raise
    finally:
        c.close()


def _zone():
    try:
        from tzlocal import get_localzone
        return get_localzone()
    except Exception:
        return None


def _now():
    z = _zone()
    return dt.datetime.now(z) if z else dt.datetime.now().astimezone()


def _aware(d, ref):
    return d if d.tzinfo else d.replace(tzinfo=ref.tzinfo)


def parse_when(text, now=None):
    return when_mod.schedule(text, now or _now())


def next_run(spec, after):
    if spec["kind"] == "once":
        at = _aware(dt.datetime.fromisoformat(spec["at"]), after)
        return at if at > after else None
    h, mi = map(int, spec["time"].split(":"))
    for i in range(8):
        day = after.date() + dt.timedelta(days=i)
        cand = dt.datetime.combine(day, dt.time(h, mi), tzinfo=after.tzinfo)
        if cand > after and cand.weekday() in spec["days"]:
            return cand
    return None


def describe(spec):
    if spec["kind"] == "once":
        return "once at " + dt.datetime.fromisoformat(spec["at"]).strftime("%a %b %d %H:%M")
    d = spec["days"]
    label = "daily" if len(d) == 7 else "weekdays" if d == [0, 1, 2, 3, 4] else "weekends" if d == [5, 6] else "every " + ", ".join(DAYS[i][:3] for i in d)
    return f"{label} at {spec['time']}"


def _row(r):
    out = dict(r)
    out["spec"] = json.loads(out["spec"])
    out["schedule"] = describe(out["spec"])
    return out


def add(prompt, when, owner="owner", now=None):
    now = now or _now()
    prompt = (prompt or "").strip()
    if not prompt:
        return {"error": "Say what the scheduled prompt should do."}
    if len(prompt) > MAX_PROMPT:
        return {"error": f"Keep the prompt under {MAX_PROMPT} characters."}
    try:
        spec = parse_when(when, now)
    except ValueError as e:
        return {"error": str(e)}
    nxt = next_run(spec, now)
    if not nxt:
        return {"error": "That time has already passed."}
    with _lock, _db() as c:
        n = c.execute("SELECT COUNT(*) n FROM schedules WHERE owner=? AND status IN ('active','paused')", (owner,)).fetchone()["n"]
        if n >= MAX_ACTIVE:
            return {"error": f"You already have {MAX_ACTIVE} schedules. Remove one first."}
        cur = c.execute("INSERT INTO schedules(owner,prompt,when_text,spec,next_run,created) VALUES(?,?,?,?,?,?)",
                        (owner, prompt, when.strip()[:120], json.dumps(spec), nxt.isoformat(), now.isoformat(timespec="seconds")))
    return {"status": "scheduled", "id": cur.lastrowid, "schedule": describe(spec), "next_run": nxt.isoformat(timespec="minutes")}


def list_(owner="owner", include_done=False):
    with _db() as c:
        q = "SELECT * FROM schedules WHERE owner=?" + ("" if include_done else " AND status IN ('active','paused')") + " ORDER BY id LIMIT 100"
        return [_row(r) for r in c.execute(q, (owner,))]


def remove(sid, owner="owner"):
    with _lock, _db() as c:
        r = c.execute("SELECT id FROM schedules WHERE id=? AND owner=?", (sid, owner)).fetchone()
        if not r:
            return {"error": "No schedule with that id."}
        c.execute("DELETE FROM schedules WHERE id=?", (sid,))
        c.execute("DELETE FROM schedule_runs WHERE schedule_id=?", (sid,))
    return {"status": "removed", "id": sid}


def pause(sid, owner="owner", paused=True, now=None):
    now = now or _now()
    with _lock, _db() as c:
        r = c.execute("SELECT * FROM schedules WHERE id=? AND owner=?", (sid, owner)).fetchone()
        if not r:
            return {"error": "No schedule with that id."}
        if r["status"] not in ("active", "paused"):
            return {"error": f"That schedule is {r['status']}. Add it again."}
        if paused:
            c.execute("UPDATE schedules SET status='paused', paused_at=? WHERE id=?", (now.isoformat(timespec="seconds"), sid))
            return {"status": "paused", "id": sid}
        nxt = next_run(json.loads(r["spec"]), now)
        if not nxt:
            c.execute("UPDATE schedules SET status='expired', paused_at=NULL, next_run=NULL WHERE id=?", (sid,))
            return {"status": "expired", "id": sid}
        c.execute("UPDATE schedules SET status='active', paused_at=NULL, next_run=?, fails=0 WHERE id=?", (nxt.isoformat(), sid))
        return {"status": "resumed", "id": sid, "next_run": nxt.isoformat(timespec="minutes")}


def runs(sid=None, owner="owner", limit=50):
    with _db() as c:
        q = "SELECT r.* FROM schedule_runs r JOIN schedules s ON s.id=r.schedule_id WHERE s.owner=?" + (" AND r.schedule_id=?" if sid else "") + " ORDER BY r.id DESC LIMIT ?"
        return [dict(r) for r in c.execute(q, (owner, sid, limit) if sid else (owner, limit))]


def _log(c, sid, at, status, missed=0, note=""):
    c.execute("INSERT INTO schedule_runs(schedule_id,at,status,missed,note) VALUES(?,?,?,?,?)", (sid, at.isoformat(timespec="seconds"), status, missed, note[:300]))
    c.execute("DELETE FROM schedule_runs WHERE schedule_id=? AND id NOT IN (SELECT id FROM schedule_runs WHERE schedule_id=? ORDER BY id DESC LIMIT 100)", (sid, sid))


def _missed(spec, first_due, now):
    n, cur = 0, first_due
    while cur and cur <= now and n < 1000:
        n += 1
        cur = next_run(spec, cur)
    return max(0, n - 1)


_running: set = set()


def _tell(title, body, key, now):
    import inbox
    inbox.add("schedule", title, body, "#/inbox", key=key, now=now)


def _when_words(iso):
    return f"{dt.datetime.fromisoformat(iso):%a %b %d at %H:%M}"


def _recover(c, now):
    lost = []
    q = """SELECT r.id rid, r.status run, r.note due, s.id sid, s.prompt, s.status FROM schedule_runs r JOIN schedules s ON s.id=r.schedule_id
           WHERE r.status IN ('queued','started')"""
    for r in c.execute(q).fetchall():
        if (str(DB), r["rid"]) in _running:
            continue
        if r["run"] == "queued":
            if r["status"] in ("active", "done"):
                c.execute("UPDATE schedules SET next_run=?, status='active' WHERE id=?", (r["due"], r["sid"]))
            c.execute("DELETE FROM schedule_runs WHERE id=?", (r["rid"],))
            continue
        c.execute("UPDATE schedule_runs SET status='interrupted', note=? WHERE id=?", ("Rosie restarted during this run", r["rid"]))
        lost.append((f"Scheduled run was interrupted: {r['prompt'][:80]}",
                     "Rosie restarted while this was running, so it may not have finished. It was not run again, so nothing happens twice.",
                     f"schedlost:{r['sid']}:{r['due']}"))
    return lost


def due(now=None, limit=None):
    now = now or _now()
    out, tell = [], []
    with _lock, _db() as c:
        tell += _recover(c, now)
        for r in c.execute("SELECT * FROM schedules WHERE status IN ('active','paused') ORDER BY next_run").fetchall():
            spec = json.loads(r["spec"])
            if r["status"] == "paused":
                if r["paused_at"] and now - _aware(dt.datetime.fromisoformat(r["paused_at"]), now) > dt.timedelta(days=STALE_PAUSED_DAYS):
                    c.execute("UPDATE schedules SET status='expired', next_run=NULL WHERE id=?", (r["id"],))
                    _log(c, r["id"], now, "expired", note="paused too long")
                    tell.append((f"Scheduled prompt expired: {r['prompt'][:80]}", f"It was paused for more than {STALE_PAUSED_DAYS} days. Add it again if you still need it.",
                                 f"schedexp:{r['id']}"))
                continue
            if not r["next_run"]:
                continue
            at = _aware(dt.datetime.fromisoformat(r["next_run"]), now).astimezone(now.tzinfo)
            if at > now:
                continue
            if spec["kind"] == "once" and now - at > dt.timedelta(hours=STALE_ONCE_HOURS):
                c.execute("UPDATE schedules SET status='expired', next_run=NULL WHERE id=?", (r["id"],))
                _log(c, r["id"], now, "expired", note="missed by more than a day")
                tell.append((f"Scheduled prompt expired: {r['prompt'][:80]}",
                             f"It was due {_when_words(at.isoformat())}, but Rosie couldn't run it within a day, so it did not run. Add it again if you still need it.",
                             f"schedexp:{r['id']}"))
                continue
            if limit is not None and len(out) >= limit:
                continue
            missed = _missed(spec, at, now) if spec["kind"] != "once" else 0
            nxt = next_run(spec, now)
            c.execute("UPDATE schedules SET next_run=?, status=? WHERE id=?", (nxt.isoformat() if nxt else None, "active" if nxt else "done", r["id"]))
            run = c.execute("INSERT INTO schedule_runs(schedule_id,at,status,missed,note) VALUES(?,?,'queued',?,?)",
                            (r["id"], now.isoformat(timespec="seconds"), missed, at.isoformat())).lastrowid
            _running.add((str(DB), run))
            out.append({**_row(r), "missed": missed, "due_at": at.isoformat(timespec="minutes"), "run_id": run})
    for title, body, key in tell:
        _tell(title, body, key, now)
    return out


def start(run_id):
    with _lock, _db() as c:
        c.execute("UPDATE schedule_runs SET status='started' WHERE id=?", (run_id,))


def finish(sid, ok, note="", missed=0, now=None):
    now = now or _now()
    with _lock, _db() as c:
        c.execute("UPDATE schedules SET last_run=?, runs=runs+1 WHERE id=?", (now.isoformat(timespec="seconds"), sid))
        status = "ok" if ok else "error"
        open_run = c.execute("SELECT id FROM schedule_runs WHERE schedule_id=? AND status IN ('queued','started') ORDER BY id DESC LIMIT 1", (sid,)).fetchone()
        if open_run:
            _running.discard((str(DB), open_run["id"]))
            c.execute("UPDATE schedule_runs SET at=?, status=?, missed=?, note=? WHERE id=?", (now.isoformat(timespec="seconds"), status, missed, note[:300], open_run["id"]))
        else:
            _log(c, sid, now, status, missed, note)
        streak = 0
        for r in c.execute("SELECT status FROM schedule_runs WHERE schedule_id=? ORDER BY id DESC LIMIT ?", (sid, MAX_FAILS)):
            if r["status"] != "error":
                break
            streak += 1
        c.execute("UPDATE schedules SET fails=? WHERE id=?", (streak, sid))
        off = c.execute("SELECT prompt FROM schedules WHERE id=?", (sid,)).fetchone() if streak >= MAX_FAILS else None
        if off:
            c.execute("UPDATE schedules SET status='expired', next_run=NULL WHERE id=?", (sid,))
    if off:
        _tell(f"Schedule turned off: {off['prompt'][:80]}", f"It failed {MAX_FAILS} times in a row, so it won't run again. Last error: {note[:200]}. Add it again to retry.",
              f"schedoff:{sid}", now)


def build_prompt(item):
    extra = f" (missed {item['missed']} earlier run{'s' if item['missed'] != 1 else ''} while Rosie was off; run once)" if item["missed"] else ""
    return f"Scheduled task from the owner{extra}: {item['prompt']}"


def default_runner(prompt, item=None):
    import agent
    import workqueue
    out = agent.chat([], prompt, "auto", untrusted=True)
    reply, pending = str(out[0]), out[1]
    if not pending:
        return reply
    made = workqueue.propose(pending, None, f"schedule:{item['id']}" if item else "schedule",
                             f"sched:{item['id']}:{item['due_at']}" if item else None)
    asked = sum(a["state"] == "waiting" for a in made)
    lost = len(made) - asked
    note = f"Waiting for your OK in the inbox: {asked}. " if asked else ""
    note += f"Could not ask you about {lost}, so it did not run. " if lost else ""
    return note + reply


def run_due(now=None, runner=None, notify=None, limit=2):
    now = now or _now()
    done = []
    items = due(now, limit)
    try:
        for item in items:
            start(item["run_id"])
            try:
                reply = runner(build_prompt(item)) if runner else default_runner(build_prompt(item), item)
                ok, note = True, str(reply or "")[:300]
            except Exception as e:
                reply, ok, note = "", False, f"{type(e).__name__}: {e}"
            finish(item["id"], ok, note, item["missed"], now)
            if notify:
                notify(item, ok, reply if ok else note)
            done.append({"id": item["id"], "ok": ok, "missed": item["missed"]})
    finally:
        _running.difference_update({(str(DB), i["run_id"]) for i in items})
    return done


_busy = threading.Event()


def job(now, cfg):
    if _busy.is_set():
        return
    import inbox

    def notify(item, ok, text):
        inbox.add("schedule", ("Scheduled: " if ok else "Scheduled run failed: ") + item["prompt"][:100], str(text)[:400], "#/inbox",
                  key=f"sched:{item['id']}:{item['due_at']}", now=now)

    def go():
        try:
            run_due(now, notify=notify)
            jobs.mark("schedules", True)
        except Exception as e:
            jobs.mark("schedules", False, f"{type(e).__name__}: {e}")
            import briefs
            briefs.log(f"schedules {type(e).__name__}: {e}")
        finally:
            _busy.clear()
    _busy.set()
    threading.Thread(target=go, daemon=True, name="schedules").start()


_BAD_ID = {"error": "Give the schedule id as a number."}


def _sid(v):
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return None


def api_list(owner="owner"):
    return {"schedules": list_(owner), "runs": runs(owner=owner, limit=20), "max": MAX_ACTIVE}


def api_add(body, owner="owner"):
    return add(body.get("prompt", ""), body.get("when", ""), owner)


def api_remove(body, owner="owner"):
    sid = _sid(body.get("id"))
    return remove(sid, owner) if sid is not None else _BAD_ID


def api_pause(body, owner="owner"):
    sid = _sid(body.get("id"))
    return pause(sid, owner, bool(body.get("paused", True))) if sid is not None else _BAD_ID


def tool(action, prompt="", when="", id=0, owner="owner"):
    action = (action or "").lower()
    if action == "add":
        return add(prompt, when, owner)
    if action == "list":
        return {"schedules": [{k: s[k] for k in ("id", "prompt", "schedule", "status", "next_run", "last_run")} for s in list_(owner)]}
    if action in ("remove", "delete"):
        sid = _sid(id)
        return remove(sid, owner) if sid is not None else _BAD_ID
    if action in ("pause", "resume"):
        sid = _sid(id)
        return pause(sid, owner, action == "pause") if sid is not None else _BAD_ID
    return {"error": "Use add, list, remove, pause, or resume."}
