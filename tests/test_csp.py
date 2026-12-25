import base64
import hashlib
import re

import pytest
from fastapi.testclient import TestClient

import server


def directives(r):
    return {d.split()[0]: d.split()[1:] for d in r.headers["content-security-policy"].split("; ")}


@pytest.fixture
def client():
    return TestClient(server.app, base_url="http://localhost:8765", client=("127.0.0.1", 50000))


@pytest.mark.parametrize("path", ["/", "/index.html", "/deck/index.html"])
def test_app_pages_carry_a_policy_without_inline_script(client, path):
    d = directives(client.get(path))
    assert d["script-src"][0] == "'self'" and "'unsafe-inline'" not in d["script-src"] and "'unsafe-eval'" not in d["script-src"]
    assert d["object-src"] == ["'none'"] and d["base-uri"] == ["'none'"] and d["default-src"] == ["'self'"]


def test_every_inline_script_on_every_page_is_allowed_by_hash(client):
    seen = 0
    for f in sorted(server.STATIC.rglob("*.html")):
        r = client.get("/" + str(f.relative_to(server.STATIC)))
        for code in re.findall(r"<script>(.*?)</script>", r.text, re.S):
            seen += 1
            assert "'sha256-" + base64.b64encode(hashlib.sha256(code.encode()).digest()).decode() + "'" in directives(r)["script-src"]
        assert not re.findall(r"<[a-zA-Z][^>]*\son[a-z]+=", r.text), f
    assert seen >= 1


def test_the_agent_page_and_the_terminal_socket_are_allowed(client):
    d = directives(client.get("/", headers={"host": "pc.tail0000.ts.net", "x-forwarded-proto": "https"}))
    port = server.csp.a0_proxy.port()
    assert d["frame-src"] == ["'self'", f"https://pc.tail0000.ts.net:{port}"]
    assert "wss://pc.tail0000.ts.net" in d["connect-src"]
    d = directives(client.get("/", headers={"host": "localhost:8765"}))
    assert d["frame-src"] == ["'self'", f"http://localhost:{port}"]
    assert d["connect-src"] == ["'self'", "ws://localhost:8765", f"http://localhost:{port}"]


def test_a_crafted_host_cannot_add_to_the_policy():
    assert "evil" not in server.csp.policy("http", "x; script-src evil") and "*" not in server.csp.policy("http", "*")


def test_other_responses_keep_their_own_policy(client):
    r = client.get("/icon.svg")
    assert r.headers["content-security-policy"].startswith("default-src 'none'")
    assert "content-security-policy" not in client.get("/app.js").headers
