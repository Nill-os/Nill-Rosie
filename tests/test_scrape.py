import httpx

import web


def serve(monkeypatch, pages, ips=None):
    calls, asked = [], []

    def handler(req):
        name = req.headers["host"]
        url = f"{req.url.scheme}://{name}{req.url.path}"
        calls.append((url, req.url.host))
        out = pages(url) if callable(pages) else pages[url]
        return out

    def resolve(host):
        asked.append(host)
        return (ips or {}).get(host, ["93.184.216.34"])

    monkeypatch.setattr(web, "_private_host", lambda u: False)
    monkeypatch.setattr(web, "_resolve", resolve)
    monkeypatch.setattr(web, "_public_transport", httpx.MockTransport(handler))
    return calls, asked


def go(status=200, body=b"", location=None):
    return httpx.Response(status, content=body, headers={"location": location} if location else {})


def test_fetch_url_reads_the_page_at_the_checked_address(monkeypatch):
    calls, asked = serve(monkeypatch, {"https://a.test/x": go(body=b"<html><script>no</script><p>Hello there</p></html>")})
    out = web.fetch_url("https://a.test/x")
    assert out == {"url": "https://a.test/x", "status": 200, "text": "Hello there"}
    assert calls == [("https://a.test/x", "93.184.216.34")] and asked == ["a.test"]


def test_redirects_are_followed_and_every_hop_is_checked(monkeypatch):
    pages = {"https://a.test/x": go(301, location="/y"), "https://a.test/y": go(302, location="https://b.test/z"),
             "https://b.test/z": go(body=b"done")}
    calls, asked = serve(monkeypatch, pages)
    out = web.scrape("https://a.test/x")
    assert out["url"] == "https://b.test/z" and out["html"] == "done"
    assert asked == ["a.test", "a.test", "b.test"]


def test_a_redirect_to_this_pc_or_the_lan_is_refused(monkeypatch):
    calls, _ = serve(monkeypatch, {"https://a.test/x": go(302, location="http://lan.test/")}, ips={"lan.test": ["10.0.0.8"]})
    out = web.scrape("https://a.test/x")
    assert "local network" in out["error"] and [u for u, _ in calls] == ["https://a.test/x"]  # board #888 safety-lan-never-requested


def test_a_huge_page_is_cut_off(monkeypatch):
    serve(monkeypatch, {"https://a.test/x": go(body=b"x" * (web.PAGE_MAX_BYTES + 1))})
    assert web.scrape("https://a.test/x") == {"error": "Too big.", "url": "https://a.test/x"}


def test_too_many_redirects_and_fetch_errors(monkeypatch):
    serve(monkeypatch, lambda url: go(302, location=url + "x"))
    assert "too many redirects" in web.scrape("https://a.test/", max_hops=3)["error"]

    def boom(url):
        raise httpx.ConnectTimeout("slow")
    serve(monkeypatch, boom)
    assert web.fetch_url("https://a.test/") == {"error": "ConnectTimeout: slow"}


def test_scrapling_is_installed_for_rosie():
    import pytest
    fetchers = pytest.importorskip("scrapling.fetchers")  # board #888 quirk-public-ci-test-reqs
    assert callable(fetchers.Fetcher.get)
