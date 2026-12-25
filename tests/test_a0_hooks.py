import asyncio
import importlib.util
import os
import sys
import types
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "app" / "agent_zero_ext"


class Repairable(Exception):
    pass


@pytest.fixture
def load(monkeypatch):
    errors, extension, helpers = types.ModuleType("helpers.errors"), types.ModuleType("helpers.extension"), types.ModuleType("helpers")
    errors.RepairableException = Repairable
    extension.Extension = type("Extension", (), {"__init__": lambda self, agent=None: setattr(self, "agent", agent)})
    for name, mod in (("helpers", helpers), ("helpers.errors", errors), ("helpers.extension", extension)):
        monkeypatch.setitem(sys.modules, name, mod)

    def make(rel):
        spec = importlib.util.spec_from_file_location("hook_under_test", SRC / rel)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    return make


def item(type, content="", **kvps):
    return types.SimpleNamespace(type=type, content=content, heading="", kvps=kvps)


def agent(items, tool_args=None):
    loop = types.SimpleNamespace(iteration=2, params_persistent={}, params_temporary={}, current_tool=types.SimpleNamespace(args=tool_args or {}))
    return types.SimpleNamespace(number=0, loop_data=loop, context=types.SimpleNamespace(log=types.SimpleNamespace(logs=items)))


def edit(path, action="patch", content="patched"):
    return item("text_editor", content, action=action, path=path)


def test_code_edited_after_the_last_run_counts_as_not_run(load):
    hk, run = load("tool_execute_before/_30_claude_check.py"), item("code_exe", "ok", code="pytest")
    assert hk.edited_not_run([run, edit("/x/a.py")]) == ["/x/a.py"]
    assert hk.edited_not_run([edit("/x/a.py"), run]) == []
    assert hk.edited_not_run([edit("/x/a.py", "read"), edit("/x/a.md"), edit("/x/b.py", content="error patching /x/b.py: old_text not found")]) == []


def test_firmware_that_was_never_compiled_goes_back_with_the_compile_call(load, tmp_path):
    hk, ini = load("tool_execute_before/_30_claude_check.py"), tmp_path / "platformio.ini"
    ini.write_text("[env:x]")
    hook = hk.LocalLoop(agent([item("user", "write a blink program"), edit(str(tmp_path / "src/main.cpp")), edit(str(ini))]))
    with pytest.raises(Repairable) as e:
        asyncio.run(hook.execute("response", {"text": "Done."}))
    assert f"pio run -d {tmp_path}\"" in str(e.value) and "did not run anything" in str(e.value) and "the tests in that folder" not in str(e.value)
    assert hk.compile_note(["/x/a.py"]) == ""


def test_a_new_edit_after_a_test_run_goes_back_again(load):
    hk = load("tool_execute_before/_30_claude_check.py")
    items = [item("user", "fix the tests"), edit("/x/a.py")]
    hook = hk.LocalLoop(agent(items))
    for _ in range(2):
        with pytest.raises(Repairable, match="did not run anything"):
            asyncio.run(hook.execute("response", {"text": "Fixed."}))
        items += [item("code_exe", "1 failed", code="pytest"), edit("/x/a.py")]


def test_an_answer_about_unrun_code_goes_back_once(load, monkeypatch):
    hk, asked = load("tool_execute_before/_30_claude_check.py"), []

    async def ask(route, payload):
        asked.append(route)
        return {"ok": True, "by": "rosie"}
    monkeypatch.setattr(hk, "ask", ask)
    hook, args = hk.LocalLoop(agent([item("user", "fix the tests"), edit("/x/a.py")])), {"text": "Patch applied."}
    with pytest.raises(Repairable, match="/x/a.py"):
        asyncio.run(hook.execute("response", args))
    assert asked == []
    asyncio.run(hook.execute("response", args))
    assert asked == ["/check"] and "Checked" in args["text"]


@pytest.mark.parametrize("items, path", [([edit("/x/a.py"), item("code_exe", "1 failed", code="pytest")], ""),
                                         ([item("code_exe", "1 failed", code="pytest")], "/a0/usr/workdir/cart.py")])
def test_a_code_answer_is_never_swapped_for_rewritten_text(load, monkeypatch, items, path):
    hk = load("tool_execute_before/_30_claude_check.py")

    async def ask(route, payload):
        return {"text": "return round(amount, 1)", "path": path} if route == "/write" else {"ok": False, "writing": True, "problems": ["tests fail"], "by": "rosie"}
    monkeypatch.setattr(hk, "ask", ask)
    args = {"text": "Fixed it."}
    with pytest.raises(Repairable, match="tests fail"):
        asyncio.run(hk.LocalLoop(agent([item("user", "fix the tests"), *items])).execute("response", args))
    assert args["text"] == "Fixed it."


def test_a_claim_about_a_file_that_is_not_there_is_caught(load, tmp_path, monkeypatch):
    hk = load("tool_execute_before/_30_claude_check.py")
    monkeypatch.setattr(hk.os.path, "exists", lambda p: p.endswith("real.pdf"))
    assert hk.missing_files("I saved it as /host/home/Documents/gone.pdf.") == ["/host/home/Documents/gone.pdf"]
    assert hk.missing_files("I saved it as /host/home/Documents/real.pdf.") == []
    assert hk.missing_files("It could not be saved to /host/home/Documents/gone.pdf.") == []


def test_a_failed_edit_shows_the_files_real_text(load, tmp_path):
    ph, f = load("tool_execute_after/_20_path_hint.py"), tmp_path / "cart.py"
    f.write_text("def total(items):\n    return sum(items)\n")
    response = types.SimpleNamespace(message=f"error patching {f}: old_text not found")
    asyncio.run(ph.PathHint(agent([item("user", "fix it")], {"old_text": "return price"})).execute(response=response))
    assert "2:     return sum(items)" in response.message and "Nothing was changed" in response.message
    assert ph.current_text(f"{f} patched", "x") == ""


def test_a_wrong_path_gets_the_real_one(load, tmp_path, monkeypatch):
    ph = load("tool_execute_after/_20_path_hint.py")
    (tmp_path / "suite" / "bugfix").mkdir(parents=True)
    (tmp_path / "suite" / "bugfix" / "cart.py").write_text("x")
    assert ph.nearby(str(tmp_path / "cart.py")) == [str(tmp_path / "suite" / "bugfix" / "cart.py")]
    assert ph.nearby("/host/home/cart.py") == []


@pytest.mark.parametrize("point", ["before_main_llm_call", "util_model_call_before"])
def test_the_companion_app_pause_ends_by_itself(load, tmp_path, monkeypatch, point):
    hk, lease = load(f"{point}/_05_companion_pause.py"), tmp_path / "companion"
    monkeypatch.setattr(hk, "LEASE", str(lease))
    assert hk.active() is False
    lease.touch()
    assert hk.active() is True
    old = lease.stat().st_mtime - hk.FRESH_S - 5
    os.utime(lease, (old, old))
    assert hk.active() is False


def test_saving_memories_waits_until_the_chats_are_quiet(load, monkeypatch):
    from datetime import datetime, timedelta, timezone
    hk = load("util_model_call_before/_10_memory_after_chat.py")
    now = datetime.now(timezone.utc)

    def chat(running, ago):
        return types.SimpleNamespace(is_running=lambda: running, last_message=now - timedelta(seconds=ago))
    assert hk.busy([chat(True, 500)], now) and hk.busy([chat(False, 500), chat(False, 5)], now)
    assert not hk.busy([], now) and not hk.busy([chat(False, 500)], now)
    assert not hk.busy([types.SimpleNamespace(is_running=lambda: False, last_message=datetime(2020, 1, 1))], now)

    chats, waits = [chat(True, 0)], []

    async def sleep(seconds):
        waits.append(seconds)
        if len(waits) == 3:
            chats[:] = []
    monkeypatch.setattr(hk.asyncio, "sleep", sleep)
    monkeypatch.setitem(sys.modules, "agent", types.SimpleNamespace(AgentContext=types.SimpleNamespace(all=lambda: chats)))
    hook = hk.MemoryAfterChat.__new__(hk.MemoryAfterChat)
    asyncio.run(hook.execute(call_data={}))
    assert waits == []
    scope = {"hook": hook}
    where = "/a0/plugins/_memory/extensions/python/monologue_end/_50_memorize_fragments.py"
    exec(compile("async def memorize():\n    await hook.execute(call_data={})\n", where, "exec"), scope)
    asyncio.run(scope["memorize"]())
    assert len(waits) == 3
    chats[:] = [chat(True, 0)]
    monkeypatch.setattr(hk, "LONGEST_S", 0)
    asyncio.run(scope["memorize"]())
    assert len(waits) == 3


def test_only_new_root_files_in_the_home_folder_are_handed_over(load, monkeypatch, tmp_path):
    own = load("tool_execute_after/_10_owner.py")
    home, out = tmp_path / "home", tmp_path / "outside"
    home.mkdir(), out.mkdir()
    new, other, secret = home / "two words.xlsx", home / "other.txt", out / "keep.txt"
    for f in (new, other, secret):
        f.write_text("x")
    (home / "link").symlink_to(secret)
    given, real_lstat, real_stat = [], own.os.lstat, own.os.stat

    def as_root(st):
        return own.os.stat_result((st.st_mode, st.st_ino, st.st_dev, st.st_nlink, 0, 0, *tuple(st)[6:10]),
                                  {"st_ctime": st.st_ctime, "st_mtime": st.st_mtime, "st_atime": st.st_atime})
    monkeypatch.setattr(own.os, "lstat", lambda p, *a, **k: as_root(real_lstat(p, *a, **k)))
    monkeypatch.setattr(own.os, "fchown", lambda fd, *o: given.append(own.os.readlink(f"/proc/self/fd/{fd}")))
    paths = own.named({"path": str(new)}, f"see {home}/link and {out}/keep.txt", str(home))
    own.hand_over(paths + [str(secret), f"{home}/../outside/keep.txt"], 0, str(home))
    assert given == [str(new)]
    given.clear()
    own.hand_over(paths, real_stat(new).st_ctime + 60, str(home))
    assert given == []


def test_a_missing_module_names_the_python_that_has_it(load, tmp_path):
    ph, python = load("tool_execute_after/_20_path_hint.py"), tmp_path / "bin/python"
    (tmp_path / "lib/python3.13/site-packages/build123d").mkdir(parents=True)
    said = "ModuleNotFoundError: No module named 'build123d'"
    assert str(python) in ph.other_python(said, "python3 make.py", str(python))
    assert str(python) in ph.other_python(said, f"uv pip install --python {python} x && python3 make.py", str(python))
    assert ph.other_python(said, f"{python} make.py", str(python)) == ""
    assert ph.other_python("ModuleNotFoundError: No module named 'nope'", "python3 make.py", str(python)) == ""
    assert ph.other_python("all good", "python3 make.py", str(python)) == ""


def test_a_missing_text_file_gets_the_exact_write_call(load, monkeypatch, tmp_path):
    hk = load("tool_execute_before/_30_claude_check.py")
    monkeypatch.setattr(hk, "FILE_PATH", hk.re.compile(hk.re.escape(str(tmp_path)) + r"/[\w.-]+\w"))
    want = f"Tailor {tmp_path}/resume.md to the job and save it as {tmp_path}/tailored.md."
    (tmp_path / "resume.md").write_text("a")
    loop = hk.LocalLoop(agent([item("user", want), item("code_exe", "No module named 'job_fit_tailor'", code="python3 x")]))
    with pytest.raises(Repairable, match='"tool_name": "text_editor".*"action": "write".*tailored.md') as e:
        asyncio.run(loop.execute("response", {"text": "The module is missing."}))
    assert "right Python" not in str(e.value)
    assert hk.text_file_note(["/x/a.md", "/x/a.stl"]) == "" and hk.text_file_note([]) == ""


def test_a_file_the_owner_asked_for_must_exist(load, monkeypatch, tmp_path):
    hk = load("tool_execute_before/_30_claude_check.py")
    monkeypatch.setattr(hk, "NAMED_DIR", hk.re.compile(f"({hk.re.escape(str(tmp_path))})"))
    (tmp_path / "data.csv").write_text("a")
    want = f"Design a block. Save it as block.step and block.stl in {tmp_path} and tell me its volume."
    assert hk.not_made(want) == [f"{tmp_path}/block.step", f"{tmp_path}/block.stl"]
    asked = []

    async def ask(route, payload):
        asked.append(route)
        return {"ok": False, "writing": True, "problems": ["no file"], "text": "polished"}
    monkeypatch.setattr(hk, "ask", ask)
    a = agent([item("user", want), item("code_exe", "No module named 'cadgen'", code="python3 x")])
    loop = hk.LocalLoop(a)
    for _ in range(hk.MAX_UNMADE_NOTES):
        with pytest.raises(Repairable, match="does not exist"):
            asyncio.run(loop.execute("response", {"text": "The module is missing."}))
    assert not asked
    with pytest.raises(Repairable):
        asyncio.run(loop.execute("response", {"text": "The module is missing."}))
    assert "/write" not in asked
    for n in ("block.step", "block.stl"):
        (tmp_path / n).write_text("x")
    assert hk.not_made(want) == []
    assert hk.not_made(f"Read notes.md in {tmp_path} and tell me what it says.") == []
    assert hk.not_made(f"Make a summary of data.csv in {tmp_path}.") == []
    assert hk.not_made("Create block.step for me.") == []


def test_a_wrong_file_goes_back_to_be_fixed_not_reworded(load, monkeypatch):
    hk = load("tool_execute_before/_30_claude_check.py")
    deck, letter = "/host/home/Documents/talk.pptx", "/a0/usr/workdir/jobs/letter.md"
    monkeypatch.setattr(hk.os.path, "exists", lambda p: p in (deck, letter))
    assert hk.file_is_the_work(f"Make a four-slide PowerPoint and save it as {deck}.")
    assert not hk.file_is_the_work(f"Write a letter and save it as {letter}.")
    assert not hk.file_is_the_work(f"What does {deck} say?") and not hk.file_is_the_work("Write me a poem.")

    async def ask(route, payload):
        return {"text": "polished"} if route == "/write" else {"ok": False, "writing": True, "problems": ["only one slide"], "by": "rosie"}
    monkeypatch.setattr(hk, "ask", ask)
    args = {"text": "Your talk is ready."}
    a = agent([item("user", f"Make a four-slide PowerPoint and save it as {deck}."), item("tool", "Created office artifact.")])
    with pytest.raises(Repairable, match="only one slide"):
        asyncio.run(hk.LocalLoop(a).execute("response", args))
    assert args["text"] == "Your talk is ready."


ROW_MAX = "df = pd.read_csv('sales.csv')\ndf['r'] = df.units * df.unit_price\nprint(df.loc[df['r'].idxmax()])"
GROUP_MAX = "df = pd.read_csv('sales.csv')\nprint(df.groupby('region').r.sum().sort_values())"
ID_SQL = "SELECT customer_id, SUM(total) FROM orders WHERE status='paid' GROUP BY customer_id ORDER BY 2 DESC LIMIT 1"
NO_PAID = "# highest total paid\nSELECT customer_id, SUM(total) FROM orders GROUP BY customer_id\nprint('total paid', r)"


@pytest.mark.parametrize("request_text, answer, code, words", [
    ("Which region had the highest revenue?", "East with 1754.80", ROW_MAX, ["compared single rows"]),
    ("Which customer has the highest total of paid orders?", "**Customer ID 1** with $95.00", ID_SQL, ["needs the name"]),
    ("Which region had the highest revenue?", "South with 3000", GROUP_MAX, []),
    ("Which sale was the largest?", "The East sale, 1754.80", ROW_MAX, []),
    ("Which customer ID has the highest total?", "Customer ID 1", ID_SQL, []),
    ("Which customer has the highest total of paid orders?", "Ada with $95.00", ID_SQL, []),
    ("Which folder is the largest?", "Videos, 20 GB", "du -s * | sort -n", []),
    ("How is the weather?", "Sunny", "", []),
    ("Which customer has the highest total of paid orders?", "Cy with 240", NO_PAID, ["never uses: paid"]),
    ("Which customer has the highest total of paid orders?", "Customer ID 3 with 240", NO_PAID, ["needs the name", "never uses: paid"]),
    ("How many paid orders are there?", "3", "select count(*) from orders where status = 'Paid'", []),
])
def test_data_slips(load, request_text, answer, code, words):
    hk = load("tool_execute_before/_30_claude_check.py")
    got = hk.data_slips(request_text, answer, [item("code_exe", "out", code=code)])
    assert len(got) == len(words)
    assert all(w in g for w, g in zip(words, got))


def test_a_data_slip_goes_back_only_once(load, monkeypatch):
    hk = load("tool_execute_before/_30_claude_check.py")

    async def ask(route, payload):
        return {"ok": True, "by": "rosie"}
    monkeypatch.setattr(hk, "ask", ask)
    loop = hk.LocalLoop(agent([item("user", "Which region had the highest revenue?"), item("code_exe", "East 1754.80", code=ROW_MAX)]))
    with pytest.raises(Repairable, match="compared single rows"):
        asyncio.run(loop.execute("response", {"text": "East with 1754.80"}))
    asyncio.run(loop.execute("response", {"text": "East with 1754.80"}))


def test_the_model_sees_the_layout_of_a_data_file_first(load, monkeypatch, tmp_path):
    import sqlite3
    hk = load("message_loop_prompts_after/_80_data_preview.py")
    monkeypatch.setattr(hk, "DATA_FILE", hk.re.compile(hk.DATA_FILE.pattern.replace("host/home", str(tmp_path).strip("/"))))
    db = sqlite3.connect(tmp_path / "shop.db")
    db.executescript("CREATE TABLE customers(id INTEGER, name TEXT, password TEXT); CREATE TABLE orders(customer_id INT, total REAL, status TEXT);"
                     "INSERT INTO customers VALUES(1,'Ada','hunter2');"
                     "INSERT INTO orders VALUES(1,50,'paid'),(1,70,'refunded'),(2,9,'paid');")
    db.close()
    (tmp_path / "s.csv").write_text("region;units\nEast;4\nEast;5\n")
    (tmp_path / "broken.db").write_text("not a database")
    text = hk.preview(f"In {tmp_path}/shop.db, who paid most? Also see {tmp_path}/s.csv, {tmp_path}/broken.db and {tmp_path}/none.csv.")
    assert "table orders: customer_id (number); total (number); status (values: paid, refunded)" in text
    assert "region (values: East); units (number)" in text
    assert "password" in text and "hunter2" not in text
    assert "broken" not in text and "none.csv" not in text
    assert hk.preview("Which file is the largest?") == ""
    a = agent([item("user", f"Open {tmp_path}/shop.db")])
    a.loop_data.extras_temporary = {}
    ext = hk.DataPreview(a)
    asyncio.run(ext.execute(loop_data=a.loop_data))
    assert "table orders" in a.loop_data.extras_temporary[hk.KEY]


def test_a_finished_file_is_not_reported_as_failed(load, monkeypatch, tmp_path):
    hk = load("tool_execute_before/_30_claude_check.py")
    monkeypatch.setattr(hk, "FILE_PATH", hk.re.compile(hk.FILE_PATH.pattern.replace("host/home", str(tmp_path).strip("/"))))
    out = tmp_path / "guide.epub"
    out.write_text("book")
    cut = f"bash>pandoc guide.md -o {str(out)[:-1]}...\n\n(venv) root#"
    calls = []

    async def ask(route, payload):
        calls.append((route, payload))
        return {"ok": False, "writing": True, "problems": ["typo in the file name"], "text": "The conversion failed."}
    monkeypatch.setattr(hk, "ask", ask)
    loop = hk.LocalLoop(agent([item("user", f"Convert guide.md to {out}"), item("code_exe", cut, code=f"pandoc guide.md -o {out}")]))
    with pytest.raises(Repairable, match="NOT done yet"):
        asyncio.run(loop.execute("response", {"text": f"The book is at {out}."}))
    assert [r for r, _ in calls] == ["/check"]
    seen = calls[0][1]["evidence"]
    assert f"{str(out)[:-1]}..." not in seen and f"$ pandoc guide.md -o {out}" in seen
    assert f"{out} exists, 4 bytes" in seen
    assert "does not exist" in hk.file_facts(f"see {tmp_path}/none.csv")


def write_box(path, x, y, z, ascii_file=False):
    import struct
    c = [(i * x, j * y, k * z) for i in (0, 1) for j in (0, 1) for k in (0, 1)]
    quads = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    tri = [t for a, b, d, e in quads for t in ((a, b, d), (a, d, e))]
    if ascii_file:
        path.write_text("solid x\n" + "".join("facet\n" + "".join("vertex {} {} {}\n".format(*c[n]) for n in t) + "endfacet\n" for t in tri))
    else:
        path.write_bytes(b"\0" * 80 + struct.pack("<I", len(tri)) + b"".join(struct.pack("<12fH", 0, 0, 0, *c[a], *c[b], *c[d], 0) for a, b, d in tri))


@pytest.mark.parametrize("ascii_file", [False, True])
def test_a_saved_part_is_measured_and_compared(load, monkeypatch, tmp_path, ascii_file):
    pc, hk = load("tool_execute_after/_30_part_check.py"), load("tool_execute_before/_30_claude_check.py")
    monkeypatch.setattr(pc, "MESH", pc.re.compile(pc.MESH.pattern.replace("host/home", str(tmp_path).strip("/"))))
    part = tmp_path / "b.stl"
    write_box(part, 40, 20, 10, ascii_file)
    a = agent([], {"code": f"export_stl(p, '{part}')"})
    r = types.SimpleNamespace(message="Out: 7717.3")
    asyncio.run(pc.PartCheck(a).execute(response=r, tool_name="code_execution_tool"))
    assert "volume 8000.0 mm3, size 40.0 x 20.0 x 10.0 mm" in r.message
    facts = a.loop_data.params_persistent[hk.PARTS]
    assert "measures 8000.0 mm3" in hk.part_slips("The volume is 7,717.26 mm3.", facts)[0]
    assert hk.part_slips("The volume is 8,000 mm3.", facts) == [] and hk.part_slips("The volume is 8.0 cm3.", facts) == []
    assert hk.part_slips("I saved it.", facts) == [] and hk.part_slips("The volume is 5.", None) == []


def test_a_wrong_shape_call_gets_the_right_way(load):
    pc = load("tool_execute_after/_30_part_check.py")
    r = types.SimpleNamespace(message="TypeError: Cylinder.__init__() got an unexpected keyword argument 'center'")
    asyncio.run(pc.PartCheck(agent([], {"code": "x"})).execute(response=r, tool_name="code_execution_tool"))
    assert "Pos(x, y, z) * shape" in r.message


def test_a_turn_without_any_tool_is_shown_the_tool_call(load):
    hk = load("tool_execute_before/_30_claude_check.py")
    talk = [item("user", "x"), item("agent", "y"), item("warning", "Not done yet")]
    said = hk.no_tool_note(talk, "/host/home/p/block.step")
    assert '"tool_name": "code_execution_tool"' in said and "build123d" in said and "must be a tool call" in said
    assert "build123d" not in hk.no_tool_note(talk, "/host/home/p/a.csv")
    assert hk.no_tool_note([*talk, item("code_exe", "ok", code="ls")], "/host/home/p/block.step") == ""


def test_a_made_up_file_is_sent_back_with_the_tool_call(load):
    hk = load("tool_execute_before/_30_claude_check.py")
    a = agent([item("user", "Design a block and save it as block.step in /host/home/no-such-dir")])
    with pytest.raises(Exception, match="must be a tool call"):
        asyncio.run(hk.LocalLoop(a).execute(tool_name="response", tool_args={"text": "Files saved: /host/home/no-such-dir/block.step"}))


def test_a_total_without_a_formula_goes_back(load, monkeypatch, tmp_path):
    import zipfile
    hk, f = load("tool_execute_before/_30_claude_check.py"), tmp_path / "b.xlsx"
    monkeypatch.setattr(hk, "FILE_PATH", hk.re.compile(rf"({tmp_path}/\S+\.xlsx)"))
    for cell, slips in (("<c><v>1780</v></c>", 1), ("<c><f>SUM(B2:B4)</f></c>", 0)):
        with zipfile.ZipFile(f, "w") as z:
            z.writestr("xl/worksheets/sheet1.xml", f"<sheetData>{cell}</sheetData>")
        assert len(hk.formula_slips(f"Make {f} with a total that uses a formula", "done")) == slips
    f.write_text("not a zip")
    assert hk.formula_slips(f"Make {f} with a formula", "done") == [] and hk.formula_slips(f"Make {f}", "done") == []


def test_a_log_shows_its_rare_problem_lines(load, monkeypatch, tmp_path):
    pv, f = load("message_loop_prompts_after/_80_data_preview.py"), tmp_path / "s.log"
    f.write_text("\n".join([f"INFO job {n} finished" for n in range(500)] + ["ERROR worker-3 disk full token=abc123", "INFO job 9 finished"] + [f"WARN slow {n}" for n in range(20)]))
    said = pv._log(str(f))
    assert said.index("line 501: ERROR worker-3 disk full token=[hidden]") < said.index("WARN slow 0 (and 19 like it)") and "522 lines, 21 with" in said
    f.write_text("INFO a\nINFO b")
    assert "none with words" in pv._log(str(f))
    assert pv.LOG_FILE.findall("wrong in /host/home/x/service.log. Which") == ["/host/home/x/service.log"] and pv.logs_note("no file") == ""


def test_a_wrong_part_goes_back_twice_then_is_shown_as_wrong(load):
    hk = load("tool_execute_before/_30_claude_check.py")
    a = agent([item("user", "make a block"), item("code_exe", "ok", code="x")])
    a.loop_data.params_persistent[hk.PARTS] = {"/p/b.stl": (7964.7, (40.0, 20.0, 10.0))}
    hook, args = hk.LocalLoop(a), {"text": "Done. The volume is 7717.26 mm3."}
    with pytest.raises(Repairable, match="measures 7964.7 mm3"):
        asyncio.run(hook.execute("response", args))
    with pytest.raises(Repairable, match="must be a code_execution_tool call"):
        asyncio.run(hook.execute("response", args))
    asyncio.run(hook.execute("response", args))
    assert "Not right yet: The volume in your answer is not the volume of the part you saved: /p/b.stl measures 7964.7 mm3" in args["text"]


@pytest.mark.parametrize("text, tool", [
    ("How many photos are in my photo library?", "immich_stats"),
    ("What is the address of my photo server?", "my_servers"),
    ("Which reminders do I have set right now?", "list_reminders"),
    ("What do you remember about my Meshtastic handheld project?", "memory_search"),
    ("[trial-0123456789] What is on my calendar tomorrow?", "get_schedule"),
    ("Find me a free two-hour slot on my calendar in the next three days. Do not book it.", "find_free_time"),
    ("What tasks do I have today?", "list_tasks"),
    ("Show me photos of my dog", "immich_search"),
    ("Add this to my to-do list for tomorrow: which filter", None),
    ("Remind me to list my reminders", None),
    ("Give me a list of tasks for cleaning a house", None),
    ("What port does a web server use?", None),
    ("How many photos are in /host/home/Pictures of my trip?", None),
    ("Write a letter about what my schedule looks like", None),
    ("How is the weather?", None),
    ("Are my photo server and my Proxmox server answering right now? Only check, do not change anything.", "my_servers"),
    ("Is my Pi-hole up?", "my_servers"),
    ("How much memory does my PC have, and how much is available right now?", "code_execution"),
    ("How much free space is left on my PC's main disk?", "code_execution"),
    ("How much memory does a PC need for games?", None),
    ("How many windows are open on my PC desktop right now?", "open_windows"),
    ("Which programs do I have open on my computer?", "open_windows"),
    ("How do I clean my car windows?", None),
    ("Is my office open on Monday?", None),
])
def test_questions_about_the_owners_data_name_the_right_tool(load, text, tool):
    found = load("message_loop_prompts_after/_80_data_preview.py").lookup(text)
    assert (found.get("tools") or [None])[0] == tool


def test_a_project_note_can_name_the_command_that_answers(load, monkeypatch, tmp_path):
    pv, f = load("message_loop_prompts_after/_80_data_preview.py"), tmp_path / "p.md"
    f.write_text("- Badge app: `/x`\n- Questions about the date night: run `ls /plans`\n")
    monkeypatch.setattr(pv, "PROJECTS", str(f))
    found = pv.lookup("What are the ideas for our next date night? Only tell me.")
    assert "ls /plans" in found["call"] and found["tools"] == ["code_execution"]
    assert pv.lookup("Plan a date night for us") == {} and pv.lookup("What is our badge app?") == {}
    monkeypatch.setattr(pv, "PROJECTS", str(tmp_path / "none"))
    assert pv.lookup("What are the ideas for our next date night?") == {}


def test_a_guess_about_the_owners_data_goes_back_once(load, monkeypatch):
    hk, pv = load("tool_execute_before/_30_claude_check.py"), load("message_loop_prompts_after/_80_data_preview.py")

    async def ask(route, payload):
        return {"ok": True, "by": "rosie"}
    monkeypatch.setattr(hk, "ask", ask)
    items = [item("user", "Which reminders do I have set right now?")]
    a = agent(items)
    a.loop_data.extras_temporary = {}
    asyncio.run(pv.DataPreview(a).execute(loop_data=a.loop_data))
    assert "list_reminders" in a.loop_data.extras_temporary[pv.KEY]
    with pytest.raises(Repairable, match="(?s)Which reminders do I have.*list_reminders"):
        asyncio.run(hk.LocalLoop(a).execute("response", {"text": "I have no reminder data."}))
    asyncio.run(hk.LocalLoop(a).execute("response", {"text": "None."}))
    b = agent(items + [item("mcp", "[]", tool_name="rosie.call", args={"tool": "list_reminders", "args": {}})])
    b.loop_data.extras_temporary = {}
    asyncio.run(pv.DataPreview(b).execute(loop_data=b.loop_data))
    asyncio.run(hk.LocalLoop(b).execute("response", {"text": "None are set."}))


def test_telling_the_owner_to_run_it_is_sent_back_when_nothing_was_tried(load):
    hk, ask = load("tool_execute_before/_30_claude_check.py"), item("user", "How warm is the processor?")
    no = "I don't have access to your PC's metrics. To check this, you can run `sensors` in the terminal."
    assert any("did not try" in f for f in hk.facts(no, [ask]))
    assert not any("did not try" in f for f in hk.facts(no, [ask, item("code_exe", "command not found", code="sensors")]))
    assert not any("did not try" in f for f in hk.facts("You can run it with python app.py.", [ask]))
