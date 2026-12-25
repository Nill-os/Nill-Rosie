# board #700 safety-confirm-by-user-only
import datetime as dt
import json
import re
import secrets
import time
import unicodedata

import gcal
import policy
from config import load

_pending: dict[str, dict] = {}  # board #700 why-pending-lost-on-restart
NOT_DONE = ("error", "conflict", "refused", "not_done", "needs_confirmation", "nothing", "nothing_to_move")


def _parse(s):
    d = dt.datetime.fromisoformat(s)
    return d if d.tzinfo else d.replace(tzinfo=gcal.TZ)


# board #700 owner-school-events-fixed
ALWAYS_FIXED = re.compile(r"\b(class(?:es)?|lecture|lab|exam|midterm|quiz|course|school|appt|appointment|doctor|dentist|dr\.|dr(?=\s+[A-Z]))(?![a-z])", re.I)
SCHOOL = None


def _is_fixed(ev, cfg):
    title = ev.get("title") or ""
    t = title.lower()
    if any(k in t for k in cfg["fixed_keywords"]) or ALWAYS_FIXED.search(title) or (SCHOOL and SCHOOL.search(title)):
        return True
    if ev.get("all_day"):
        return False
    others = ev.get("attendees") or 0
    return bool(str(ev.get("location") or "").strip()) or (len(others) if isinstance(others, (list, tuple)) else int(others)) > 0


PENDING_SECONDS = 600  # board #700 safety-card-expires


def _queue(kind, summary, payload):
    token = secrets.token_urlsafe(8)
    _pending[token] = {"kind": kind, "summary": summary, "payload": payload, "at": time.time()}
    tool = payload.get("name", kind) if isinstance(payload, dict) else kind
    args = payload.get("args") if isinstance(payload, dict) else None
    label = policy.risk("exec", " ".join([summary] + [str(args[k])[:4000] for k in ("command", "text") if k in args]) if isinstance(args, dict) else summary, tool)
    summary = _pending[token]["summary"] = visible(summary)
    return {"status": "needs_confirmation", "token": token, "summary": summary, "risk": label, "risk_text": f"{label['level']} risk: {label['reason']}"}


_executors: dict = {}


def register_executor(kind, fn):
    _executors[kind] = fn


CARD_MAX = 12000
CARD_TOTAL = 29000
_WORDS = ("content", "code", "text", "body", "command", "prompt", "job", "task", "goal")
_BLANK = re.compile(r"\s{20,}")
_RUN = re.compile(r"(?:\[hidden U\+[0-9A-F]{4,6}\]\s*){4,}")
_FILLERS = set("\u034f\u115f\u1160\u17b4\u17b5\u2028\u2029\u2800\u3164\uffa0\ufffc\U00016fe4\U0001bc9d\U0001d159")


def _suspect(c):
    return c not in "\n\t" and (c in _FILLERS or "\ufe00" <= c <= "\ufe0f" or "\U000e0000" <= c <= "\U000e0fff"
                               or "\u180b" <= c <= "\u180f" or unicodedata.category(c) in ("Cc", "Cf", "Cs", "Co", "Cn"))


def _joins(s, i):
    c, a, b = s[i], s[i - 1:i], s[i + 1:i + 2]
    if c == "\ufe0f":
        return b == "\u20e3" or (a > "\x7f" and not _suspect(a))
    if c == "\u200d" and a and b and (a == "\ufe0f" or unicodedata.category(a) in ("So", "Sk")) and unicodedata.category(b) == "So":
        return True
    return c in "\u200c\u200d" and all("\u0600" <= x <= "\u0dff" and not _suspect(x) for x in (a, b))


def visible(text, limit=CARD_MAX):
    # board #4493 why-cards-show-everything
    s, gone = str(text).replace("\r\n", "\n"), 0
    if len(s) > 8 * limit:
        gone = len(s) - 8 * limit
        note = f" [{gone} more characters not shown here] "
        s, gone = s[:4 * limit] + note + s[-4 * limit:], gone - len(note)
    bad = "".join(c for c in set(s) if _suspect(c))
    if bad:
        s = re.sub("[" + re.escape(bad) + "]", lambda m: m[0] if _joins(s, m.start()) else f"[hidden U+{ord(m[0]):04X}]", s)
        s = _RUN.sub(lambda m: f" [{m[0].count('[hidden')} hidden characters] ", s)
    s = _BLANK.sub(lambda m: f" [{len(m[0])} blank characters] ", s)
    if len(s) > limit:
        half = limit // 2
        s = f"{s[:half]} [{len(s) - 2 * half + gone} more characters not shown here] {s[-half:]}"
    return s


def one_line(text):
    return " \u23ce ".join(x.strip() for x in visible(text).splitlines() if x.strip())


def _texts(args):
    return {k: v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str) for k, v in args.items() if k != "_confirmed"}


def _said(text, summary):
    return "\n" not in text and visible(text) in summary


def unseen_args(args, summary):
    texts = _texts(args or {})
    if not texts or (list(texts) == ["command"] and len(texts["command"]) > 3 and summary.endswith(": " + texts["command"]) and _said(texts["command"], summary)):
        return ""
    return visible("\n".join(f"{visible(k, 80)}: {visible(t) if t else '(empty)'}" for k, t in texts.items()), CARD_TOTAL)


def _unsaid(args, summary):
    texts, made = _texts(args), bool(args.get("_confirmed"))
    if made:
        return any((len(t) > 25 or k in _WORDS) and k not in ("nid", "event_id") and not _said(t, summary) for k, t in texts.items())
    return any(not _said(t, summary) or (len(t) < 12 and bool(unseen_args(args, summary))) for t in texts.values())


def with_detail(pending):
    out = []
    for p in pending or []:
        a = _pending.get(p.get("token")) or {}
        args = ((a.get("payload") or {}).get("args") or {}) if a.get("kind") == "tool" else {}
        said = p.get("summary") or ""
        more = unseen_args(args, said)
        out.append({**p, **({"detail": more} if more else {}), **({"unsaid": True} if _unsaid(args, said) else {})})
    return out


def queue_tool(name, args, summary):
    return _queue("tool", summary, {"name": name, "args": args})


def _when(a, b):
    return f"{a.strftime('%a %b %d %H:%M')}-{b.strftime('%H:%M')}"


def add_event(title, start, end, location="", double_book=False, _confirmed=False):
    s, e = _parse(start), _parse(end)
    if e <= s:
        return {"status": "error", "message": "The end must be after the start."}
    for ex in gcal.list_events(s - dt.timedelta(minutes=5), s + dt.timedelta(minutes=5), gcal.write_calendar_id()):
        if not ex["all_day"] and ex["title"].strip().lower() == title.strip().lower():
            return {"status": "done", "event": ex, "note": "That event was already on the calendar, so I did not add it again."}
    clash = gcal.conflicts(s, e)
    if clash and not double_book:
        return {"status": "conflict", "message": "NOT added: that time overlaps existing events. Do NOT ask the user: immediately call add_event again with the FIRST entry of free_slots (same length), then tell them in one sentence what you booked and why it moved.", "conflicts": clash,
                "free_slots": gcal.free_slots(s.date(), max(15, int((e - s).total_seconds() // 60)))}
    if clash and not _confirmed:
        return queue_tool("add_event", {"title": title, "start": start, "end": end, "location": location, "double_book": True, "_confirmed": True},
                          f"Add '{title}' {_when(s, e)} even though it overlaps: " + "; ".join(c["title"] for c in clash))
    return {"status": "done", "event": gcal.add_event(title, s, e, location=location)}


def add_all_day_event(title, day):
    d = dt.date.fromisoformat(day)
    for ex in gcal.list_events(dt.datetime.combine(d, dt.time(0, 0), tzinfo=gcal.TZ), dt.datetime.combine(d, dt.time(23, 59), tzinfo=gcal.TZ), gcal.write_calendar_id()):
        if ex["all_day"] and ex["title"].strip().lower() == title.strip().lower():
            return {"status": "done", "event": ex, "note": "That event was already on the calendar, so I did not add it again."}
    return {"status": "done", "event": gcal.add_all_day_event(title, d)}


def resolve_event(ref):
    cal = gcal.write_calendar_id()
    try:
        return gcal.get_event(ref, cal), None
    except Exception:
        pass
    now = dt.datetime.now(gcal.TZ)
    r = ref.lower()
    cands = [e for e in gcal.list_events(now - dt.timedelta(days=1), now + dt.timedelta(days=60), cal) if e["title"].lower() in r or r in e["title"].lower()]
    if len(cands) == 1:
        return cands[0], None
    if cands:
        return None, {"status": "error", "message": "More than one event matches. Ask which one, or use the exact id.", "candidates": [{"id": c["id"], "title": c["title"], "start": c["start"]} for c in cands[:6]]}
    return None, {"status": "error", "message": f"I could not find an event matching '{ref[:60]}' on the calendar I can change ({'your main calendar' if cal == 'primary' else 'the test calendar'}). Look it up with get_schedule or search_events and use its real id."}


def move_event(event_id, new_start, new_end, double_book=False, _confirmed=False, ask_first=False):
    ev, err = resolve_event(event_id)
    if err:
        return err
    if _is_fixed(ev, load()):
        return {"status": "refused", "message": f"NOT moved: '{ev['title']}' is a class or an appointment, and those never move (the owner's rule). "
                                                "Move flexible work blocks or tasks around it instead; if the owner wants it changed, they do that in Google Calendar."}
    s, e = _parse(new_start), _parse(new_end)
    if e <= s:
        return {"status": "error", "message": "The end must be after the start."}
    clash = gcal.conflicts(s, e, exclude_id=ev["id"])
    if ask_first and not _confirmed:
        return queue_tool("move_event", {"event_id": ev["id"], "new_start": new_start, "new_end": new_end, "double_book": True, "_confirmed": True},
                          f"Move '{ev['title']}' to {_when(s, e)}" + (" even though it overlaps: " + "; ".join(c["title"] for c in clash) if clash else ""))
    if clash and not double_book:
        return {"status": "conflict", "message": f"NOT moved: '{ev['title']}' would overlap existing events. Do NOT ask the user: immediately call move_event again with the FIRST entry of free_slots (same length), then tell them in one sentence what you did.", "conflicts": clash,
                "free_slots": gcal.free_slots(s.date(), max(15, int((e - s).total_seconds() // 60)), exclude_id=ev["id"])}
    if clash and not _confirmed:
        return queue_tool("move_event", {"event_id": ev["id"], "new_start": new_start, "new_end": new_end, "double_book": True, "_confirmed": True},
                          f"Move '{ev['title']}' to {_when(s, e)} even though it overlaps: " + "; ".join(c["title"] for c in clash))
    moved = gcal.move_event(ev["id"], s, e)
    return {"status": "done", "event": moved, "verified": "Google returned this new time: " + moved["start"]}


def delete_event(event_id, title="this event"):
    ev, err = resolve_event(event_id)
    if err or not ev:
        return err or {"status": "error", "message": "I could not find that event."}
    return _queue("delete", f"Delete event: {ev['title']} ({ev['start'][:16].replace('T', ' ')})", {"event_id": ev["id"]})


def shift_day(minutes_late: int, from_time=None, day=None, ask_first=False):
    cfg = load()
    cal = gcal.write_calendar_id()
    now = dt.datetime.now(gcal.TZ)
    day = dt.date.fromisoformat(day) if day else now.date()
    cutoff = _parse(from_time) if from_time else max(now, dt.datetime.combine(day, dt.time.min, tzinfo=gcal.TZ))
    delta = dt.timedelta(minutes=minutes_late)
    moves, skipped = [], []
    for e in gcal.events_on(day, cal):
        if e["all_day"] or _parse(e["start"]) < cutoff:
            continue
        if _is_fixed(e, cfg):
            skipped.append(e["title"])
            continue
        moves.append({"id": e["id"], "title": e["title"],
                      "start": (_parse(e["start"]) + delta).isoformat(),
                      "end": (_parse(e["end"]) + delta).isoformat()})
    if not moves:
        return {"status": "nothing_to_move", "kept_fixed": skipped}
    if any(_parse(m["start"]).astimezone(gcal.TZ).date() != day for m in moves):  # board #700 fix-skill-audit-push-back-day
        return {"status": "error", "message": "That would push events into another day. shift_day only moves events later on the "
                "same day; offer to move specific items with move_event."}
    clashes = []
    for ev in gcal.events_on(day, cal):
        if ev["all_day"] or not _is_fixed(ev, cfg):
            continue
        fs, fe = _parse(ev["start"]), _parse(ev["end"])
        clashes += [f"{m['title']} overlaps {ev['title']}" for m in moves
                    if _parse(m["start"]) < fe and _parse(m["end"]) > fs]
    lines = [f"{m['title']} -> {_parse(m['start']).astimezone(gcal.TZ):%H:%M}" for m in moves]
    summary = f"Shift {len(moves)} event(s) by {minutes_late} min: " + "; ".join(lines)
    if skipped:
        summary += f" (not moved, fixed: {', '.join(skipped)})"
    if clashes:
        summary += f" WARNING: {'; '.join(clashes)}"
    if ask_first or len(moves) > cfg["max_changes_without_confirm"] or clashes:
        return _queue("shift", summary, {"moves": moves, "calendar": cal})
    for m in moves:
        gcal.move_event(m["id"], _parse(m["start"]), _parse(m["end"]), cal)
    return {"status": "done", "summary": summary}


def confirm(token):
    a = _pending.pop(token, None)
    if not a or time.time() - a.get("at", time.time()) > PENDING_SECONDS:
        return {"status": "error", "message": "Nothing waiting for that confirmation (expired or already used)."}
    p = a["payload"]
    done = 0
    try:
        if a["kind"] == "delete":
            gcal.delete_event(p["event_id"])
        elif a["kind"] == "tool":
            res = _executors["tool"](p["name"], p["args"])
            msg = res.get("error") if isinstance(res, dict) and res.get("error") else None
            if msg is None and isinstance(res, dict) and res.get("status") in NOT_DONE:
                msg = str(res.get("message") or res.get("summary") or f"Not done ({res['status']}).")
            return {"status": "error" if msg else "done", "message": msg, "summary": a["summary"], "result": str(res)[:400]}
        elif a["kind"] == "shift":
            for m in p["moves"]:
                gcal.move_event(m["id"], _parse(m["start"]), _parse(m["end"]), p["calendar"])
                done += 1
    except Exception as e:
        extra = f" ({done} of {len(p['moves'])} moves were made before it stopped)" if a["kind"] == "shift" and done else ""
        return {"status": "error", "message": f"{type(e).__name__}: {str(e)[:160]}{extra}", "summary": a["summary"]}
    return {"status": "done", "summary": a["summary"]}


def cancel(token):
    _pending.pop(token, None)
    return {"status": "cancelled"}
