import os
import stat
import sys
import types

import pytest

import gcal
import gmail


class Creds:
    valid = False

    def to_json(self):
        return "{}"

    def refresh(self, request):
        return None


@pytest.fixture(autouse=True)
def no_late_chmod(monkeypatch):
    old = os.umask(0o022)
    monkeypatch.setattr("pathlib.Path.chmod", lambda self, mode, **kw: None)
    yield
    os.umask(old)


def mode(path):
    return stat.S_IMODE(path.stat().st_mode)


def flow(monkeypatch):
    class Flow:
        @staticmethod
        def from_client_secrets_file(*a):
            return types.SimpleNamespace(run_local_server=lambda **kw: Creds())

    pkg = types.ModuleType("google_auth_oauthlib")
    sub = types.ModuleType("google_auth_oauthlib.flow")
    sub.InstalledAppFlow = Flow
    monkeypatch.setitem(sys.modules, "google_auth_oauthlib", pkg)
    monkeypatch.setitem(sys.modules, "google_auth_oauthlib.flow", sub)


def test_calendar_login_and_refresh_create_the_token_private(monkeypatch, tmp_path):
    flow(monkeypatch)
    token = tmp_path / "google_token.json"
    monkeypatch.setattr(gcal, "TOKEN_FILE", token)
    monkeypatch.setattr("health.record_login", lambda *a: None)
    gcal.login()
    assert mode(token) == 0o600
    token.unlink()
    token.touch(mode=0o644)
    monkeypatch.setattr(gcal, "_login_failed_until", 0.0)
    monkeypatch.setattr(gcal.Credentials, "from_authorized_user_file", lambda *a: Creds())
    monkeypatch.setattr(gcal, "build", lambda *a, **kw: None)
    gcal.service()
    assert mode(token) == 0o600


def test_mail_login_and_refresh_create_the_token_private(monkeypatch, tmp_path):
    flow(monkeypatch)
    token = tmp_path / "gmail_token.json"
    monkeypatch.setattr(gmail, "token_path", lambda name: token)
    monkeypatch.setattr(gmail, "build", lambda *a, **kw: types.SimpleNamespace(
        users=lambda: types.SimpleNamespace(getProfile=lambda **k: types.SimpleNamespace(execute=lambda: {"emailAddress": "a@example.com"}))))
    monkeypatch.setattr(gmail.config, "load", lambda: {"mail_accounts": []})
    monkeypatch.setattr(gmail.config, "update", lambda fn: fn({"mail_accounts": []}), raising=False)
    monkeypatch.setattr(gmail.config, "save", lambda cfg: None)
    gmail.login("main")
    assert mode(token) == 0o600
    token.unlink()
    token.touch(mode=0o644)
    token.write_text("{}")
    monkeypatch.setattr(gmail.Credentials, "from_authorized_user_file", lambda *a: Creds())
    gmail.service("main")
    assert mode(token) == 0o600


