import hashlib
import hmac

import pytest
from fastapi.testclient import TestClient
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

import server

KEY = "testkey-0123456789abcdef0123456789abcdef"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("ROSIE_ALLOWED_HOSTS", "rosie.example")
    (tmp_path / "secrets").mkdir()
    (tmp_path / "secrets" / "session_key").write_text(KEY)
    monkeypatch.setattr(server, "SECRETS", tmp_path / "secrets")

    def make(host="localhost:8765", peer="127.0.0.1", app=None):
        c = TestClient(app or ProxyHeadersMiddleware(server.app, trusted_hosts="127.0.0.1"), base_url="http://" + host, client=(peer, 50000))
        c.cookies.set("assistant_session", hmac.new(KEY.encode(), b"assistant-ok", hashlib.sha256).hexdigest())
        return c

    return make


def post(c, origin=None, **headers):
    if origin is not None:
        headers["origin"] = origin
    return c.post("/api/cancel", json={"token": "nothing"}, headers=headers).status_code


@pytest.mark.parametrize("host,origin", [
    ("localhost:8765", "http://localhost:8765"),
    ("127.0.0.1:8765", "http://127.0.0.1:8765"),
    ("192.0.2.5:8765", "http://192.0.2.5:8765"),
    ("[::1]:8765", "http://[::1]:8765"),
    ("Rosie.example:8765", "http://rosie.example:8765"),
    ("rosie.example", "http://rosie.example:80"),
])
def test_the_app_page_may_post(client, host, origin):
    assert post(client(host), origin) == 200


@pytest.mark.parametrize("host,origin", [("pc.tail0000.ts.net", "https://pc.tail0000.ts.net"),
                                         ("pc.tail0000.ts.net:8443", "https://pc.tail0000.ts.net:8443")])
def test_the_https_proxy_and_android_webview_may_post(client, host, origin):
    assert post(client(host), origin, **{"x-forwarded-proto": "https", "x-forwarded-for": "192.0.2.9"}) == 200


def test_native_clients_without_an_origin_may_post(client):
    assert post(client()) == 200


@pytest.mark.parametrize("origin", [
    "http://localhost:8771", "http://localhost", "https://localhost:8765", "http://127.0.0.1:8765", "http://evil.example:8765",
    "null", "", "http://localhost:8765.evil.example", "http://localhost:99999", "http://localhost:8765@evil.example",
    "chrome-extension://abcdefghijklmnop", "tauri://localhost",
])
def test_other_origins_are_refused(client, origin):
    assert post(client(), origin) == 403


def test_a_forwarded_host_or_an_untrusted_forwarded_proto_is_ignored(client):
    assert post(client(), "http://evil.example", **{"x-forwarded-host": "evil.example"}) == 403
    direct = client("rosie.example", peer="192.0.2.9")
    assert post(direct, "https://rosie.example", **{"x-forwarded-proto": "https"}) == 403


def test_over_the_private_socket_the_front_server_names_the_scheme(client):
    async def unnamed(scope, receive, send):
        await server.app({**scope, "client": None}, receive, send)

    c = client("pc.tail0000.ts.net", app=unnamed)
    assert post(c, "https://pc.tail0000.ts.net", **{"x-forwarded-proto": "https"}) == 200
    assert post(c, "https://pc.tail0000.ts.net") == 403


@pytest.mark.parametrize("method", ["put", "patch", "delete"])
def test_every_changing_method_is_checked(client, method):
    r = client().request(method.upper(), "/api/no-such-thing", headers={"origin": "http://localhost:8771"})
    assert r.status_code == 403


def test_reading_is_not_affected(client):
    r = client().get("/api/version-that-does-not-exist", headers={"origin": "http://localhost:8771"})
    assert r.status_code == 404


def test_login_is_checked_too(client):
    r = client().post("/api/login", json={"code": "x"}, headers={"origin": "http://localhost:8771"})
    assert r.status_code == 403


