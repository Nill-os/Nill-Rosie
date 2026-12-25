import datetime as dt
import os
import re
import sqlite3
import subprocess
from pathlib import Path

import config
import gcal
import pc_tools
import when

DB = Path(__file__).resolve().parent.parent / "data" / "inbox.db"


def _db():
    DB.parent.mkdir(exist_ok=True)
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    c.execute("""CREATE TABLE IF NOT EXISTS items (id INTEGER PRIMARY KEY AUTOINCREMENT, created TEXT NOT NULL, kind TEXT NOT NULL,
                 title TEXT NOT NULL, body TEXT NOT NULL DEFAULT '', link TEXT NOT NULL DEFAULT '', read INTEGER NOT NULL DEFAULT 0, key TEXT UNIQUE)""")
    c.execute("""CREATE TABLE IF NOT EXISTS reminders (id INTEGER PRIMARY KEY AUTOINCREMENT, due TEXT NOT NULL, text TEXT NOT NULL,
                 created TEXT NOT NULL, fired INTEGER NOT NULL DEFAULT 0)""")
    return c


def _now():
    return dt.datetime.now(gcal.TZ)


def _in_quiet(now: dt.datetime, cfg) -> bool:
    f, t = cfg["quiet_from"], cfg["quiet_to"]
    cur = now.strftime("%H:%M")
    return (f <= cur or cur < t) if f > t else (f <= cur < t)


def notify_desktop(title: str, body: str = "") -> bool:
    if os.name == "nt":
        import plat
        return plat.notify(title, body)
    env = pc_tools.gui_env()
    if not env:
        return False
    try:
        r = subprocess.run(["notify-send", "-a", "Assistant", "-u", "normal", "-t", "20000", title[:120], body[:300]],
                           env={**os.environ, **env}, capture_output=True, timeout=6)
        return r.returncode == 0
    except Exception:
        return False


def add(kind, title, body="", link="", key=None, force_desktop=False, now=None, desktop=True):
    # board #735 why-reminders-pop-quiet
    cfg = config.load()
    with _db() as c:
        cur = c.execute("INSERT OR IGNORE INTO items(created,kind,title,body,link,key) VALUES(?,?,?,?,?,?)",
                        (_now().isoformat(timespec="seconds"), kind, title.strip()[:160], body.strip()[:600], link, key))
        new_id = cur.lastrowid if cur.rowcount else None
    if new_id and desktop and cfg["desktop_notify"] and (force_desktop or not _in_quiet(now or _now(), cfg)):
        notify_desktop(title, body)
    return new_id


def list_items(limit=60):
    with _db() as c:
        return [dict(r) for r in c.execute("SELECT id,created,kind,title,body,link,read FROM items ORDER BY id DESC LIMIT ?", (limit,))]


def unread_count() -> int:
    with _db() as c:
        return c.execute("SELECT COUNT(*) n FROM items WHERE read=0").fetchone()["n"]


def mark_read(item_id=None):
    with _db() as c:
        if item_id is None:
            c.execute("UPDATE items SET read=1")
        else:
            c.execute("UPDATE items SET read=1 WHERE id=?", (item_id,))


def mark_read_key(key):
    with _db() as c:
        c.execute("UPDATE items SET read=1 WHERE key=?", (key,))


def delete_item(item_id):
    with _db() as c:
        c.execute("DELETE FROM items WHERE id=?", (item_id,))


def clear_read():
    with _db() as c:
        c.execute("DELETE FROM items WHERE read=1")


def parse_when(text: str, now: dt.datetime | None = None) -> dt.datetime:
    return when.moment(text, now or _now())


def add_reminder(text: str, when: str):
    due = parse_when(when)
    with _db() as c:
        cur = c.execute("INSERT INTO reminders(due,text,created) VALUES(?,?,?)", (due.isoformat(timespec="minutes"), text.strip()[:200], _now().isoformat(timespec="seconds")))
        rid = cur.lastrowid
    return {"status": "reminder set", "id": rid, "text": text.strip(), "due": due.strftime("%A %Y-%m-%d %H:%M")}


def list_reminders(include_fired=False):
    with _db() as c:
        q = "SELECT id,due,text,fired FROM reminders" + ("" if include_fired else " WHERE fired=0") + " ORDER BY due LIMIT 50"
        return [dict(r) for r in c.execute(q)]


def cancel_reminder(rid):
    with _db() as c:
        if str(rid).isascii() and str(rid).isdigit():
            n = c.execute("DELETE FROM reminders WHERE id=? AND fired=0", (int(rid),)).rowcount
            return {"status": "cancelled", "id": int(rid)} if n else {"error": "No waiting reminder has that id (it may already have gone off)."}
        hits = c.execute("SELECT id,text FROM reminders WHERE fired=0 AND text LIKE ?", (f"%{rid}%",)).fetchall()
        if len(hits) == 1:
            c.execute("DELETE FROM reminders WHERE id=?", (hits[0]["id"],))
            return {"status": "cancelled", "id": hits[0]["id"], "text": hits[0]["text"]}
        return {"error": "No single reminder matches." if not hits else "More than one matches; ask which.", "matches": [dict(h) for h in hits]}


def due_reminders(now: dt.datetime):
    with _db() as c:
        rows = [dict(r) for r in c.execute("SELECT id,due,text FROM reminders WHERE fired=0 ORDER BY due")]
    out = []
    for r in rows:  # board #735 why-compare-real-moments
        try:
            due = dt.datetime.fromisoformat(r["due"])
        except ValueError:
            continue
        if (due if due.tzinfo else due.replace(tzinfo=now.tzinfo)) <= now:
            out.append(r)
    return out


def mark_fired(rid):
    with _db() as c:
        c.execute("UPDATE reminders SET fired=1 WHERE id=?", (rid,))
