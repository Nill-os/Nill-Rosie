import hashlib
import hmac
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import jsdom_path
import server

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "static"
FILES = [p for p in (STATIC / "pages.js", STATIC / "pages_private.js") if p.exists()]
KEY = b"pages-test-key-0123456789abcdef0123456789"


@pytest.fixture
def client(monkeypatch, tmp_path):
    (tmp_path / "sec").mkdir()
    (tmp_path / "sec" / "session_key").write_bytes(KEY)
    monkeypatch.setattr(server, "SECRETS", tmp_path / "sec")
    c = TestClient(server.app)
    c.cookies.set("assistant_session", hmac.new(KEY, b"assistant-ok", hashlib.sha256).hexdigest())
    return c


def test_new_files_are_loaded_and_served(client):
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    scripts = re.findall(r'<script src="/([\w.]+)', html)
    assert scripts[scripts.index("app.js") + 1] == "pages.js"
    assert 'href="/pages.css"' in html
    for name in [p.name for p in FILES] + ["pages.css"]:
        r = client.get("/" + name)
        assert r.status_code == 200 and r.text == (STATIC / name).read_text(encoding="utf-8")


def _used():
    out = set()
    for f in FILES:
        for m in re.finditer(r"""(['"`])(/api/[^'"`]*)\1""", f.read_text(encoding="utf-8")):
            out.add(re.sub(r"\$\{[^}]*\}", "1", m.group(2)).split("?")[0])
    return out


def _paths():
    seen = []

    def walk(routes):
        for r in routes:
            if getattr(r, "path", None) is not None:
                seen.append(r.path)
            inner = getattr(r, "original_router", None)
            if inner:
                walk(inner.routes)

    walk(server.app.routes)
    return seen


def test_every_route_the_pages_call_exists():
    patterns = [re.compile(re.sub(r"\{[^}]*\}", "[^/]+", p) + r"\Z") for p in _paths() if p.startswith("/api/")]
    used = _used()
    assert len(used) >= 8

    def known(u):
        if u.endswith("/"):
            return any(p.match(u + "1") for p in patterns)
        return any(p.match(u) for p in patterns) or (u.endswith("/1") and any(p.match(u[:-1] + "cancel") for p in patterns))

    assert [u for u in sorted(used) if not known(u)] == []


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.name)
def test_data_never_becomes_markup(path):
    text = path.read_text(encoding="utf-8")
    assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|\bhtml\s*:|\bmdNode\b|\bfmt\(|window\.confirm", text)


def test_menu_has_today_after_chat_and_one_job_hunt():
    app = (STATIC / "app.js").read_text(encoding="utf-8")
    nav = app[app.index("const NAV"):app.index("const TABS")]
    assert re.findall(r"\['([a-z]+)',", nav)[:2] == ["home", "today"]
    assert "VIEWS.jobhunt" not in app
    assert "queue: [['queue', 'Work queue'], ['schedules', 'Schedules']]" in app


def test_public_copy_has_no_calls_or_job_hunt(tmp_path, monkeypatch):
    if not (ROOT / "ops" / "export_public.py").exists():
        pytest.skip("public copy")
    monkeypatch.syspath_prepend(str(ROOT / "ops"))
    import export_public
    out = tmp_path / "out"
    problems = export_public.export(out, worktree=True)
    assert [p for p in problems if re.match(r"static/|ops/|tests/(test_pages|js/pages)", p)] == []
    assert (out / "static" / "pages.js").exists() and (out / "static" / "pages.css").exists()
    assert not (out / "static" / "pages_private.js").exists()
    assert "pages_private" not in (out / "static" / "index.html").read_text(encoding="utf-8")
    app = (out / "static" / "app.js").read_text(encoding="utf-8")
    nav = app[app.index("const NAV"):app.index("const TABS")]
    assert "'today'" in nav and "'queue'" in nav and "'calls'" not in nav and "'jobhunt'" not in nav


@pytest.fixture(scope="module")
def page():
    node, dom = shutil.which("node"), jsdom_path.find()
    if not node or not dom:
        pytest.skip("node and jsdom needed")
    r = subprocess.run([node, str(ROOT / "tests" / "js" / "pages_ui.js"), str(STATIC)], capture_output=True,
                       text=True, timeout=60, env={**os.environ, "ROSIE_JSDOM": dom})
    out = json.loads(r.stdout.strip().splitlines()[-1])
    if "skip" in out:
        pytest.skip(out["skip"])
    assert "crash" not in out, out.get("crash")
    return out


def test_today_names_failed_sections_and_keeps_the_rest(page):
    text = page["today"]["text"]
    assert "Good " in text and "Sam" in text
    assert "Could not load what is next. Not signed in." in text
    assert "Could not load your calendar." in text and "Could not load tasks. This broke." in text
    assert "Full detail line" in text and "Mail that needs a reply" in text


def test_today_shows_mail_as_text_and_drops_bad_links(page):
    t = page["today"]
    assert t["imgs"] == 0 and not t["pwned"] and "<img" in t["text"]
    assert not any(str(h).startswith("javascript") for h in t["hrefs"])


def test_repeated_clicks_approve_once(page):
    assert page["approves"] == 1


def test_what_a_caller_said_stays_text(page):
    if not page["private"]:
        pytest.skip("public copy")
    c = page["calls"]
    assert c["imgs"] == 0 and not c["pwned"] and c["text"].count("<img") >= 3


def test_browser_list_is_moved_once_and_only_marked_after_success(page):
    if not page["private"]:
        pytest.skip("public copy")
    assert page["importFailed"]["flag"] is None and page["importFailed"]["kept"]
    assert "Disk is full." in page["importFailed"]["jobs"]["text"]
    assert not any(str(h).startswith("javascript") for h in page["importFailed"]["jobs"]["hrefs"])
    assert page["imports"] == 2
    assert page["imported"] == {"flag": "true", "kept": True}


def test_an_applying_job_can_be_settled(page):
    if not page["private"]:
        pytest.skip("public copy")
    assert page["patches"] == [["/api/jobhunt/3", {"status": "applied"}], ["/api/jobhunt/3", {"status": "saved"}]]


def test_a_page_reached_from_the_menu_finishes_loading(page):
    assert "Loading" not in page["today"]["text"]
    if page["private"]:
        assert "Loading" not in page["calls"]["text"] and "Loading" not in page["importFailed"]["jobs"]["text"]
