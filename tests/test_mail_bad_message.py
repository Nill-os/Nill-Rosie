import datetime as dt

import httpx
import pytest

import gcal
import gmail
import mailorganize
import mailwatch

NOW = dt.datetime(2026, 12, 24, 9, 0, tzinfo=gcal.TZ)


class Http(Exception):
    def __init__(self, status):
        super().__init__(f"HttpError {status}")
        self.resp = type("R", (), {"status": status})()


def status_error(code):
    req = httpx.Request("POST", "http://model.invalid")
    return httpx.HTTPStatusError(str(code), request=req, response=httpx.Response(code, request=req))


@pytest.fixture
def box(monkeypatch):
    state = {"ids": {"me": ["m3", "m2", "m1"]}, "get": {}, "triage": {}, "list": {}}
    monkeypatch.setattr(gmail, "accounts", lambda: [{"name": n, "email": f"{n}@example.com"} for n in state["ids"]])

    def list_ids(name, q, n):
        if name in state["list"]:
            raise state["list"][name]
        return state["ids"][name]

    def get(name, mid):
        if mid in state["get"]:
            raise state["get"][mid]
        return {"id": mid, "thread_id": mid, "from": "a@example.com", "subject": mid, "date": "", "ts": NOW.timestamp(), "snippet": "hello", "body": "hello"}

    def triage(msg, choices):
        if msg["id"] in state["triage"]:
            raise state["triage"][msg["id"]]
        return {"importance": "low", "label": "", "needs_reply": False, "suspicious": False, "tasks": [], "events": [], "reason": "", "summary": "hi"}
    monkeypatch.setattr(gmail, "list_ids", list_ids)
    monkeypatch.setattr(gmail, "get", get)
    monkeypatch.setattr(mailorganize, "choices_for", lambda name: {})
    monkeypatch.setattr(mailwatch, "triage", triage)
    return state


@pytest.mark.parametrize("where,error", [("get", Http(500)), ("triage", status_error(500)), ("triage", status_error(400))])
def test_one_bad_message_is_recorded_skipped_and_tried_again(box, where, error):
    box[where]["m1"] = error
    r = mailwatch.check(NOW)
    assert r["new"] == 2 and r["failed"] == 1 and "error" not in r
    assert mailwatch._seen("me") == {"m2", "m3"}
    assert [(f["id"], f["tries"]) for f in mailwatch.failures()] == [("m1", 1)]
    box["ids"]["me"] = []
    del box[where]["m1"]
    assert mailwatch.check(NOW)["new"] == 1
    assert "m1" in mailwatch._seen("me") and mailwatch.failures() == []


def test_a_message_that_times_out_goes_to_the_back_of_the_line(box):
    box["triage"]["m1"] = httpx.ReadTimeout("slow")
    assert mailwatch.check(NOW)["error"] == mailwatch.MODEL_DOWN
    mailwatch.check(NOW)
    assert mailwatch._seen("me") == {"m2", "m3"}


@pytest.mark.parametrize("code", [404, 502, 503])
def test_a_model_that_is_down_stops_at_the_first_message(box, code):
    box["triage"].update({m: status_error(code) for m in ("m1", "m2", "m3")})
    r = mailwatch.check(NOW)
    assert r["error"] == mailwatch.MODEL_DOWN and len(mailwatch.failures()) == 1


def test_repeated_model_errors_count_as_the_model_being_down(box):
    box["ids"]["me"] = ["m5", "m4", "m3", "m2", "m1"]
    box["triage"].update({f"m{n}": status_error(500) for n in range(1, 6)})
    r = mailwatch.check(NOW)
    assert r["error"] == mailwatch.MODEL_DOWN and len(mailwatch.failures()) == 3


def test_a_deleted_message_is_not_retried(box):
    box["get"]["m1"] = Http(404)
    mailwatch.check(NOW)
    assert mailwatch.failures() == []


@pytest.mark.parametrize("where,error", [("list", gmail.MailLoginExpired("login expired")), ("list", Http(401)), ("get", Http(401))])
def test_a_login_failure_stops_only_that_account_and_is_reported(box, where, error):
    box["ids"] = {"bad": ["b1"], "me": ["m1"]}
    box[where]["bad" if where == "list" else "b1"] = error
    with pytest.raises(gmail.MailLoginExpired):
        mailwatch.check(NOW)
    assert mailwatch._seen("me") == {"m1"} and mailwatch._seen("bad") == set()
    assert mailwatch.failures() == [] and mailwatch.last_check() is None
