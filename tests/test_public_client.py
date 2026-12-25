import httpx
import pytest

import paper
import paper_articles
import web


@pytest.fixture
def net(monkeypatch):
    calls, answers = [], {}

    def resolve(host):
        said = answers.setdefault(host, [["93.184.216.34"]])
        return said.pop(0) if len(said) > 1 else said[0]

    def handler(req):
        calls.append((req.headers["host"], req.url.host, req.url.path))
        if req.url.path == "/hop":
            return httpx.Response(302, headers={"location": "http://lan.test/secret"})
        if req.url.path == "/big":
            return httpx.Response(200, content=b"x" * 9_000_000, headers={"content-type": "text/html"})
        return httpx.Response(200, content=b"<p>ok</p>", headers={"content-type": "text/html"})

    def direct(*a, **k):
        raise AssertionError("fetched without the pinned client")

    answers["lan.test"] = [["10.0.0.8"]]
    monkeypatch.setattr(web, "_resolve", resolve)
    monkeypatch.setattr(web, "_private_host", lambda u: False)
    monkeypatch.setattr(web, "_public_transport", httpx.MockTransport(handler))
    monkeypatch.setattr(httpx, "get", direct)
    return calls, answers


def test_feeds_and_images_go_to_the_address_that_was_checked(net):
    calls, _ = net
    body, ctype, url = paper._get("http://news.test/feed")
    assert body == b"<p>ok</p>" and ctype == "text/html" and calls == [("news.test", "93.184.216.34", "/feed")]


def test_a_name_that_turns_local_is_not_fetched(net):
    calls, answers = net
    answers["rebind.test"] = [["10.0.0.9"]]
    with pytest.raises(RuntimeError):
        paper._get("http://rebind.test/")
    assert calls == []


def test_a_redirect_to_the_lan_stops_and_size_is_capped(net):
    calls, _ = net
    with pytest.raises(RuntimeError):
        paper._get("http://news.test/hop")
    assert [c[0] for c in calls] == ["news.test"]
    with pytest.raises(RuntimeError, match="Too big"):
        paper._get("http://news.test/big", limit=1000)


def test_article_reader_uses_the_pinned_client(net):
    calls, _ = net
    f = paper_articles.Fetcher(pause=0)
    assert f.get("http://news.test/a") == "<p>ok</p>"
    assert f.get("http://news.test/hop") is None and "lan.test" not in [c[0] for c in calls]
