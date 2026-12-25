import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
MAIN = ROOT / "android/app/src/main"
JAVA = next(MAIN.glob("java/com/*/assistant"))

HARNESS = """
public class Harness {
    public static void main(String[] a) {
        if (a[0].equals("same")) System.out.print(app.rosie.assistant.Trust.same(a[1], a[2]));
        else System.out.print(app.rosie.assistant.Trust.shim(a[1], a[2], new String[]{"ping"}));
    }
}
"""


@pytest.fixture(scope="module")
def java(tmp_path_factory):
    if not shutil.which("javac"):
        pytest.skip("no javac")
    out = tmp_path_factory.mktemp("trust")
    (out / "Harness.java").write_text(HARNESS)
    subprocess.run(["javac", "-d", str(out), str(JAVA / "Trust.java"), str(out / "Harness.java")], check=True)
    return lambda *args: subprocess.run(["java", "-cp", str(out), "Harness", *args], capture_output=True, text=True, check=True).stdout


@pytest.mark.parametrize("url,same", [
    ("https://pc.example.test/#/chat", True),
    ("https://PC.example.test:443/app.js?x={a|b}", True),
    ("https://pc.example.test:8771/", False),
    ("http://pc.example.test/", False),
    ("https://pc.example.test.evil.test/", False),
    ("https://pc.example.test@evil.test/", False),
    ("https://evil.test\\@pc.example.test/", False),
    ("https://evil.test/https://pc.example.test/", False),
    ("intent://pc.example.test/", False),
    ("data:text/html,x", False),
    ("", False),
])
def test_origin_needs_scheme_host_and_port(java, url, same):
    assert java("same", "https://pc.example.test", url) == str(same).lower()


NODE = """
const vm = require('vm');
const script = process.argv[1], origin = process.argv[2];
const seen = [], events = [];
const window = { _rosieNative: { ping: (...a) => { seen.push(a); return 'pong'; } }, dispatchEvent: (e) => events.push([e.type, !!window.AndroidBridge]) };
const sandbox = { window, location: { origin }, Event: function (type) { this.type = type; } };
vm.runInNewContext(script, sandbox);
vm.runInNewContext(script, sandbox);
const made = !!window.AndroidBridge;
if (made) window.AndroidBridge.ping(1);
process.stdout.write(JSON.stringify([made, seen, events]));
"""


@pytest.mark.parametrize("origin,expect", [
    ("https://pc.example.test", '[true,[["tok123",1]],[["rosie-bridge",true]]]'),
    ("https://pc.example.test:8771", "[false,[],[]]"),
])
def test_bridge_is_only_defined_on_the_trusted_origin(java, origin, expect):
    if not shutil.which("node"):
        pytest.skip("no node")
    script = java("shim", "https://pc.example.test", "tok123")
    r = subprocess.run(["node", "-e", NODE, script, origin], capture_output=True, text=True, check=True)
    assert r.stdout == expect


def main_activity():
    return (JAVA / "MainActivity.java").read_text()


def test_every_bridge_method_checks_the_token():
    src = main_activity()
    methods = re.findall(r"@JavascriptInterface public [^(]+?(\w+)\(([^)]*)\)\s*\{\s*([^\n]*)", src)
    assert len(methods) > 20
    for name, params, first in methods:
        assert params.startswith("String k"), name
        assert first.startswith("if (!ok(k)) return"), name
    assert 'addJavascriptInterface(new Bridge(), Trust.NATIVE)' in src


def test_page_script_cannot_change_the_address():
    src = main_activity()
    allowed = re.search(r"PAGE_STRINGS = [^;]*?\((.*?)\);", src).group(1)
    assert '"sound_style"' in allowed and '"url"' not in allowed
    body = src.split("void setPref(String k, String n, String v)", 1)[1].split("\n        }", 1)[0]
    assert "if (PAGE_STRINGS.contains(n)) prefs.edit().putString(n, v)" in body


def test_only_the_private_entry_can_start_the_microphone():
    manifest = (MAIN / "AndroidManifest.xml").read_text()
    alias = re.search(r"<activity-alias[^>]*>", manifest, re.S).group(0)
    assert 'android:name=".OwnEntry"' in alias and 'android:exported="false"' in alias
    shortcuts = (MAIN / "res/xml/shortcuts.xml").read_text()
    targets = re.findall(r'android:targetClass="([^"]+)"', shortcuts)
    assert len(targets) == 4 and set(targets) == {"app.rosie.assistant.OwnEntry"}
    src = main_activity()
    handler = src.split("void handleIntent(Intent i)", 1)[1].split("\n    }\n", 1)[0]
    gate = handler.index("if (!own) return;")
    for extra in ('"talk"', '"train"', '"selftest"', '"page"'):
        assert handler.index(extra) > gate


def test_a_button_with_no_name_is_confirmed_before_the_tap():
    src = (JAVA / "RosieAccessibilityService.java").read_text()
    body = src.split("JSONObject tap(String target, boolean force)", 1)[1].split("\n    }", 1)[0]
    assert "AccessibilityNodeInfo n = find(target);" in body
    guard = 'if (!force && label.trim().isEmpty()) return new JSONObject().put("needs_confirm", true).put("label", "a button with no name")'
    assert guard in body
    assert body.index("label = text(c)") < body.index(guard) < body.index("performAction") < body.index("dispatchGesture")
    assert src.count("performAction(AccessibilityNodeInfo.ACTION_CLICK)") == 1


def test_a_blocked_address_shows_the_offline_card_instead_of_reloading_in_a_loop():
    body = main_activity().split("void onPageStarted", 1)[1].split("@Override", 1)[0]
    assert "v.stopLoading(); blocked(); return;" in body
    assert "loadUrl" not in body


def test_release_builds_on_windows_open_no_console():
    first = (ROOT / "desktop/src/main.rs").read_text().splitlines()[0]
    assert first == '#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]'


def test_settings_redraws_when_the_phone_bridge_arrives_late():
    app = (Path(__file__).resolve().parent.parent / "static" / "app.js").read_text()
    assert "addEventListener('rosie-bridge'" in app


RETRY_HARNESS = """
public class RetryHarness {
    public static void main(String[] a) {
        int failed = 0;
        StringBuilder out = new StringBuilder();
        for (String ran : a) {
            failed = app.rosie.assistant.Retry.count(failed, Long.parseLong(ran));
            long delay = app.rosie.assistant.Retry.delay(failed);
            out.append(delay).append(' ');
            if (delay < 0) break;
            failed++;
        }
        System.out.print(out.toString().trim());
    }
}
"""


@pytest.fixture(scope="module")
def retry(tmp_path_factory):
    if not shutil.which("javac"):
        pytest.skip("no javac")
    out = tmp_path_factory.mktemp("retry")
    (out / "RetryHarness.java").write_text(RETRY_HARNESS)
    subprocess.run(["javac", "-d", str(out), str(JAVA / "Retry.java"), str(out / "RetryHarness.java")], check=True)
    return lambda *ran: subprocess.run(["java", "-cp", str(out), "RetryHarness", *map(str, ran)], capture_output=True, text=True, check=True).stdout


def test_wake_retries_grow_and_stop(retry):
    assert retry(0, 0, 0, 0, 0, 0, 0) == "1000 2000 4000 8000 16000 -1"


def test_wake_retry_count_restarts_only_after_a_healthy_run(retry):
    assert retry(0, 0, 60000, 60001, 0) == "1000 2000 4000 1000 2000"


def wake_service():
    return (JAVA / "WakeService.java").read_text()


def test_dead_wake_loop_never_keeps_the_listening_notification():
    src = wake_service()
    listen = src[src.index("private void listen()"):src.index("private void hear()")]
    assert "Retry.delay(" in listen and "status(false" in listen
    assert "stopSelf()" in src[src.index("private void giveUp()"):src.index("private void hear()")]
    assert "startForeground(1, n" in src and "Notification n = status(!deaf)" in src
