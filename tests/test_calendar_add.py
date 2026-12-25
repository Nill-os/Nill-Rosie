import datetime as dt
import hashlib
import hmac

import pytest
from fastapi.testclient import TestClient

import gcal
import server
import workflows


@pytest.fixture
def client():
    server.SECRETS.mkdir(parents=True, exist_ok=True)
    (server.SECRETS / "session_key").write_text("testkey-0123456789abcdef0123456789abcdef")
    c = TestClient(server.app)
    c.cookies.set("assistant_session", hmac.new(b"testkey-0123456789abcdef0123456789abcdef", b"assistant-ok", hashlib.sha256).hexdigest())
    return c


@pytest.fixture
def calendar(monkeypatch):
    class Cal:
        added, clash = [], []
    monkeypatch.setattr(gcal, "write_calendar_id", lambda: "test")
    monkeypatch.setattr(gcal, "list_events", lambda *a, **k: [])
    monkeypatch.setattr(gcal, "conflicts", lambda *a, **k: list(Cal.clash))
    monkeypatch.setattr(gcal, "free_slots", lambda *a, **k: [])
    monkeypatch.setattr(gcal, "add_event", lambda title, s, e, **k: Cal.added.append(title) or {"id": "1", "title": title})
    return Cal


BODY = {"title": "Dentist", "date": "2027-01-05", "start": "14:00", "end": "15:00"}
CLASS = {"title": "Math class", "start": "2027-01-05T14:30:00-08:00", "end": "2027-01-05T15:30:00-08:00"}


def test_a_clash_is_refused_and_named(client, calendar):
    calendar.clash = [CLASS]
    r = client.post("/api/calendar/event", json=BODY)
    assert r.status_code == 409 and not calendar.added
    assert r.json()["conflicts"] == [CLASS]
    assert r.json()["error"] == "Not added. That time overlaps: Math class (14:30 to 15:30)."


def test_add_anyway_books_it(client, calendar):
    calendar.clash = [CLASS]
    r = client.post("/api/calendar/event", json={**BODY, "double_book": True})
    assert r.status_code == 200 and calendar.added == ["Dentist"] and r.json()["status"] == "done"


def test_a_free_time_is_added(client, calendar):
    r = client.post("/api/calendar/event", json=BODY)
    assert r.status_code == 200 and calendar.added == ["Dentist"]


def test_multi_day_events_show_on_every_day_they_cover(client, monkeypatch):
    today = dt.date(2027, 1, 5)
    monkeypatch.setattr(workflows, "today", lambda: today)
    evs = [{"id": "a", "title": "Winter break", "all_day": True, "start": "2027-01-04", "end": "2027-01-07", "location": ""},
           {"id": "t", "title": "Trip", "all_day": False, "start": "2027-01-05T18:00:00-08:00", "end": "2027-01-07T09:00:00-08:00", "location": ""},
           {"id": "l", "title": "Late show", "all_day": False, "start": "2027-01-05T22:00:00-08:00", "end": "2027-01-06T00:00:00-08:00", "location": ""}]
    monkeypatch.setattr(gcal, "list_events", lambda *a, **k: evs)
    days = client.get("/api/calendar?days=3").json()["days"]
    shown = [{(e["title"], e["all_day"], e["start"], e["end"]) for e in d["events"]} for d in days]
    assert shown[0] == {("Winter break", True, "", ""), ("Trip", False, "18:00", ""), ("Late show", False, "22:00", "")}
    assert shown[1] == {("Winter break", True, "", ""), ("Trip", True, "", "")}
    assert shown[2] == {("Trip", False, "00:00", "09:00")}
