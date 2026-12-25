import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

import jsdom_path

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def page():
    node, dom = shutil.which("node"), jsdom_path.find()
    if not node or not dom:
        pytest.skip("node and jsdom needed")
    r = subprocess.run([node, str(ROOT / "tests" / "js" / "errors_ui.js"), str(ROOT / "static")], capture_output=True,
                       text=True, timeout=60, env={**os.environ, "ROSIE_JSDOM": dom})
    out = json.loads(r.stdout.strip().splitlines()[-1])
    if "skip" in out:
        pytest.skip(out["skip"])
    assert "crash" not in out, out.get("crash")
    return out


def test_a_failed_delete_is_shown_once(page):
    assert page["del"] == ["Something went wrong while saving."]


def test_an_unreachable_server_is_shown(page):
    assert page["offline"] == ["Couldn't reach Rosie. Check that it is running."]


def test_other_page_errors_are_not_toasted(page):
    assert page["other"] == []


def test_a_clash_shows_and_cancel_adds_nothing(page):
    c = page["cancel"]
    assert "Math class (14:00 to 15:00)" in c["modal"] and "Add anyway" in c["modal"]
    assert c["firstToasts"] == [] and c["posts"] == [False] and c["toasts"] == []


def test_add_anyway_sends_the_double_book_choice(page):
    a = page["anyway"]
    assert a["posts"] == [False, True]
    assert a["toasts"] == ["Added to the PRIMARY calendar"]
