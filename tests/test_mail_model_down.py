import datetime as dt
import threading

import httpx
import pytest

import automations
import config
import gcal
import gmail
import inbox
import jobs
import mailorganize
import mailwatch

NOW = dt.datetime(2026, 12, 24, 9, 0, tzinfo=gcal.TZ)


@pytest.fixture
def mail(monkeypatch):
    state = {"down": True, "queries": []}
    monkeypatch.setattr(gmail, "accounts", lambda: [{"name": "me", "email": "me@example.com"}])
    monkeypatch.setattr(gmail, "list_ids", lambda name, q, n: state["queries"].append(q) or ["m1"])
    monkeypatch.setattr(gmail, "get", lambda name, mid: {"id": mid, "thread_id": mid, "from": "a@example.com", "subject": "Hi", "date": "",
                                                         "ts": NOW.timestamp(), "snippet": "hello", "body": "hello"})
    monkeypatch.setattr(mailorganize, "choices_for", lambda name: {})

    def triage(msg, choices):
        if state["down"]:
            raise httpx.ConnectError("refused")
        return {"importance": "low", "label": "", "needs_reply": False, "suspicious": False, "tasks": [], "events": [], "reason": "", "summary": "hi"}
    monkeypatch.setattr(mailwatch, "triage", triage)
    monkeypatch.setattr(automations, "_mail", {"t": 0.0})
    return state


def _run_job(now):
    automations._mail["t"] = 0.0
    automations.job_mail(now, {**config.load(), "mail_on": True})
    for t in threading.enumerate():
        if t.name == "mail-check":
            t.join(10)


def _alerts():
    return [i for i in inbox.list_items() if i["title"] == "Mail isn't being sorted"]


def test_a_model_outage_is_reported_and_keeps_the_mail(mail):
    r = mailwatch.check(NOW)
    assert "language model" in r["error"]
    assert mailwatch.last_check() is None
    mail["down"] = False
    later = NOW + dt.timedelta(days=3)
    r = mailwatch.check(later)
    assert r["new"] == 1 and "error" not in r and mailwatch.last_check()
    assert mail["queries"][-1] == "in:inbox newer_than:6d"
    mailwatch.check(later)
    assert mail["queries"][-1] == "in:inbox newer_than:2d"


def test_the_job_fails_and_alerts_once_after_repeats(mail):
    for n in range(2):
        _run_job(NOW)
    assert jobs._marks["mail"]["ok"] is False and "language model" in jobs._marks["mail"]["err"]
    assert not _alerts()
    for n in range(4):
        _run_job(NOW + dt.timedelta(minutes=10 * n))
    assert len(_alerts()) == 1
    mail["down"] = False
    _run_job(NOW + dt.timedelta(hours=1))
    assert jobs._marks["mail"]["ok"] is True
