import datetime as dt

import briefs
import gcal

DAY = dt.date(2026, 12, 25)


def ev(title, start, end, all_day=False):
    return {"id": title, "title": title, "start": start, "end": end, "all_day": all_day, "calendar": "Personal", "location": ""}


EVENTS = [ev("Trip", "2026-12-24", "2026-12-27", True),
          ev("Dentist", "2026-12-25T14:00:00-08:00", "2026-12-25T15:00:00-08:00"),
          ev("Class", "2026-12-25T14:30:00-08:00", "2026-12-25T15:30:00-08:00"),
          ev("Dinner", "2026-12-25T15:30:00-08:00", "2026-12-25T17:00:00-08:00")]


def test_brief_shows_all_day_events_and_overlaps(monkeypatch):
    monkeypatch.setattr(gcal, "events_on", lambda day: list(EVENTS))
    text = briefs.build_text(DAY)
    assert "- All day: Trip" in text
    assert "4 events" in text
    assert "- Dentist (14:00 to 15:00) and Class (14:30 to 15:30)" in text
    assert "and Dinner" not in text


def test_brief_does_not_call_the_day_open_when_the_calendar_failed(monkeypatch):
    def fail(day):
        raise gcal.LoginExpired("Google login expired. Log in again in Settings.")

    monkeypatch.setattr(gcal, "events_on", fail)
    text = briefs.build_text(DAY)
    assert "Your day is open" not in text
    assert "calendar not checked" in text
    assert "Google login expired" in text


def test_milestone_needs_a_title():
    import hub
    import projects

    pid = projects.create("Garage")["id"]
    response = hub.projects_ms_add(pid, hub.MsNew(title="   ", due=""))
    assert response.status_code == 400
    assert projects.milestones(pid) == []
