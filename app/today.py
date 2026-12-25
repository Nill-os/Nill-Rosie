import datetime as dt
import json
import threading
import time

from fastapi import APIRouter

import config
import gcal
import gmail
import hub
import inbox
import mailwatch
import plat
import proposals
import tasks
import workflows

router = APIRouter()
TIMEOUT = 4.0
MAX_STUCK = 3
ROWS = 8
MAIL_STALE = dt.timedelta(hours=24)
_running: dict[str, list] = {}
_lock = threading.Lock()


class Unavailable(Exception):
    pass


def _greeting(now):
    name = str(config.load().get("owner_name") or "").split()
    return {"date": now.date().isoformat(), "weekday": f"{now:%A}", "first_name": name[0] if name else ""}


def _event(e):
    return {"time": "" if e["all_day"] else e["start"][11:16], "end": "" if e["all_day"] else e["end"][11:16],
            "title": e["title"], "all_day": e["all_day"]}


def _calendar(now):
    events = gcal.events_on(now.date())
    timed = [e for e in events if not e["all_day"]]
    stamp = now.isoformat()
    current = next((e for e in timed if e["start"] <= stamp < e["end"]), None)
    upcoming = next((e for e in timed if e["start"] > stamp), None)
    return {"now_next": {"current": _event(current) if current else None, "next": _event(upcoming) if upcoming else None},
            "agenda": [_event(e) for e in events]}


def _tomorrow(now):
    events = gcal.events_on(now.date() + dt.timedelta(days=1))
    first = next((e for e in events if not e["all_day"]), events[0] if events else None)
    return _event(first) if first else None


def _tasks(now):
    today = [t for t in tasks.list_for(now.date().isoformat()) if not t["done"]]
    late = tasks.overdue()
    return {name: {"count": len(rows), "rows": [hub._task(t) for t in rows[:ROWS]]} for name, rows in (("today", today), ("overdue", late))}


def _reminders(now):
    until = now + dt.timedelta(hours=24)
    out = []
    for r in inbox.list_reminders():
        due = dt.datetime.fromisoformat(r["due"])
        if (due if due.tzinfo else due.replace(tzinfo=now.tzinfo)) <= until:
            out.append({"id": r["id"], "due": r["due"], "text": r["text"]})
    return out


def _mail_stale(now):
    last = mailwatch.last_check()
    if not last or not config.load().get("mail_on"):
        return ""
    t = dt.datetime.fromisoformat(last)
    return f"{t:%B} {t.day}, {t.year}" if now.replace(tzinfo=None) - t > MAIL_STALE else ""


def _mail(now):
    if not gmail.accounts():
        raise Unavailable("No Gmail account is connected.")
    since = _mail_stale(now)
    if since:
        name = gmail.accounts()[0]["name"]
        raise Unavailable(f"Mail was last checked on {since}. If the Gmail login expired, {plat.google_login(name)} to sign in again.")
    keep = ("account", "id", "sender_name", "subject", "summary", "link", "importance")
    reply = [{k: m.get(k, "") for k in keep} for m in mailwatch.list_items() if m["needs_reply"] and not m["suspicious"]]
    flagged = sum(1 for i in inbox.list_items(200) if i["kind"] == "mail" and not i["read"])
    return {"need_reply": reply[:6], "unread_flagged": flagged, "last_check": mailwatch.last_check()}


def _approvals(now):
    return [{k: p[k] for k in ("id", "kind", "title", "detail")} for p in proposals.list_("pending")]


def _optional(name):
    try:
        module = __import__(name)
    except ModuleNotFoundError as e:
        if e.name == name:
            return None
        raise
    return module.summary()


def _calls(now):
    try:
        return _optional("calls")
    except ValueError as e:
        raise Unavailable(str(e))


def _queue(now):
    return _optional("workqueue")


def _loaders():
    out = {"greeting": (("greeting",), _greeting), "calendar": (("now_next", "agenda"), _calendar), "tomorrow_first": (("tomorrow_first",), _tomorrow),
           "tasks": (("tasks",), _tasks), "reminders": (("reminders",), _reminders), "mail": (("mail",), _mail),
           "approvals": (("approvals",), _approvals), "calls": (("calls",), _calls), "queue": (("queue",), _queue)}
    return out


def _reason(e):
    if isinstance(e, (Unavailable, gcal.LoginExpired, gmail.MailLoginExpired)):
        return str(e)
    return f"This didn't load ({type(e).__name__})."


def _start(name, fn, now):
    box = {}

    def run():
        try:
            value = fn(now)
            json.dumps(value, allow_nan=False)
            box["value"] = value
        except BaseException as e:
            box["error"] = _reason(e)

    with _lock:
        alive = [t for t in _running.get(name, []) if t.is_alive()]
        _running[name] = alive
        if len(alive) >= MAX_STUCK:
            return None, {"error": "Still waiting on earlier loads."}
        thread = threading.Thread(target=run, daemon=True, name=f"today-{name}")
        alive.append(thread)
        thread.start()
    return thread, box


def build():
    now = workflows.now()
    started = [(name, keys, *_start(name, fn, now)) for name, (keys, fn) in _loaders().items()]
    deadline = time.monotonic() + TIMEOUT
    out, errors = {}, {}
    for name, keys, thread, box in started:
        if thread:
            thread.join(max(0.0, deadline - time.monotonic()))
        done = dict(box)
        if "value" not in done:
            why = done.get("error") or f"This took longer than {TIMEOUT:g} seconds."
            for key in keys:
                out[key], errors[key] = None, why
        elif len(keys) == 1:
            out[keys[0]] = done["value"]
        else:
            out.update({key: done["value"][key] for key in keys})
    return {**out, "errors": errors}


@router.get("/api/today")
def today():
    return build()
