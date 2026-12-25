import hashlib
import hmac

import pytest
from fastapi.testclient import TestClient

import briefs
import gcal
import inbox
import server
import tasks


@pytest.fixture
def client():
    server.SECRETS.mkdir(parents=True, exist_ok=True)
    (server.SECRETS / "session_key").write_text("testkey-0123456789abcdef0123456789abcdef")
    c = TestClient(server.app, raise_server_exceptions=False)
    c.cookies.set("assistant_session", hmac.new(b"testkey-0123456789abcdef0123456789abcdef", b"assistant-ok", hashlib.sha256).hexdigest())
    return c


def test_a_crash_is_a_plain_sentence_and_the_details_are_logged(client, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("secret internal detail")
    monkeypatch.setattr(inbox, "list_items", boom)
    r = client.get("/api/inbox")
    assert r.status_code == 500
    assert r.json() == {"error": "Something went wrong in Rosie. The details are in the log."}
    assert "secret internal detail" in briefs.LOG.read_text()


def test_an_expired_google_login_says_to_log_in_again(client, monkeypatch):
    def expired(*a, **k):
        raise gcal.LoginExpired("Google login expired (happens every 7 days). Run ./login.sh")
    monkeypatch.setattr(inbox, "list_items", expired)
    r = client.get("/api/inbox")
    assert r.status_code == 503 and "Run ./login.sh" in r.json()["error"]


def test_a_date_rosie_cannot_read_is_a_clear_400(client):
    r = client.post("/api/tasks", json={"title": "x", "due": "blursday"})
    assert r.status_code == 400 and "Try '" in r.json()["error"]
    assert not tasks.find("")


def test_the_calendar_page_never_shows_the_exception(client, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("secret internal detail")
    monkeypatch.setattr(gcal, "list_events", boom)
    assert client.get("/api/calendar").json()["error"] == "Something went wrong in Rosie. The details are in the log."
