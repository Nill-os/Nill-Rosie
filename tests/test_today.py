import datetime as dt
import hashlib
import hmac
import sys
import threading
import time
import types

import pytest
from fastapi.testclient import TestClient

import config
import gcal
import gmail
import inbox
import mailwatch
import proposals
import tasks
import today
import workflows

KEY = "testkey-0123456789abcdef0123456789abcdef"
NOW = dt.datetime(2026, 12, 24, 12, 0, tzinfo=gcal.TZ)


def event(day, start, end, title):
    return {"title": title, "start": f"{day}T{start}:00", "end": f"{day}T{end}:00", "all_day": False, "location": ""}


def calendar(day):
    d = day.isoformat()
    if day == NOW.date():
        return [{"title": "Holiday", "start": d, "end": d, "all_day": True, "location": ""},
                {**event(d, "11:00", "13:00", "Now thing"), "start": f"{d}T11:00:00-08:00", "end": f"{d}T13:00:00-08:00"},
                {**event(d, "15:00", "16:00", "Later thing"), "start": f"{d}T15:00:00-08:00", "end": f"{d}T16:00:00-08:00"}]
    return [event(d, "09:00", "10:00", "Tomorrow thing"), event(d, "11:00", "12:00", "Second")]


@pytest.fixture
def quiet(monkeypatch):
    monkeypatch.setattr(workflows, "now", lambda: NOW)
    monkeypatch.setattr(gcal, "events_on", calendar)
    monkeypatch.setattr(gmail, "accounts", lambda: [{"name": "main", "email": "a@example.com"}])
    monkeypatch.setattr(mailwatch, "list_items", lambda *a, **k: [])
    monkeypatch.setitem(sys.modules, "calls", None)
    monkeypatch.setitem(sys.modules, "workqueue", None)
    monkeypatch.setattr(today, "_running", {})
    config.save({**config.load(), "owner_name": "Sam Example"})


def test_a_full_day(quiet, monkeypatch):
    for n in range(10):
        tasks.add(f"today {n}", NOW.date().isoformat())
    tasks.add("old", "2000-01-01")
    monkeypatch.setattr(tasks, "_today", lambda: NOW.date().isoformat())
    with inbox._db() as c:
        for text, due in (("soon", NOW + dt.timedelta(hours=2)), ("late", NOW + dt.timedelta(hours=30))):
            c.execute("INSERT INTO reminders(due,text,created) VALUES(?,?,?)", (due.isoformat(timespec="minutes"), text, "x"))
    base = {"account": "main", "sender_name": "S", "subject": "s", "summary": "m", "link": "l", "importance": "high", "needs_reply": 1, "suspicious": 0, "snippet": "hidden"}
    rows = [{**base, "id": str(n)} for n in range(8)] + [{**base, "id": "bad", "suspicious": 1}, {**base, "id": "no", "needs_reply": 0}]
    monkeypatch.setattr(mailwatch, "list_items", lambda *a, **k: rows)
    inbox.add("mail", "flagged", key="mail:main:1")
    inbox.add("proposal", "not mail")
    proposals.add("task", "Do a thing", {"title": "x"}, detail="why")
    d = today.build()
    assert d["errors"] == {}
    assert d["greeting"] == {"date": "2026-12-24", "weekday": "Thursday", "first_name": "Sam"}
    assert d["now_next"]["current"]["title"] == "Now thing" and d["now_next"]["next"]["title"] == "Later thing"
    assert [e["title"] for e in d["agenda"]] == ["Holiday", "Now thing", "Later thing"]
    assert d["tomorrow_first"]["title"] == "Tomorrow thing" and d["tomorrow_first"]["time"] == "09:00"
    assert d["tasks"]["today"]["count"] == 10 and len(d["tasks"]["today"]["rows"]) == 8 and d["tasks"]["overdue"]["count"] == 1
    assert [r["text"] for r in d["reminders"]] == ["soon"]
    assert len(d["mail"]["need_reply"]) == 6 and d["mail"]["unread_flagged"] == 1 and "snippet" not in d["mail"]["need_reply"][0]
    (a,) = d["approvals"]
    assert set(a) == {"id", "kind", "title", "detail"} and a["title"] == "Do a thing"
    assert d["calls"] is None and d["queue"] is None


def test_one_section_raising_and_one_hanging(quiet, monkeypatch):
    release = threading.Event()

    def stuck(day):
        if day == NOW.date():
            release.wait(20)
        return calendar(day)

    def broken(*a, **k):
        raise RuntimeError("secret path /x/y")

    monkeypatch.setattr(today, "TIMEOUT", 1.5)
    monkeypatch.setattr(gcal, "events_on", stuck)
    monkeypatch.setattr(tasks, "list_for", broken)
    try:
        start = time.monotonic()
        d = today.build()
        assert time.monotonic() - start < 6
        assert d["tasks"] is None and d["now_next"] is None and d["agenda"] is None
        assert set(d["errors"]) == {"tasks", "now_next", "agenda"}
        assert "longer than" in d["errors"]["agenda"] and "secret" not in d["errors"]["tasks"]
        assert d["tomorrow_first"]["title"] == "Tomorrow thing" and d["reminders"] == [] and d["approvals"] == []
        for _ in range(5):
            d = today.build()
        assert d["agenda"] is None and len(today._running["calendar"]) <= today.MAX_STUCK
    finally:
        release.set()


def test_mail_that_has_not_been_checked_for_a_day_is_an_error_not_an_empty_list(quiet, monkeypatch):
    def checked(ago):
        monkeypatch.setattr(mailwatch, "last_check", lambda: (NOW.replace(tzinfo=None) - ago).isoformat(timespec="seconds"))
        return today.build()

    config.save({**config.load(), "mail_on": True})
    d = checked(dt.timedelta(days=31))
    then = (NOW - dt.timedelta(days=31))
    assert d["mail"] is None
    assert f"last checked on {then:%B} {then.day}, {then.year}" in d["errors"]["mail"] and "main" in d["errors"]["mail"]
    assert checked(dt.timedelta(hours=23))["mail"] == {"need_reply": [], "unread_flagged": 0, "last_check": mailwatch.last_check()}
    config.save({**config.load(), "mail_on": False})
    assert checked(dt.timedelta(days=31))["mail"] is not None


def test_an_expired_login_and_no_mail_account_are_errors_not_empty(quiet, monkeypatch):
    def expired(day):
        raise gcal.LoginExpired("Google login expired.")

    monkeypatch.setattr(gcal, "events_on", expired)
    monkeypatch.setattr(gmail, "accounts", lambda: [])
    d = today.build()
    assert d["agenda"] is None and d["tomorrow_first"] is None and d["mail"] is None
    assert d["errors"]["agenda"] == "Google login expired." and "Gmail" in d["errors"]["mail"]


def test_calls_and_queue_are_used_when_present_and_reported_when_broken(quiet, monkeypatch):
    calls = types.ModuleType("calls")
    calls.summary = lambda: {"missed": 2}
    queue = types.ModuleType("workqueue")

    def boom():
        raise ModuleNotFoundError("nope", name="something_else")

    queue.summary = boom
    monkeypatch.setitem(sys.modules, "calls", calls)
    monkeypatch.setitem(sys.modules, "workqueue", queue)
    d = today.build()
    assert d["calls"] == {"missed": 2} and d["queue"] is None and set(d["errors"]) == {"queue"}
    calls.summary = lambda: {"bad": object()}
    d = today.build()
    assert d["calls"] is None and "calls" in d["errors"]


def test_a_call_service_that_is_not_set_up_says_so(quiet, monkeypatch):
    calls = types.ModuleType("calls")

    def unset():
        raise ValueError("The call service isn't set up.")

    calls.summary = unset
    monkeypatch.setitem(sys.modules, "calls", calls)
    d = today.build()
    assert d["calls"] is None and d["errors"] == {"calls": "The call service isn't set up."}


def test_a_broken_import_inside_calls_is_not_read_as_missing(quiet, tmp_path, monkeypatch):
    (tmp_path / "broken").mkdir()
    (tmp_path / "broken" / "calls.py").write_text("import not_a_real_module_here\n")
    monkeypatch.syspath_prepend(str(tmp_path / "broken"))
    monkeypatch.delitem(sys.modules, "calls")
    d = today.build()
    assert d["calls"] is None and "calls" in d["errors"]


def test_the_route_needs_a_login(quiet, tmp_path, monkeypatch):
    import server
    (tmp_path / "secrets").mkdir(exist_ok=True)
    (tmp_path / "secrets" / "session_key").write_text(KEY)
    monkeypatch.setattr(server, "SECRETS", tmp_path / "secrets")
    c = TestClient(server.app)
    assert c.get("/api/today").status_code == 401
    c.cookies.set("assistant_session", hmac.new(KEY.encode(), b"assistant-ok", hashlib.sha256).hexdigest())
    assert c.get("/api/today").json()["greeting"]["first_name"] == "Sam"
