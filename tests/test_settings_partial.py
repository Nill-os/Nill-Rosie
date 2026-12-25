from pathlib import Path

APP = (Path(__file__).resolve().parent.parent / "static" / "app.js").read_text()


def test_settings_opens_when_one_part_does_not_answer():
    start = APP.index("VIEWS.settings = async")
    loads = APP[start:APP.index("const A = au.settings", start)]
    for path in ("/api/dictation", "/api/mcp", "/api/health", "/api/models", "/api/ctx", "/api/security"):
        assert f"J('{path}').catch(" in loads, path
