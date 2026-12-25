import datetime as dt

import pytest

import inbox
import schedules
import when
import workflows

TZ = dt.timezone(dt.timedelta(hours=-6))
NOW = dt.datetime(2026, 12, 24, 9, 0, tzinfo=TZ)


def at(month, day, hour, minute=0, year=None):
    return dt.datetime(year or (2026 if month == 12 else 2027), month, day, hour, minute, tzinfo=TZ)


def on(month, day, year=None):
    return dt.date(year or (2026 if month == 12 else 2027), month, day)


MOMENTS = [
    ("on the 30th at 3pm", at(12, 30, 15)),
    ("at 3pm on the 30th", at(12, 30, 15)),
    ("the 24th at 3pm", at(12, 24, 15)),
    ("the 24th at 8am", at(1, 24, 8)),
    ("on the 3rd at noon", at(1, 3, 12)),
    ("the 31st at 9am", at(12, 31, 9)),
    ("5th of next month at 2pm", at(1, 5, 14)),
    ("next month on the 5th at 2pm", at(1, 5, 14)),
    ("in 2 weeks at 3pm", at(1, 7, 15)),
    ("in two weeks at 3pm", at(1, 7, 15)),
    ("in a week", at(12, 31, 9)),
    ("in 3 days at noon", at(12, 27, 12)),
    ("in 1 month", at(1, 24, 9)),
    ("in twenty minutes", at(12, 24, 9, 20)),
    ("in 20 minutes", at(12, 24, 9, 20)),
    ("in about an hour", at(12, 24, 10)),
    ("in an hour and a half", at(12, 24, 10, 30)),
    ("in half an hour", at(12, 24, 9, 30)),
    ("in 1 hour and 30 minutes", at(12, 24, 10, 30)),
    ("45 minutes from now", at(12, 24, 9, 45)),
    ("in a couple of hours", at(12, 24, 11)),
    ("in 90 seconds", at(12, 24, 9, 2)),
    ("next month at 9am", at(1, 24, 9)),
    ("thursday at 5pm", at(12, 24, 17)),
    ("thursday at 8am", at(12, 31, 8)),
    ("this thursday at 5pm", at(12, 24, 17)),
    ("next thursday at 5pm", at(12, 31, 17)),
    ("friday 2pm", at(12, 25, 14)),
    ("next monday at 9am", at(12, 28, 9)),
    ("mon at 9am", at(12, 28, 9)),
    ("next week at 10am", at(12, 28, 10)),
    ("next week friday at 10am", at(1, 1, 10)),
    ("friday at midnight", at(12, 25, 0)),
    ("this weekend at 10am", at(12, 26, 10)),
    ("next weekend at 10am", at(1, 2, 10)),
    ("end of the week at 4pm", at(12, 25, 16)),
    ("end of month at 4pm", at(12, 31, 16)),
    ("end of next month at 4pm", at(1, 31, 16)),
    ("9am on december 30", at(12, 30, 9)),
    ("dec 30 at 9am", at(12, 30, 9)),
    ("30th of december at 9am", at(12, 30, 9)),
    ("january 5 at 9am", at(1, 5, 9)),
    ("jan. 5th, 2028 at 9am", at(1, 5, 9, year=2028)),
    ("march 3 at 1pm", at(3, 3, 13)),
    ("1/5 at 9am", at(1, 5, 9)),
    ("12/31/2026 at 11pm", at(12, 31, 23)),
    ("1/5/27 at 9am", at(1, 5, 9)),
    ("2027-02-03 at 9am", at(2, 3, 9)),
    ("2027-02-03T09:15", at(2, 3, 9, 15)),
    ("2027-02-03T09:15:00-06:00", at(2, 3, 9, 15)),
    ("friday, january 1 at 9am", at(1, 1, 9)),
    ("tomorrow", None),
    ("at 3pm", at(12, 24, 15)),
    ("at 8am", at(12, 25, 8)),
    ("at 9", at(12, 24, 21)),
    ("at 3", at(12, 24, 15)),
    ("at 3 p.m.", at(12, 24, 15)),
    ("15:30", at(12, 24, 15, 30)),
    ("noon", at(12, 24, 12)),
    ("midnight", at(12, 25, 0)),
    ("tonight", at(12, 24, 20)),
    ("tonight at 9", at(12, 24, 21)),
    ("tonight at midnight", at(12, 25, 0)),
    ("tomorrow morning", at(12, 25, 9)),
    ("tomorrow morning at 6", at(12, 25, 6)),
    ("this evening", at(12, 24, 18)),
    ("tomorrow at 9am", at(12, 25, 9)),
    ("tomorrow at 3", at(12, 25, 15)),
    ("day after tomorrow at 9am", at(12, 26, 9)),
    ("3-4pm tomorrow", at(12, 25, 15)),
    ("2:00 PM - 3:00 PM on Jan 5", at(1, 5, 14)),
    ("by friday at 5pm", at(12, 25, 17)),
]


@pytest.mark.parametrize("text,expected", [(t, e) for t, e in MOMENTS if e])
def test_moment(text, expected):
    assert inbox.parse_when(text, NOW) == expected


@pytest.mark.parametrize("text", [
    "tomorrow", "", "whenever", "soon", "on the blursday at 3pm", "lunch with sam at 3pm", "february 30 at 3pm", "13/45 at 3pm", "at 25:00", "at 13pm",
    "yesterday at 3pm", "3 days ago", "last friday at 3pm", "today at 8am", "december 1 2026 at 3pm", "after next friday at 3pm",
    "a week from friday at 3pm", "quarter past 3", "monday or tuesday at 3pm", "at 3pm or at 4pm", "in 0.5 months",
    "next quarter at 3pm", "christmas at 9am", "in 9999999 days"])
def test_moment_refuses(text):
    with pytest.raises(ValueError) as e:
        inbox.parse_when(text, NOW)
    assert str(e.value).endswith((".", "?", "'."))


DUES = [
    ("", on(12, 24)), ("today", on(12, 24)), ("asap", on(12, 24)), ("tonight", on(12, 24)), ("this afternoon", on(12, 24)),
    ("at 3pm", on(12, 24)), ("tomorrow", on(12, 25)), ("tomorrow morning", on(12, 25)), ("yesterday", on(12, 23)),
    ("2026-02-03", on(2, 3, 2026)), ("next month", on(1, 24)), ("in 3 months", on(3, 24)), ("end of the month", on(12, 31)),
    ("by end of month", on(12, 31)), ("end of the year", on(12, 31)), ("end of the week", on(12, 25)),
    ("end of next week", on(1, 1)), ("the 30th", on(12, 30)), ("on the 1st", on(1, 1)), ("the 24th", on(12, 24)),
    ("this weekend", on(12, 26)), ("next weekend", on(1, 2)), ("in two weeks", on(1, 7)), ("in 3 days", on(12, 27)),
    ("in a month", on(1, 24)), ("next week", on(12, 28)), ("thursday", on(12, 31)), ("this thursday", on(12, 24)),
    ("friday", on(12, 25)), ("by friday", on(12, 25)), ("next monday", on(12, 28)), ("due fri at 5pm", on(12, 25)),
    ("next week tuesday", on(12, 29)), ("nov 30", on(11, 30, 2026)), ("march 3", on(3, 3)), ("3rd of march 2028", on(3, 3, 2028)),
    ("1/15", on(1, 15)), ("next year", on(12, 24, 2027)),
]


@pytest.mark.parametrize("text,expected", DUES)
def test_due(text, expected):
    assert workflows.resolve_due(text, NOW.date()) == expected.isoformat()


@pytest.mark.parametrize("text", ["whenever", "someday", "after christmas", "the 45th", "2026-02-30", "next sprint", "in a few weeks",
                                  "last week", "soon"])
def test_due_refuses(text):
    with pytest.raises(when.DateError, match="on the 30th"):
        workflows.resolve_due(text, NOW.date())


@pytest.mark.parametrize("day,months,expected", [
    (dt.date(2027, 1, 31), 1, dt.date(2027, 2, 28)),
    (dt.date(2028, 1, 31), 1, dt.date(2028, 2, 29)),
    (dt.date(2026, 12, 31), 2, dt.date(2027, 2, 28)),
])
def test_month_end_is_clamped(day, months, expected):
    assert workflows.resolve_due(f"in {months} months", day) == expected.isoformat()


def weekly(time, *days):
    return {"kind": "weekly", "days": list(days), "time": time}


def once(moment):
    return {"kind": "once", "at": moment.isoformat()}


SCHEDULES = [
    ("friday at 3pm", once(at(12, 25, 15))),
    ("next monday at 9am", once(at(12, 28, 9))),
    ("9am on december 30", once(at(12, 30, 9))),
    ("on the 30th at 3pm", once(at(12, 30, 15))),
    ("in 2 weeks at 3pm", once(at(1, 7, 15))),
    ("in 2 days", once(at(12, 26, 9))),
    ("tomorrow at noon", once(at(12, 25, 12))),
    ("every friday at 3pm", weekly("15:00", 4)),
    ("fridays at 3pm", weekly("15:00", 4)),
    ("mondays and wednesdays at 6pm", weekly("18:00", 0, 2)),
    ("every mon, wed and fri at 7:30", weekly("07:30", 0, 2, 4)),
    ("weekly on friday at 3pm", weekly("15:00", 4)),
    ("weekly at 3pm", weekly("15:00", 3)),
    ("every week on tuesday at 8am", weekly("08:00", 1)),
    ("every weekend at 10am", weekly("10:00", 5, 6)),
    ("every weekday at 7am", weekly("07:00", 0, 1, 2, 3, 4)),
    ("every day at noon", weekly("12:00", 0, 1, 2, 3, 4, 5, 6)),
    ("every morning at 8", weekly("08:00", 0, 1, 2, 3, 4, 5, 6)),
    ("every night at 9", weekly("21:00", 0, 1, 2, 3, 4, 5, 6)),
    ("nightly at 11pm", weekly("23:00", 0, 1, 2, 3, 4, 5, 6)),
    ("each day 6:15am", weekly("06:15", 0, 1, 2, 3, 4, 5, 6)),
]


@pytest.mark.parametrize("text,spec", SCHEDULES)
def test_schedule(text, spec):
    assert schedules.parse_when(text, NOW) == spec


@pytest.mark.parametrize("text", ["every other friday at 3pm", "every 2 weeks at 3pm", "monthly at 9am", "every day", "daily at 8",
                                  "friday at 3", "every day at 8am starting next week", "next month", "someday at 3pm",
                                  "every hour", "last friday at 3pm", "every friday until march at 3pm"])
def test_schedule_refuses(text):
    with pytest.raises(ValueError):
        schedules.parse_when(text, NOW)
