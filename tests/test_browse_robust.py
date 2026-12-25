import time
import types

import httpx
import pytest

import corner
import corner_browse
import web
from test_corner import ROBOTS_OK, FakeCurl, curl, fresh, html_page, turn_on


def page(body, ctype="text/html; charset=utf-8", status=200, extra=None):
    return (status, {"content-type": ctype, **(extra or {})}, body)


def statuses():
    with corner._db() as db:
        return [(r["kind"], r["status"], r["url"]) for r in db.execute("SELECT kind, status, url FROM trail ORDER BY id")]


@pytest.mark.parametrize("charset", ["bogus-9000", "base64", "rot13"])
def test_a_wrong_charset_name_from_the_browser_engine_is_ignored(curl, charset):
    curl.pages["https://shop.example/a"] = page("<p>caf\u00e9</p>".encode(), f"text/html; charset={charset}")
    r = web.get_public("https://shop.example/a", max_bytes=1000, browser=True)
    assert r["encoding"] == "utf-8", r["encoding"]
    assert "caf\u00e9" in r["body"].decode(r["encoding"], "replace")


@pytest.mark.parametrize("meta", ['<meta charset="windows-1251">', '<meta http-equiv="Content-Type" content="text/html; charset=windows-1251">'])
def test_a_charset_named_only_inside_the_page_is_used(curl, meta):
    word = "\u043f\u0440\u0438\u0432\u0435\u0442"
    curl.pages["https://shop.example/a"] = page(f"<html><head>{meta}</head><body>{word}</body></html>".encode("cp1251"), "text/html")
    r = web.get_public("https://shop.example/a", max_bytes=1000, browser=True)
    assert word in r["body"].decode(r["encoding"], "replace")


def test_robots_that_says_slow_down_skips_the_site(fresh):
    turn_on()
    fresh["net"].pages["https://busy.example/robots.txt"] = page("slow down", "text/plain", 429)
    fresh["net"].pages["https://busy.example/a"] = html_page("A", "words " * 100)
    assert corner_browse.fetch_page("https://busy.example/a") is None
    assert "https://busy.example/a" not in fresh["net"].urls()


@pytest.mark.parametrize("code", [429, 503])
def test_a_site_that_answers_slow_down_is_left_alone_for_a_while(fresh, code):
    turn_on()
    fresh["net"].pages["https://busy.example/robots.txt"] = ROBOTS_OK
    fresh["net"].pages["https://busy.example/a"] = page("later", status=code, extra={"retry-after": "120"})
    fresh["net"].pages["https://busy.example/b"] = html_page("B", "words " * 100)
    assert corner_browse.fetch_page("https://busy.example/a") is None
    assert corner_browse.fetch_page("https://busy.example/b") is None
    assert "https://busy.example/b" not in fresh["net"].urls()
    corner_browse._cooling.clear()
    assert corner_browse.fetch_page("https://busy.example/b")


def test_a_page_that_is_empty_without_javascript_is_skipped_and_not_counted(fresh):
    turn_on()
    fresh["net"].pages["https://app.example/robots.txt"] = ROBOTS_OK
    fresh["net"].pages["https://app.example/a"] = page('<html><head><title>App</title></head><body><div id="root"></div><script src="/a.js"></script></body></html>')
    fresh["net"].pages["https://app.example/short"] = page("<html><title>S</title><body>A short note.</body></html>")
    assert corner_browse.fetch_page("https://app.example/a") is None
    assert corner.state["session_pages"] == 0
    assert ("page", "skipped", "https://app.example/a") in statuses()
    assert corner_browse.fetch_page("https://app.example/short")


HOSTILE = {"unclosed script": "<script>" * 40000, "angle brackets": "<" * 120000, "links": "<a href=" * 30000, "images": "<img " * 40000,
           "titles": "<title>" * 30000, "comments": "<!--" * 50000, "inputs": "<input " * 30000}


@pytest.mark.parametrize("name", HOSTILE)
def test_a_hostile_page_is_read_quickly(fresh, name):
    turn_on()
    fresh["net"].pages["https://evil.example/robots.txt"] = ROBOTS_OK
    fresh["net"].pages["https://evil.example/a"] = page("<p>" + "words " * 50 + "</p>" + HOSTILE[name])
    start = time.monotonic()
    corner_browse.fetch_page("https://evil.example/a")
    assert time.monotonic() - start < 4, name


def test_text_links_and_pictures_still_come_out_of_an_ordinary_page():
    h = ('<html><head><title>T &amp; U</title><style>p{}</style></head><body><nav>menu</nav><script>var a="<p>";</script>'
         '<p class="x">Hello <b>there</b></p><a href="/next">Next page</a><img src="/p.png" alt="pic" width="400">'
         '<footer>bye</footer><noscript>no</noscript><script>unclosed')
    assert web._text(h) == "T & U Hello there Next page"
    assert corner_browse._title(h) == "T & U"
    assert corner_browse._links(h, "https://e.example/") == [{"url": "https://e.example/next", "text": "Next page"}]
    assert corner_browse._images(h, "https://e.example/") == [{"url": "https://e.example/p.png", "alt": "pic"}]


def answer(status, text):
    return lambda *a, **k: types.SimpleNamespace(status_code=status, text=text)


RESULT = '<a rel="nofollow" class="result__a" href="{u}">{t}</a> <a class="result__snippet" href="{u}">about {t}</a>'


@pytest.mark.parametrize("status,text", [(202, "<div class='anomaly-modal'>bots</div>"), (429, "slow"), (403, "no")])
def test_a_search_that_is_turned_away_says_so(monkeypatch, status, text):
    monkeypatch.setattr(web.httpx, "post", answer(status, text))
    r = web.web_search("antenna")
    assert r["blocked"] is True and "turned away" in r["error"]


def test_an_empty_search_is_not_reported_as_turned_away(monkeypatch):
    monkeypatch.setattr(web.httpx, "post", answer(200, "<div class='no-results'>No results.</div>"))
    assert "blocked" not in web.web_search("antenna")


def test_adverts_are_not_search_results(monkeypatch):
    text = RESULT.format(u="https://duckduckgo.com/y.js?ad_domain=ads.example&amp;u3=x", t="Advert") + RESULT.format(u="https://real.example/a", t="Real")
    monkeypatch.setattr(web.httpx, "post", answer(200, text))
    assert [x["url"] for x in web.web_search("antenna")] == ["https://real.example/a"]


def test_the_corner_stops_searching_for_a_while_after_being_turned_away(monkeypatch, fresh):
    turn_on()
    calls = []
    monkeypatch.setattr(web, "web_search", lambda q: calls.append(q) or {"error": "The search site turned away the request.", "blocked": True})
    assert corner_browse.search_web("yagi") == []
    assert corner_browse.search_web("dipole") == []
    assert calls == ["yagi"]
    corner_browse._cooling.clear()
    corner_browse.search_web("loop")
    assert calls == ["yagi", "loop"]


def test_a_hostile_recipe_page_is_read_quickly():
    start = time.monotonic()
    assert web.parse_recipe('<script type="application/ld+json">' * 20000) is None
    assert time.monotonic() - start < 4
