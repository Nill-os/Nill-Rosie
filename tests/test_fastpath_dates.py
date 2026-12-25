import datetime as dt

import pytest

import fastpath
import gcal
import inbox
import workflows

NOW = dt.datetime(2026, 12, 24, 9, 0, tzinfo=gcal.TZ)


@pytest.fixture(autouse=True)
def frozen(monkeypatch):
    monkeypatch.setattr(inbox, "_now", lambda: NOW)
    monkeypatch.setattr(workflows, "today", lambda: NOW.date())


@pytest.mark.parametrize("text", [
    "remind me to pay rent on the 30th at 9am",
    "remind me to buy gifts december 31 at 9am",
    "remind me to water plants every day at 9am",
    "add task call sam on the 30th on friday",
])
def test_leftover_date_words_go_to_the_model(text):
    assert fastpath.try_fast(text, NOW) is None
    assert inbox.list_reminders() == []


def test_next_weekday_is_not_left_in_the_reminder():
    r = fastpath.try_fast("remind me to email sam next monday at 9am", NOW)
    assert r["args"]["text"] == "email sam"
    assert r["result"]["due"] == "Monday 2026-12-28 09:00"


def test_on_weekday_is_not_left_in_the_task():
    r = fastpath.try_fast("add task call bank on friday", NOW)
    assert r["args"] == {"title": "call bank", "due": "2026-12-25"}


def test_lead_time_drops_the_joining_word():
    r = fastpath.try_fast("remind me tomorrow at 8am to take out trash", NOW)
    assert r["args"]["text"] == "take out trash"


@pytest.mark.parametrize("text,title,due", [
    ("add task file taxes next month", "file taxes", "2027-01-24"),
    ("add task file taxes due next week", "file taxes", "2026-12-28"),
    ("add renew passport by next year to my to-do list", "renew passport", "2027-12-24"),
])
def test_next_week_month_year_become_the_due_date(text, title, due):
    r = fastpath.try_fast(text, NOW)
    assert r["args"] == {"title": title, "due": due}


@pytest.mark.parametrize("text", [
    "add task book flights for next month",
    "add task plan the next week",
])
def test_next_period_that_belongs_to_the_title_stays(text):
    r = fastpath.try_fast(text, NOW)
    assert r["args"]["title"] == text[len("add task "):] and r["args"]["due"] is None
