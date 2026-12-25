import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

APP = (Path(__file__).resolve().parent.parent / "static" / "app.js").read_text(encoding="utf-8")


def render(text):
    node = shutil.which("node")
    assert node, "node is needed to run static/app.js fmt"
    src = re.search(r"^function fmt\(.*?^\}$", APP, re.S | re.M).group(0)
    script = src + "\nprocess.stdout.write(fmt(" + json.dumps(text) + "));"
    return subprocess.run([node, "-e", script], capture_output=True, text=True, check=True).stdout


def hrefs(out):
    return re.findall(r'<a href="([^"]*)"', out)


@pytest.mark.parametrize("url", [
    'x" autofocus onfocus="alert(1)', "javascript:alert(1)", "JavaScript:alert(1)", " javascript:alert(1", "data:text/html,x",
    "vbscript:x", "//evil.example/a", "/\\evil.example", "https://a.example/\\b", "/\t/evil.example", "/a\n/b", "relative/path",
    "#top", "https://a.example/`x`", "https://a.example/**x**",
])
def test_unsafe_link_stays_text(url):
    out = render(f"[Click]({url})")
    assert "<a" not in out, out
    assert "Click" in out


@pytest.mark.parametrize("url", ["https://a.example/p?q=1", "http://a.example", "HTTPS://a.example", "#/notes/x.md", "/api/corner/img/1"])
def test_safe_link_is_a_link(url):
    assert hrefs(render(f"[Read]({url})")) == [url]


def test_quotes_are_escaped_everywhere():
    assert render("say \"hi\" & 'bye'") == "say &quot;hi&quot; &amp; &#39;bye&#39;"
    out = render('[a](https://a.example/"onmouseover="x)')
    assert hrefs(out) == ["https://a.example/&quot;onmouseover=&quot;x"], out
    assert not re.search(r"\son\w+=\"", out)


def test_brackets_in_a_link_cannot_be_rewritten_by_the_notes_search():
    out = render("[a](https://a.example/[onmouseover=alert(1)//)")
    href = hrefs(out)
    assert href and "[" not in href[0] and "]" not in href[0], out
    assert hrefs(render("[a](http://[::1]/x)")) == ["http://&#91;::1&#93;/x"]
