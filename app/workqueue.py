import contextlib
import datetime as dt
import json
import logging
import re
import secrets
import sqlite3
import sys
import threading
import time
from pathlib import Path

import actions
import config
import gcal
import jobs
import llm_lease

DB = Path(__file__).resolve().parent.parent / "data" / "workqueue.db"
MAX_QUEUED = 100
MAX_PROMPT = 2000
MAX_RESULT = 20000
STATUSES = ("queued", "running", "needs_approval", "done", "failed", "cancelled")
KINDS = ("tool", "delete", "shift")
RESTARTED = "Rosie restarted while this was running. Check what was done before you run it again."
TOO_LONG = "This took too long. Check what was done before you run it again."
ONE_APPROVAL = "You approved this for one try, and that try started. Check what was done, then ask for it again."
OUTSIDE_NOTE = "This request did not come from the owner:\n"
STILL_WORKING = "Agent Zero is still working on that."
UNFINISHED = ("Agent Zero stopped partway.", "My language model is not answering", "The language model did not answer",
              "I'm tuning my context window", "I got stuck.")

runner = None
_lock = threading.RLock()
_busy = threading.Event()
_current = None
_executing: set = set()
_last_error = ""
_ready: set[str] = set()
log = logging.getLogger("workqueue")


def _init(c):
    c.execute("""CREATE TABLE IF NOT EXISTS jobs (id INTEGER PRIMARY KEY AUTOINCREMENT, created TEXT NOT NULL, prompt TEXT NOT NULL,
                 title TEXT NOT NULL, source TEXT NOT NULL DEFAULT 'owner', status TEXT NOT NULL DEFAULT 'queued', position INTEGER NOT NULL,
                 started TEXT, finished TEXT, result TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '',
                 attempts INTEGER NOT NULL DEFAULT 0, run_when TEXT NOT NULL DEFAULT 'idle', chat_id TEXT NOT NULL DEFAULT '',
                 actions TEXT NOT NULL DEFAULT '[]', once INTEGER NOT NULL DEFAULT 0)""")
    if "once" not in {r[1] for r in c.execute("PRAGMA table_info(jobs)")}:
        c.execute("ALTER TABLE jobs ADD COLUMN once INTEGER NOT NULL DEFAULT 0")


@contextlib.contextmanager
def _db():
    import testguard
    testguard.check(DB)
    DB.parent.mkdir(exist_ok=True)
    c = sqlite3.connect(DB, timeout=15)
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


def _stamp():
    return dt.datetime.now().isoformat(timespec="seconds")


def _row(r):
    return {**dict(r), "actions": json.loads(r["actions"])}


def _fetch(c, jid):
    r = c.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
    return _row(r) if r else None


def _set(c, jid, **kw):
    if "actions" in kw:
        kw["actions"] = json.dumps(kw["actions"])
    c.execute(f"UPDATE jobs SET {','.join(k + '=?' for k in kw)} WHERE id=?", (*kw.values(), jid))


def _end(c):
    return c.execute("SELECT COALESCE(MAX(position),0)+1 p FROM jobs").fetchone()["p"]


def _room(c):
    if c.execute("SELECT COUNT(*) n FROM jobs WHERE status='queued'").fetchone()["n"] >= MAX_QUEUED:
        raise ValueError(f"The queue is full ({MAX_QUEUED} jobs). Cancel or clear some first.")


def _checked(prompt, run_when):
    prompt = str(prompt or "").strip()
    if not prompt:
        raise ValueError("Say what the job is.")
    if len(prompt) > MAX_PROMPT:
        raise ValueError(f"Keep a job under {MAX_PROMPT} characters.")
    if run_when not in ("idle", "now"):
        raise ValueError("Run when has to be idle or now.")
    return prompt


def add(prompt, run_when="idle", source="owner", title="", once=False):
    prompt = _checked(prompt, run_when)
    source = "owner" if source == "owner" else "other"
    with _lock, _db() as c:
        _room(c)
        jid = c.execute("INSERT INTO jobs(created,prompt,title,source,position,run_when,once) VALUES(?,?,?,?,?,?,?)",
                        (_stamp(), prompt, (" ".join(str(title or "").split()) or prompt)[:80], source, _end(c), run_when, int(bool(once)))).lastrowid
        _set(c, jid, chat_id=f"queue-{jid}")
        return _fetch(c, jid)


def get(job_id):
    with _db() as c:
        return _fetch(c, job_id)


def list_(status=None, limit=100):
    _reconcile()
    order = ("CASE status WHEN 'running' THEN 0 WHEN 'needs_approval' THEN 1 WHEN 'queued' THEN 2 ELSE 3 END, "
             "CASE WHEN status='queued' THEN position END, COALESCE(finished, created) DESC, id DESC")
    where, args = ("WHERE status=?", (status,)) if status else ("", ())
    with _db() as c:
        return [_row(r) for r in c.execute(f"SELECT * FROM jobs {where} ORDER BY {order} LIMIT ?", (*args, limit))]


def _need(c, job_id):
    job = _fetch(c, job_id)
    if not job:
        raise ValueError("There is no job with that number.")
    return job


def cancel(job_id):
    import proposals
    with _lock:
        with _db() as c:
            job = _need(c, job_id)
            if job["status"] not in ("queued", "running", "needs_approval"):
                raise ValueError("That job is already finished.")
            withdraw = [a for a in job["actions"] if a["state"] == "waiting"]
            for a in withdraw:
                a.update(state="dismissed", outcome="Withdrawn when the job was cancelled.")
            _set(c, job_id, status="cancelled", finished=_stamp(), actions=job["actions"])
        for a in withdraw:
            proposals.dismiss(a["pid"], declined=False)
        return get(job_id)


def retry(job_id):
    with _lock, _db() as c:
        job = _need(c, job_id)
        if job["status"] not in ("failed", "cancelled"):
            raise ValueError("Only a failed or cancelled job can run again.")
        if job["once"] and job["attempts"]:
            raise ValueError(ONE_APPROVAL)
        if job_id == _current:
            raise ValueError("The last run of this job is still ending. Try again in a minute.")
        _room(c)
        _set(c, job_id, status="queued", position=_end(c), started=None, finished=None, result="", error="")
        return _fetch(c, job_id)


def move(job_id, direction):
    if direction not in ("up", "down"):
        raise ValueError("Direction has to be up or down.")
    with _lock, _db() as c:
        job = _need(c, job_id)
        if job["status"] != "queued":
            raise ValueError("Only a waiting job can move.")
        cmp, sort = ("<", "DESC") if direction == "up" else (">", "ASC")
        other = c.execute(f"SELECT id,position FROM jobs WHERE status='queued' AND position {cmp} ? ORDER BY position {sort} LIMIT 1",
                          (job["position"],)).fetchone()
        if other:
            _set(c, job_id, position=other["position"])
            _set(c, other["id"], position=job["position"])
        return _fetch(c, job_id)


def clear_finished():
    _reconcile()
    with _lock, _db() as c:
        return c.execute("DELETE FROM jobs WHERE status IN ('done','failed','cancelled')").rowcount


def _reason(cfg, run_when, now=None):
    import a0
    import corner
    import pchealth

    def off():
        return "" if cfg.get("workqueue_on") is True else "The work queue is off."

    def battery():
        return "The PC is on battery." if pchealth.on_battery() else ""

    def held():
        return corner.GPU_HOLD

    def health():
        return corner.health_reason(corner.settings())

    def load():
        return corner._load_probe(now or dt.datetime.now(gcal.TZ), corner.settings())

    def agent_zero():
        if a0.turn_active():
            return "Agent Zero is busy with another task."
        return "Agent Zero may still be working on an earlier task." if time.time() < a0._late["until"] else ""

    def companion():
        return llm_lease.REASON if llm_lease.active() else ""

    def browsing():
        return "Waiting for corner browsing to finish." if corner.state["running"] else ""

    def away():
        if run_when == "now":
            return ""
        minutes = max(1, min(240, int(cfg.get("workqueue_idle_min") or 10)))
        waiting = f"Waiting until you have been away {minutes} minutes."
        if corner.owner_recent(minutes * 60):
            return waiting
        idle = pchealth.input_idle_s()
        if idle is None:
            return "Cannot tell whether you are away, so it waits. Set a job to run now to skip this."
        return waiting if idle < minutes * 60 else ""

    for what, check in (("the setting", off), ("the battery", battery), ("the model hold", held), ("the PC's health", health),
                        ("how busy the PC is", load), ("Agent Zero", agent_zero), ("the companion chat", companion),
                        ("corner browsing", browsing), ("whether you are away", away)):
        try:
            why = check()
        except Exception as e:
            log.warning("workqueue check of %s failed: %s", what, type(e).__name__)
            return f"Could not check {what} ({type(e).__name__})."
        if why:
            return why
    return ""


def blocked_reason(now, cfg, run_when="idle"):
    return _reason(cfg, run_when, now)


def running():
    return _busy.is_set()


def summary():
    _reconcile()
    cfg = config.load()
    with _db() as c:
        counts = {r["status"]: r["n"] for r in c.execute("SELECT status, COUNT(*) n FROM jobs GROUP BY status")}
        today = c.execute("SELECT COUNT(*) n FROM jobs WHERE status='done' AND finished LIKE ?", (_stamp()[:10] + "%",)).fetchone()["n"]
        now_job = c.execute("SELECT 1 FROM jobs WHERE status='queued' AND run_when='now'").fetchone()
    paused = _last_error
    if not paused and not counts.get("running") and (counts.get("queued") or cfg.get("workqueue_on") is not True):
        paused = blocked_reason(None, cfg, "now" if now_job else "idle")
    return {"queued": counts.get("queued", 0), "running": counts.get("running", 0), "needs_approval": counts.get("needs_approval", 0),
            "done_today": today, "paused_reason": paused, "enabled": cfg.get("workqueue_on") is True}


def _inbox(job, label, text):
    try:
        import inbox
        inbox.add("queue", f"{label}: {job['title']}", str(text)[:300], "#/inbox", key=f"queue:{job['id']}:{job['attempts']}:{label}")
    except Exception as e:
        log.warning("workqueue inbox note failed: %s", type(e).__name__)


def _payload(job_id, n, token, summary):
    a = actions._pending.get(token)
    if not a or a["kind"] not in KINDS:
        return None
    if a["kind"] == "tool":
        return {"job": job_id, "n": n, "name": a["payload"]["name"], "args": a["payload"]["args"], "summary": summary}
    return {"job": job_id, "n": n, "kind": a["kind"], "payload": a["payload"], "summary": summary}


def propose(pending, job=None, source="", key=None, start=0):
    import proposals
    out = []
    for n, p in enumerate(pending or [], start):
        token = p.get("token")
        summary = str(p.get("summary") or "An action")
        risk = str(p.get("risk_text") or "")
        pid, why = None, "Rosie could not keep this action, so it did not run."
        try:
            payload = _payload(job, n, token, summary)
            if payload:
                args = payload.get("args") if "name" in payload else payload.get("payload")
                more = actions.unseen_args(args if isinstance(args, dict) else {}, summary)
                detail = f"{summary} ({risk})" if len(summary) > 160 else risk
                detail += f"\n\nWhat will run:\n{more}" if more else ""
                pid = proposals.add("queued_action", summary, payload, detail=detail, source=source, key=f"{key}:{n}" if key else None)
        except Exception as e:
            log.warning("workqueue could not ask about an action: %s", type(e).__name__)
            why = f"Rosie could not ask you about this action ({type(e).__name__}), so it did not run."
        finally:
            actions.cancel(token)
        out.append({"n": n, "pid": pid, "summary": summary, "state": "waiting" if pid else "lost", "outcome": "" if pid else why})
    return out


def _run_action(payload):
    if "name" in payload:
        kind, body = "tool", {"name": payload["name"], "args": payload["args"]}
    else:
        kind, body = payload.get("kind"), payload.get("payload")
    if kind not in KINDS or not isinstance(body, dict):
        raise ValueError("Rosie does not know how to run that action, so nothing ran.")
    if kind == "tool" and "tool" not in actions._executors:
        try:
            import agent
        except Exception as e:
            raise ValueError(f"Rosie could not load her tools ({type(e).__name__}), so nothing ran.") from e
    token = secrets.token_urlsafe(8)
    actions._pending[token] = {"kind": kind, "summary": str(payload.get("summary") or "An action"), "payload": body, "at": time.time()}
    return actions.confirm(token)


def approve_action(payload):
    jid, n = payload.get("job"), payload.get("n")
    if jid is None:
        return _run_action(payload)
    with _lock, _db() as c:
        job = _fetch(c, jid)
        act = next((a for a in job["actions"] if a["n"] == n), None) if job else None
        if not act:
            raise ValueError("That job is gone, so nothing ran.")
        if act["state"] in ("running", "done", "error", "interrupted"):
            return {"status": "error", "message": "That action already ran or was started. It was not run again.", "summary": act["summary"]}
        if act["state"] != "waiting" or job["status"] != "needs_approval":
            raise ValueError("That job is no longer waiting, so nothing ran.")
        act["state"] = "running"
        _set(c, jid, actions=job["actions"])
        _executing.add((jid, n))
    try:
        try:
            out = _run_action(payload)
        except ValueError:
            _record(jid, n, "waiting", "")
            raise
        failed = out.get("status") == "error"
        _record(jid, n, "error" if failed else "done", str(out.get("message") or "It did not work.") if failed else "Done.")
        return out
    finally:
        _executing.discard((jid, n))


def _record(jid, n, state, outcome):
    with _lock, _db() as c:
        job = _fetch(c, jid)
        if not job:
            return
        for a in job["actions"]:
            if a["n"] == n:
                a.update(state=state, outcome=outcome)
                if outcome and job["status"] == "needs_approval":
                    job["result"] = f"{job['result']}\n\n[Approved action: {a['summary']}. {outcome}]"[:MAX_RESULT]
        _set(c, jid, actions=job["actions"], result=job["result"])
        _settle(c, job)


def _settle(c, job):
    if job["status"] != "needs_approval" or any(a["state"] in ("waiting", "running") for a in job["actions"]):
        return
    mine = [a for a in job["actions"] if a.get("try") == job["attempts"]]
    notes = [f"{a['summary']}: {a['outcome']}" for a in mine if a["state"] != "done"]
    status = "failed" if any(a["state"] == "interrupted" for a in mine) else "done"
    _set(c, job["id"], status=status, finished=_stamp(), error="\n".join(notes)[:2000])
    job["status"] = status


def _reconcile():
    import proposals
    with _lock:
        with _db() as c:
            waiting = [_row(r) for r in c.execute("SELECT * FROM jobs WHERE status='needs_approval'")]
        for job in waiting:
            for a in job["actions"]:
                if a["state"] not in ("waiting", "running") or (job["id"], a["n"]) in _executing:
                    continue
                p = proposals.get(a["pid"])
                if not p or p["status"] == "dismissed":
                    if a["state"] == "waiting":
                        a.update(state="dismissed", outcome="You turned it down, so it did not run.")
                elif p["status"] in ("approved", "failed"):
                    a.update(state="interrupted", outcome="It may have run. Check before you ask for it again.")
            with _db() as c:
                _set(c, job["id"], actions=job["actions"])
                _settle(c, job)


def _sweep():
    with _lock, _db() as c:
        for r in c.execute("SELECT * FROM jobs WHERE status='running'").fetchall():
            if r["id"] != _current:
                _set(c, r["id"], status="failed", finished=_stamp(), error=RESTARTED)
                _inbox(_row(r), "Failed", RESTARTED)
        for r in c.execute("SELECT * FROM jobs WHERE status='needs_approval'").fetchall():
            job = _row(r)
            cut = [a for a in job["actions"] if a["state"] == "running" and (job["id"], a["n"]) not in _executing]
            for a in cut:
                a.update(state="interrupted", outcome=RESTARTED)
            if cut:
                _set(c, job["id"], actions=job["actions"])
                _settle(c, job)


def _agent_runner(prompt, chat_id, untrusted):
    import agent
    job = get(int(chat_id.rsplit("-", 1)[-1])) if re.fullmatch(r"queue-\d+", str(chat_id)) else None
    if job and job["once"]:
        agent.NO_REDO.add(chat_id)
    try:
        return agent.chat([], OUTSIDE_NOTE + prompt if untrusted else prompt, chat_id=chat_id, untrusted=untrusted)
    finally:
        agent.NO_REDO.discard(chat_id)
        agent.TURN_OUTSIDE.pop(chat_id, None)
        agent.TURN_ASK.pop(chat_id, None)


def _unfinished(reply):
    text = re.sub(r"^\(Agent Zero isn't answering.*?\)\s+(?=The language|My language|I got|I'm tuning)", "", reply, flags=re.S)
    if STILL_WORKING in text:
        return TOO_LONG
    if text.startswith(UNFINISHED):
        return f"She did not finish: {text[:300]}"
    return ""


def _finish(job, reply, pending):
    jid = job["id"]
    with _lock:
        with _db() as c:
            now = _fetch(c, jid)
        if not now or now["status"] != "running" or now["attempts"] != job["attempts"]:
            for p in pending:
                actions.cancel(p.get("token"))
            return
        why = _unfinished(reply)
        if why:
            for p in pending:
                actions.cancel(p.get("token"))
            if pending:
                why = f"{why}\nIt also asked to do this, which did not run: " + "; ".join(str(p.get("summary")) for p in pending)
            _close(jid, "failed", reply, why[:2000])
            _inbox(job, "Failed", why)
            return
        made = propose(pending, jid, f"workqueue:{jid}", f"queue:{jid}", start=len(now["actions"]))
        for a in made:
            a["try"] = job["attempts"]
        lost = "\n".join(f"{a['summary']}: {a['outcome']}" for a in made if a["state"] == "lost")
        status, error = "done", lost
        if any(a["state"] == "waiting" for a in made):
            status = "needs_approval"
        elif made:
            status, error = "failed", f"It wanted to do something, but Rosie could not ask you about it, so nothing ran.\n{lost}"
        _close(jid, status, reply, error[:2000], now["actions"] + made)
    _inbox(job, {"done": "Done", "needs_approval": "Needs your OK", "failed": "Failed"}[status], reply)


def _close(jid, status, result, error, acts=None):
    with _db() as c:
        extra = {} if acts is None else {"actions": acts}
        _set(c, jid, status=status, result=result[:MAX_RESULT], error=error,
             finished=None if status == "needs_approval" else _stamp(), **extra)


def _work(job):
    global _current, _last_error
    try:
        try:
            run = runner or _agent_runner
            reply, pending, _ = run(job["prompt"], job["chat_id"], job["source"] != "owner")
            _finish(job, str(reply or ""), list(pending or []))
        except Exception as e:
            why = f"It stopped with an error ({type(e).__name__}: {str(e)[:300]}). Check what was done before you run it again."
            with _lock, _db() as c:
                if (_fetch(c, job["id"]) or {}).get("status") == "running":
                    _set(c, job["id"], status="failed", finished=_stamp(), error=why)
                    _inbox(job, "Failed", why)
        jobs.mark("workqueue", True)
    except Exception as e:
        _last_error = f"The work queue hit a problem ({type(e).__name__})."
        jobs.mark("workqueue", False, f"{type(e).__name__}: {e}")
        log.warning("workqueue worker failed: %s: %s", type(e).__name__, e)
    finally:
        _current = None
        _busy.clear()


def _pick(cfg):
    with _db() as c:
        queued = [_row(r) for r in c.execute("SELECT * FROM jobs WHERE status='queued' ORDER BY position")]
    reasons = {}
    for job in queued:
        when = job["run_when"]
        if when not in reasons:
            reasons[when] = blocked_reason(None, cfg, when)
        if not reasons[when]:
            return job
    return None


def job(now, cfg):
    global _current, _last_error
    try:
        with _lock:
            _sweep()
            _reconcile()
            if not _busy.is_set():
                picked = _pick(cfg)
                if picked:
                    attempt = picked["attempts"] + 1
                    with _db() as c:
                        taken = c.execute("UPDATE jobs SET status='running', started=?, attempts=? WHERE id=? AND status='queued'",
                                          (_stamp(), attempt, picked["id"])).rowcount
                    if taken:
                        _current = picked["id"]
                        _busy.set()
                        threading.Thread(target=_work, args=({**picked, "attempts": attempt},), daemon=True, name="workqueue").start()
    except Exception as e:
        _last_error = f"The work queue hit a problem ({type(e).__name__})."
        jobs.mark("workqueue", False, f"{type(e).__name__}: {e}")
        log.warning("workqueue tick failed: %s: %s", type(e).__name__, e)
        return
    if _last_error:
        _last_error = ""
        jobs.mark("workqueue", True)


def describe(job, when="idle"):
    start = "as soon as I am free" if str(when or "").strip().lower() == "now" else "when you are away from the PC"
    return f"Do this job in the background {start}: {actions.visible(str(job or '').strip())}"


def tool_queue_add(job, when="idle", _confirmed=False):
    # board #4490 why-release-security
    when = str(when or "idle").strip().lower()
    try:
        if not _confirmed:
            job = _checked(job, when)
            return actions.queue_tool("queue_add", {"job": job, "when": when}, describe(job, when))
        made = add(job, when, "other")
    except ValueError as e:
        return {"error": str(e)}
    note = "It runs when the PC is idle." if made["run_when"] == "idle" else "It runs as soon as Rosie is free."
    return {"status": "queued", "id": made["id"], "title": made["title"], "run_when": made["run_when"], "note": note}


def tool_queue_list():
    keep = ("id", "title", "status", "run_when")
    return {"jobs": [{k: j[k] for k in keep} for j in list_(limit=30)], "summary": summary()}
