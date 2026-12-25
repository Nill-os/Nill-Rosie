import threading

import pytest
from fastapi.testclient import TestClient

import server


@pytest.fixture
def setup(tmp_path, monkeypatch):
    (tmp_path / "secrets").mkdir()
    (tmp_path / "secrets" / "session_key").write_text("testkey-0123456789abcdef0123456789abcdef")
    (tmp_path / "secrets" / "access_code").write_text("RIGHTCODE")
    monkeypatch.setattr(server, "SECRETS", tmp_path / "secrets")
    monkeypatch.setattr(server, "_fails", [])


def visitor(host):
    return TestClient(server.app, client=(host, 50000))


def attempt(c, code="nope"):
    return c.post("/api/login", json={"code": code}).status_code


def test_guesses_sent_together_cannot_pass_the_limit(setup, monkeypatch):
    real, gate = server._same, threading.Barrier(12)
    compared = []

    def slow(a, b):
        compared.append(a)
        threading.Event().wait(0.2)
        return real(a, b)

    monkeypatch.setattr(server, "_same", slow)
    c, got = visitor("192.0.2.1"), []

    def one():
        gate.wait(5)
        got.append(attempt(c))

    threads = [threading.Thread(target=one) for _ in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(compared) == 5 and sorted(got) == [403] * 5 + [429] * 7


def test_a_stranger_does_not_lock_the_owner_out(setup):
    stranger = visitor("192.0.2.1")
    assert [attempt(stranger) for _ in range(7)] == [403] * 5 + [429] * 2
    assert attempt(visitor("192.0.2.2"), "RIGHTCODE") == 200


def test_many_addresses_hit_one_ceiling(setup):
    got = [attempt(visitor(f"192.0.2.{n}")) for n in range(1, 26)]
    assert got == [403] * 20 + [429] * 5


def test_a_right_code_does_not_use_up_tries(setup):
    c = visitor("192.0.2.1")
    assert [attempt(c, "RIGHTCODE") for _ in range(8)] == [200] * 8


def test_over_the_private_socket_the_front_server_names_the_client(setup):
    async def unnamed(scope, receive, send):
        await server.app({**scope, "client": None}, receive, send)

    c = TestClient(unnamed)
    bad = [c.post("/api/login", json={"code": "x"}, headers={"x-forwarded-for": "spoof, 192.0.2.1"}).status_code for _ in range(6)]
    other = c.post("/api/login", json={"code": "x"}, headers={"x-forwarded-for": "192.0.2.2"}).status_code
    assert bad == [403] * 5 + [429] and other == 403
