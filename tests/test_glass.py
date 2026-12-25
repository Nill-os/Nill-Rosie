import re
import subprocess
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "static"
CSS = (STATIC / "app.css").read_text(encoding="utf-8")
DECK = (STATIC / "deck" / "deck.css").read_text(encoding="utf-8")
JS = (STATIC / "app.js").read_text(encoding="utf-8")
BLUR_OK = re.compile(r"(#side|\.menu|#slash|\.modal|\.modalbg|\.dialog|body\.side-open #scrim)$")
CLASSES = (".pagehead", ".glass-card", ".lrow", ".dot", ".approve", ".stat", ".seg", ".emptystate", ".timeline")


def blurred(css):
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    out = []
    for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
        if any(v.strip().split("!")[0].strip() != "none" for v in re.findall(r"backdrop-filter\s*:\s*([^;]+)", body)):
            if "@supports" not in selectors:
                out += [s.strip() for s in selectors.split(",")]
    return out


def test_blur_only_on_sidebar_menus_drawers_dialogs():
    found = blurred(CSS)
    assert found, "no blur collected"
    assert [s for s in found if not BLUR_OK.search(s)] == []
    assert [s for s in blurred(DECK) if not BLUR_OK.search(s)] == []
    assert blurred(".card{backdrop-filter:blur(2px)}") == [".card"]
    assert not BLUR_OK.search(".card")
    print("PASS: blur is limited to sidebar, menus, drawers, and dialogs")


def test_solid_fallbacks_and_still_background():
    assert "@media (prefers-reduced-transparency:reduce)" in CSS
    assert "@supports not ((backdrop-filter:blur(1px)) or (-webkit-backdrop-filter:blur(1px)))" in CSS
    assert not re.search(r"body::before\{[^}]*animation:(?!none)", CSS)
    assert not re.search(r"transition\s*:\s*all\b", CSS)
    print("PASS: solid fallbacks exist and nothing animates the background")


def test_reusable_classes_and_tokens():
    for cls in CLASSES:
        assert re.search(re.escape(cls) + r"(?![\w-])[^{}]*\{", CSS), cls
    for token in ("--r-1", "--r-2", "--r-pill", "--s1", "--s2", "--s3", "--s4", "--s5", "--glass", "--edge", "--depth"):
        assert token + ":" in CSS, token
    assert not re.search(r"\.no-such-class[^{}]*\{", CSS)
    print("PASS: reusable classes and tokens are defined")


def test_errors_retry_dialogs_are_accessible_no_native_prompt():
    assert "const errorState = " in JS and "Try again" in JS
    assert "'aria-modal': 'true'" in JS and "'Escape'" in JS
    native = re.compile(r"(?<![\w.])prompt\(")
    assert native.search("const x = prompt('a')")
    pages = sorted(STATIC.glob("*.js"))
    assert len(pages) > 4
    for page in pages:
        assert not native.search(page.read_text(encoding="utf-8")), page.name
    print("PASS: errors offer retry and dialogs are accessible")


def test_aurora_lights_are_not_covered_by_the_body():
    assert 'html[data-theme="aurora"] body{background:transparent}' in CSS
    print("PASS: the aurora background shows behind the panels")


def test_the_deck_has_the_aurora_theme_too():
    js = (STATIC / "deck" / "deck.js").read_text(encoding="utf-8")
    css = (STATIC / "deck" / "deck.css").read_text(encoding="utf-8")
    assert "['aurora', 'cyberdeck', 'jetsons']" in js
    assert 'html[data-theme="aurora"]{' in css
    print("PASS: the Agent Deck follows the Aurora theme")


RAW_LINK = re.compile(r"href: [\w.\[\]]*\b(?:url|listing_url)\b")


def test_a_link_from_outside_data_never_runs_code():
    js = JS[JS.index("const LINK_KINDS = "):JS.index("function h(tag")]
    script = "const location = { href: 'http://127.0.0.1:8765/#/home' };\n" + js + """
const out = ['javascript:alert(1)', ' JavaScript:alert(1)', 'java\\nscript:alert(1)', 'data:text/html,x', 'vbscript:x', 'file:///etc/passwd', 'https://a.example/1', 'mailto:a@b.example', '#/home', '/api/x'].map(safeHref);
console.log(out.map((x) => (x ? 1 : 0)).join(''));
"""
    got = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout.strip()
    assert got == "0000001111"
    assert "k === 'href' && !safeHref(v)" in JS
    print("PASS: a link from email, meeting, or web data opens only a web, mail, or phone address")


def aurora_rules():
    return "\n".join(line for line in CSS.splitlines() if 'data-theme="aurora"' in line)


def rgba(text):
    r, g, b, a = text.split(",")
    return (int(r), int(g), int(b)), float(a)


def over(top, under):
    color, alpha = top
    return tuple(alpha * t + (1 - alpha) * u for t, u in zip(color, under))


def luminance(color):
    f = [c / 255 / 12.92 if c / 255 <= 0.03928 else ((c / 255 + 0.055) / 1.055) ** 2.4 for c in color]
    return 0.2126 * f[0] + 0.7152 * f[1] + 0.0722 * f[2]


def test_cards_are_translucent_glass_over_the_aurora():
    alpha = float(re.search(r"--glass:rgba\(\d+,\d+,\d+,([.\d]+)\)", aurora_rules()).group(1))
    assert 0.45 <= alpha <= 0.6
    assert "--sheen-fill:linear-gradient(" in aurora_rules()
    assert "background:var(--bg)" not in JS
    print("PASS: cards let the aurora show through and no row is painted solid")


def test_text_stays_readable_over_the_brightest_glass():
    css = aurora_rules()
    lights = [rgba(m) for m in re.findall(r"radial-gradient\([^()]*?rgba\(([\d,.]+)\)", re.search(r"body::before\{background:(radial-gradient[^}]*)\}", css).group(1))]
    assert len(lights) == 3
    glass = rgba(re.search(r"--glass:rgba\(([\d,.]+)\)", css).group(1))
    sheen = rgba(re.search(r"--sheen-fill:linear-gradient\(\d+deg,rgba\(([\d,.]+)\)", css).group(1))
    brightest = (10, 10, 10)
    for light in lights:
        brightest = over(light, brightest)
    surface = over(sheen, over(glass, brightest))
    block = re.search(r'html\[data-theme="aurora"\]\{(--bg:[^}]*)\}', CSS).group(1)
    var = dict(re.findall(r"--([\w-]+):#([0-9A-Fa-f]{6})", block))
    ratios = {}
    for name in ("fg", "mute", "acc", "pur", "ok", "warn", "bad", "pink", "claude"):
        text = luminance(tuple(int(var[name][i:i + 2], 16) for i in (0, 2, 4)))
        ratios[name] = (text + 0.05) / (luminance(surface) + 0.05)
    assert min(ratios.values()) >= 4.5, ratios
    assert (luminance((255, 255, 255)) + 0.05) / (luminance((0, 0, 0)) + 0.05) > 20
    print("PASS: every text color is 4.5:1 with all three lights stacked behind the glass")


def test_the_menu_and_chat_list_scroll_together_above_a_fixed_footer():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    column = html.split('<div class="sidecol">')[1].split('id="foot"')[0]
    assert 'id="nav"' in column and 'id="chats"' in column
    assert "#side>.sidecol{flex:1 1 0;min-height:0;overflow-y:auto" in CSS
    assert "max-height:500px" not in CSS
    print("PASS: the sidebar has one scrolling column and a footer below it")


def test_home_says_plainly_that_the_calendar_is_not_connected():
    home = JS.split("VIEWS.home = async () => {")[1].split("\nfunction ago(")[0]
    assert "Google Calendar is not connected" in JS
    assert home.count("calendarDown(d.calendar_error)") == 2
    assert not re.search(r"const ask\b", home)
    print("PASS: a missing sign-in is one quiet line and home does not shadow ask()")
