import datetime as dt

import pytest

import inbox
import schedules

NOW = dt.datetime(2026, 12, 24, 9, 0, tzinfo=dt.timezone(dt.timedelta(hours=-8)))


def _titles():
    return [i["title"] for i in inbox.list_items()]


def _forget():
    getattr(schedules, "_running", set()).clear()


def test_a_missed_one_off_says_it_expired():
    schedules.add("water the plants", "today at 10am", now=NOW)
    schedules.run_due(NOW + dt.timedelta(days=3), runner=lambda p: "ran")
    assert _titles() == ["Scheduled prompt expired: water the plants"]


def test_being_turned_off_after_failures_is_said_once():
    sid = schedules.add("check the news", "daily at 10am", now=NOW)["id"]

    def broken(prompt):
        raise RuntimeError("model down")
    for d in range(schedules.MAX_FAILS + 2):
        schedules.run_due(NOW + dt.timedelta(days=d, hours=2), runner=broken)
    assert schedules.list_(include_done=True)[0]["status"] == "expired"
    assert _titles() == ["Schedule turned off: check the news"]
    assert [r["status"] for r in schedules.runs(sid)] == ["error"] * schedules.MAX_FAILS


class Restart(BaseException):
    pass


def test_a_run_cut_off_by_a_restart_is_reported_and_not_repeated():
    sid = schedules.add("text the group", "today at 10am", now=NOW)["id"]
    calls = []

    def dies(prompt):
        calls.append(prompt)
        raise Restart()
    with pytest.raises(Restart):
        schedules.run_due(NOW + dt.timedelta(hours=1, minutes=1), runner=dies)
    _forget()
    for n in range(2):
        schedules.run_due(NOW + dt.timedelta(hours=1, minutes=5 + n), runner=calls.append)
    assert len(calls) == 1
    assert _titles() == ["Scheduled run was interrupted: text the group"]
    assert [r["status"] for r in schedules.runs(sid)] == ["interrupted"]


def test_a_run_that_never_started_runs_after_the_restart():
    schedules.add("feed the cat", "today at 10am", now=NOW)
    schedules.due(NOW + dt.timedelta(hours=1, minutes=1))
    _forget()
    calls = []
    schedules.run_due(NOW + dt.timedelta(hours=1, minutes=5), runner=lambda p: calls.append(p) or "done")
    assert len(calls) == 1 and "feed the cat" in calls[0]
    assert _titles() == []


def test_a_run_still_going_is_left_alone():
    schedules.add("slow one", "today at 10am", now=NOW)
    schedules.due(NOW + dt.timedelta(hours=1, minutes=1))
    assert schedules.due(NOW + dt.timedelta(hours=1, minutes=2)) == []
    assert _titles() == []
