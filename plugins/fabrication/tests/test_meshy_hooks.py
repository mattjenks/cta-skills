import importlib.util
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import fab_db
import fab_meshy

PLUGIN = Path(__file__).resolve().parent.parent
HOOKS = PLUGIN / "hooks"
D = "2026-01-01-demo"
MESH = {"image_url": "https://example.com/a.png", "ai_model": "latest"}
IMG = {"ai_model": "nano-banana-2", "prompt": "a small teapot"}
SESSION = "sess-1"
PREFIXES = ("mcp__plugin_fabrication_meshy__", "mcp__meshy__")


def run_hook(name, payload, *, raw=None, env=None):
    data = raw if raw is not None else json.dumps(payload)
    return subprocess.run([sys.executable, str(HOOKS / name)], input=data, capture_output=True, text=True,
                          env=env if env is not None else os.environ.copy(), timeout=60)


def gate(tool, params, *, session=SESSION, transcript=None, prefix=PREFIXES[0], tool_use_id=None):
    payload = {"session_id": session, "tool_name": prefix + tool, "tool_input": params}
    if tool_use_id is not None:
        payload["tool_use_id"] = tool_use_id
    if transcript is not None:
        payload["transcript_path"] = str(transcript)
    return run_hook("meshy_gate.py", payload)


def stamp(offset_seconds=5.0):
    dt = datetime.now(timezone.utc) + timedelta(seconds=offset_seconds)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def entry(text="approve q1", *, session=SESSION, ts=None, sidechain=False, meta=False, content=None, kind="user"):
    return {"type": kind, "sessionId": session, "isSidechain": sidechain, "isMeta": meta,
            "timestamp": ts or stamp(), "message": {"role": "user", "content": text if content is None else content}}


def use_entry(tool, params, *, tool_use_id="toolu_prev", ts=None, prefix=PREFIXES[0], session=SESSION):
    block = {"type": "tool_use", "id": tool_use_id, "name": prefix + tool, "input": params}
    return {"type": "assistant", "sessionId": session, "isSidechain": False, "timestamp": ts or stamp(6),
            "message": {"role": "assistant", "content": [block]}}


def write_transcript(tmp_path, entries):
    path = tmp_path / "transcript.jsonl"
    path.write_text("\n".join(json.dumps(e) for e in entries) + "\n")
    return path


@pytest.fixture
def conn():
    c = fab_db.connect()
    fab_db.write(c, "design", "insert", {"design_id": D, "title": "Demo", "kind": "toy"})
    c.commit()
    return c


def approved(conn, tool="meshy_image_to_3d", params=None, session=SESSION):
    q = fab_meshy.quote(conn, D, tool, MESH if params is None else params)
    fab_meshy.approve(conn, q["quote"], session)
    return int(q["quote"][1:])


def status(conn, qid):
    return conn.execute("SELECT status FROM generation WHERE id=?", (qid,)).fetchone()[0]


def db_file():
    return fab_db.db_path()


# ---------------------------------------------------------------- hooks.json

def test_hooks_json_shape():
    hooks = json.loads((HOOKS / "hooks.json").read_text())["hooks"]
    ups = hooks["UserPromptSubmit"][0]
    assert "matcher" not in ups
    assert "meshy_approve.py" in ups["hooks"][0]["command"]
    for event, script in (("PreToolUse", "meshy_gate.py"), ("PostToolUse", "meshy_record.py")):
        block = hooks[event][0]
        assert block["matcher"] == "mcp__.*meshy.*"
        cmd = block["hooks"][0]
        assert cmd["timeout"] == 15
        assert cmd["command"].startswith(
            f'uv tool run --isolated --python ">=3.12" python "${{CLAUDE_PLUGIN_ROOT}}/hooks/{script}"')
    assert hooks["PreToolUse"][0]["hooks"][0]["command"].endswith("|| exit 2")


# ---------------------------------------------------------------- approve hook

def test_approve_single_quote(conn):
    qid = approved_free = fab_meshy.quote(conn, D, "meshy_image_to_3d", MESH)["quote"]
    r = run_hook("meshy_approve.py", {"session_id": SESSION, "prompt": "approve " + qid})
    assert r.returncode == 0
    ctx = json.loads(r.stdout)["hookSpecificOutput"]
    assert ctx["hookEventName"] == "UserPromptSubmit"
    assert f"{approved_free} approved" in ctx["additionalContext"]
    row = conn.execute("SELECT status, session_id FROM generation WHERE id=1").fetchone()
    assert (row[0], row[1]) == ("approved", SESSION)


def test_approve_quote_and_budget_with_whitespace_and_case(conn):
    fab_meshy.quote(conn, D, "meshy_image_to_3d", MESH)
    fab_meshy.request_budget(conn, D, 10)
    fab_meshy.request_budget(conn, D, 12)
    r = run_hook("meshy_approve.py", {"session_id": SESSION, "prompt": "  APPROVE q1 b2 \n"})
    assert r.returncode == 0
    text = json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"]
    assert "q1 approved" in text and "b2 approved" in text
    assert status(conn, 1) == "approved"
    assert conn.execute("SELECT status FROM generation_budget ORDER BY id").fetchall()[1][0] == "approved"
    assert conn.execute("SELECT status FROM generation_budget ORDER BY id").fetchall()[0][0] == "requested"


@pytest.mark.parametrize("prompt", [
    "please approve q1",
    "\n".join(["line %d" % i for i in range(20)] + ["approve q1"] + ["more %d" % i for i in range(19)]),
    "approve q1 thanks",
    "approve",
])
def test_approve_needs_whole_prompt(conn, prompt):
    fab_meshy.quote(conn, D, "meshy_image_to_3d", MESH)
    r = run_hook("meshy_approve.py", {"session_id": SESSION, "prompt": prompt})
    assert r.returncode == 0 and r.stdout == ""
    assert status(conn, 1) == "quoted"


def test_approve_hello_never_opens_database():
    r = run_hook("meshy_approve.py", {"session_id": SESSION, "prompt": "hello"})
    assert r.returncode == 0 and r.stdout == ""
    assert not db_file().exists()


def test_approve_never_blocks_on_garbage():
    assert run_hook("meshy_approve.py", None, raw="not json").returncode == 0
    r = run_hook("meshy_approve.py", {"session_id": SESSION, "prompt": "approve q99"})
    assert r.returncode == 0  # database created lazily, quote not found


# ---------------------------------------------------------------- gate: approval proof

def test_gate_db_approved_without_transcript_line_blocks(conn, tmp_path):
    qid = approved(conn)
    r = gate("meshy_image_to_3d", MESH, transcript=write_transcript(tmp_path, []))
    assert r.returncode == 2 and "not approved in this session" in r.stderr
    assert status(conn, qid) == "approved"


def test_gate_missing_transcript_path_blocks(conn):
    approved(conn)
    r = gate("meshy_image_to_3d", MESH)
    assert r.returncode == 2 and "not approved in this session" in r.stderr


@pytest.mark.parametrize("bad", [
    lambda: entry(content=[{"type": "tool_result", "tool_use_id": "t1", "content": "approve q1"}]),
    lambda: entry(content=[{"type": "text", "text": "approve q1"}, {"type": "tool_result", "content": "x"}]),
    lambda: entry(session="other-session"),
    lambda: entry(sidechain=True),
    lambda: entry(meta=True),
    lambda: entry(ts=stamp(-3600)),
    lambda: entry(kind="assistant"),
    lambda: entry("please approve q1"),
    lambda: entry("approve q2"),
    lambda: entry("approve b1"),
], ids=["tool_result", "mixed_blocks", "other_session", "sidechain", "meta", "before_quote", "assistant",
        "not_whole", "wrong_ref", "budget_ref_for_plain_quote"])
def test_gate_rejects_non_genuine_lines(conn, tmp_path, bad):
    qid = approved(conn)
    r = gate("meshy_image_to_3d", MESH, transcript=write_transcript(tmp_path, [bad()]))
    assert r.returncode == 2 and "not approved in this session" in r.stderr
    assert status(conn, qid) == "approved"


@pytest.mark.parametrize("good", [
    lambda: entry("approve q1"),
    lambda: entry("  APPROVE q1  "),
    lambda: entry(content=[{"type": "text", "text": "approve q1"}]),
    lambda: entry("approve q1 b3"),
], ids=["plain", "case", "text_blocks", "two_refs"])
def test_gate_allows_genuine_line(conn, tmp_path, good):
    qid = approved(conn)
    r = gate("meshy_image_to_3d", MESH, transcript=write_transcript(tmp_path, [good()]))
    assert r.returncode == 0, r.stderr
    assert status(conn, qid) == "spent"


def test_gate_row_session_must_match(conn, tmp_path):
    qid = approved(conn, session="someone-else")
    r = gate("meshy_image_to_3d", MESH, transcript=write_transcript(tmp_path, [entry()]))
    assert r.returncode == 2
    assert status(conn, qid) == "approved"


def test_gate_null_row_session_never_matches(conn, tmp_path):
    qid = approved(conn)
    conn.execute("UPDATE generation SET session_id=NULL WHERE id=?", (qid,))
    conn.commit()
    r = gate("meshy_image_to_3d", MESH, transcript=write_transcript(tmp_path, [entry()]))
    assert r.returncode == 2 and status(conn, qid) == "approved"


def test_gate_finds_line_among_many_later_entries(conn, tmp_path):
    approved(conn)
    filler = [entry(content=[{"type": "tool_result", "content": "x" * 200}], ts=stamp(6 + i)) for i in range(300)]
    path = write_transcript(tmp_path, [entry()] + filler)
    assert gate("meshy_image_to_3d", MESH, transcript=path).returncode == 0


# ---------------------------------------------------------------- gate: budget rounds

def budget_round(conn):
    fab_meshy.request_budget(conn, D, 10)
    fab_meshy.approve(conn, "b1", SESSION)
    q = fab_meshy.quote(conn, D, "meshy_text_to_image", IMG, budget_id=1)
    assert q["status"] == "approved"
    return int(q["quote"][1:])


def test_gate_budget_round_uses_budget_line(conn, tmp_path):
    qid = budget_round(conn)
    r = gate("meshy_text_to_image", IMG, transcript=write_transcript(tmp_path, [entry("approve b1")]))
    assert r.returncode == 0, r.stderr
    assert status(conn, qid) == "spent"


def test_gate_budget_round_ignores_quote_ref(conn, tmp_path):
    qid = budget_round(conn)
    r = gate("meshy_text_to_image", IMG, transcript=write_transcript(tmp_path, [entry(f"approve q{qid}")]))
    assert r.returncode == 2 and "not approved in this session" in r.stderr


def test_gate_budget_null_session_blocks(conn, tmp_path):
    qid = budget_round(conn)
    conn.execute("UPDATE generation_budget SET session_id=NULL WHERE id=1")
    conn.commit()
    r = gate("meshy_text_to_image", IMG, transcript=write_transcript(tmp_path, [entry("approve b1")]))
    assert r.returncode == 2 and status(conn, qid) == "approved"


def test_gate_budget_line_before_request_blocks(conn, tmp_path):
    budget_round(conn)
    r = gate("meshy_text_to_image", IMG, transcript=write_transcript(tmp_path, [entry("approve b1", ts=stamp(-3600))]))
    assert r.returncode == 2


INS_ROW = ("INSERT INTO generation (design_id, tool, params_json, params_hash, credits, status, quoted_at, "
           "approved_at, budget_id, session_id) VALUES (?,?,?,?,0,'approved',?,?,1,?)")


def insert_budget_row(conn, tool, params):
    now = stamp(0)
    conn.execute(INS_ROW, (D, tool, "{}", fab_meshy.params_hash(params), now, now, SESSION))
    conn.commit()


def test_gate_budget_never_covers_a_mesh_tool(conn, tmp_path):
    fab_meshy.request_budget(conn, D, 10)
    fab_meshy.approve(conn, "b1", SESSION)
    insert_budget_row(conn, "meshy_image_to_3d", MESH)
    r = gate("meshy_image_to_3d", MESH, transcript=write_transcript(tmp_path, [entry("approve b1")]))
    assert r.returncode == 2 and "own approval" in r.stderr


def test_gate_budget_closed_blocks_image_row(conn, tmp_path):
    budget_round(conn)
    fab_meshy.close_budget(conn, 1)
    insert_budget_row(conn, "meshy_text_to_image", IMG)
    r = gate("meshy_text_to_image", IMG, transcript=write_transcript(tmp_path, [entry("approve b1")]))
    assert r.returncode == 2 and "not approved" in r.stderr


def test_gate_approve_older_than_60_minutes_blocks(conn, tmp_path):
    qid = approved(conn)
    old = stamp(-3700)
    conn.execute("UPDATE generation SET quoted_at=?, approved_at=? WHERE id=?",
                 ("2026-01-01T00:00:00Z", stamp(0), qid))
    conn.commit()
    r = gate("meshy_image_to_3d", MESH, transcript=write_transcript(tmp_path, [entry(ts=old)]))
    assert r.returncode == 2 and "expired" in r.stderr
    assert status(conn, qid) == "approved"


def test_gate_budget_approve_older_than_60_minutes_blocks(conn, tmp_path):
    qid = budget_round(conn)
    conn.execute("UPDATE generation_budget SET requested_at='2026-01-01T00:00:00Z' WHERE id=1")
    conn.commit()
    r = gate("meshy_text_to_image", IMG, transcript=write_transcript(tmp_path, [entry("approve b1", ts=stamp(-3700))]))
    assert r.returncode == 2 and "expired" in r.stderr
    assert status(conn, qid) == "approved"


def test_gate_replay_after_status_reset_blocks(conn, tmp_path):
    qid = approved(conn)
    path = write_transcript(tmp_path, [entry(f"approve q{qid}")])
    assert gate("meshy_image_to_3d", MESH, transcript=path, tool_use_id="toolu_first").returncode == 0
    path = write_transcript(tmp_path, [entry(f"approve q{qid}"), use_entry("meshy_image_to_3d", MESH,
                                                                            tool_use_id="toolu_first")])
    conn.execute("UPDATE generation SET status='approved' WHERE id=?", (qid,))
    conn.commit()
    r = gate("meshy_image_to_3d", MESH, transcript=path, tool_use_id="toolu_second")
    assert r.returncode == 2 and "already made" in r.stderr
    assert status(conn, qid) == "approved"


@pytest.mark.parametrize("prefix", PREFIXES)
def test_gate_replay_seen_under_either_prefix(conn, tmp_path, prefix):
    qid = approved(conn)
    path = write_transcript(tmp_path, [entry(), use_entry("meshy_image_to_3d", {"ai_model": "latest",
                                       "image_url": "https://example.com/a.png"}, prefix=prefix)])
    r = gate("meshy_image_to_3d", MESH, transcript=path, tool_use_id="toolu_now")
    assert r.returncode == 2 and status(conn, qid) == "approved"


def test_gate_own_tool_use_id_is_not_a_replay(conn, tmp_path):
    qid = approved(conn)
    path = write_transcript(tmp_path, [entry(), use_entry("meshy_image_to_3d", MESH, tool_use_id="toolu_now")])
    r = gate("meshy_image_to_3d", MESH, transcript=path, tool_use_id="toolu_now")
    assert r.returncode == 0, r.stderr
    assert status(conn, qid) == "spent"


def test_gate_other_params_or_older_use_is_not_a_replay(conn, tmp_path):
    qid = approved(conn)
    path = write_transcript(tmp_path, [
        use_entry("meshy_image_to_3d", MESH, ts=stamp(-30), tool_use_id="toolu_old"),  # before the approval
        entry(),
        use_entry("meshy_image_to_3d", {**MESH, "enable_pbr": True}, tool_use_id="toolu_other")])
    r = gate("meshy_image_to_3d", MESH, transcript=path, tool_use_id="toolu_now")
    assert r.returncode == 0, r.stderr
    assert status(conn, qid) == "spent"


def test_gate_budget_identical_round_twice_blocks_new_prompt_allowed(conn, tmp_path):
    budget_round(conn)
    mug = {"ai_model": "nano-banana", "prompt": "a mug"}
    fab_meshy.quote(conn, D, "meshy_text_to_image", mug, budget_id=1)
    base = [entry("approve b1")]
    path = write_transcript(tmp_path, base + [use_entry("meshy_text_to_image", IMG, tool_use_id="toolu_a")])
    assert gate("meshy_text_to_image", IMG, transcript=path, tool_use_id="toolu_b").returncode == 2
    assert gate("meshy_text_to_image", mug, transcript=path, tool_use_id="toolu_b").returncode == 0


# ---------------------------------------------------------------- gate: spend tools

@pytest.mark.parametrize("prefix", PREFIXES)
def test_gate_both_tool_name_forms(conn, tmp_path, prefix):
    qid = approved(conn)
    r = gate("meshy_image_to_3d", MESH, transcript=write_transcript(tmp_path, [entry()]), prefix=prefix)
    assert r.returncode == 0, r.stderr
    assert status(conn, qid) == "spent"


def test_gate_without_quote_names_the_steps(conn, tmp_path):
    r = gate("meshy_image_to_3d", MESH, transcript=write_transcript(tmp_path, [entry()]))
    assert r.returncode == 2
    assert "generate quote" in r.stderr and "approve q" in r.stderr


def test_gate_parameters_differ(conn, tmp_path):
    approved(conn)
    r = gate("meshy_image_to_3d", {**MESH, "enable_pbr": True}, transcript=write_transcript(tmp_path, [entry()]))
    assert r.returncode == 2 and "parameters differ" in r.stderr


def test_gate_one_call_per_quote(conn, tmp_path):
    approved(conn)
    path = write_transcript(tmp_path, [entry()])
    assert gate("meshy_image_to_3d", MESH, transcript=path).returncode == 0
    assert gate("meshy_image_to_3d", MESH, transcript=path).returncode == 2


@pytest.mark.parametrize("tool", ["meshy_rig", "meshy_new_thing", "meshy_retexture", "meshy_refine"])
def test_gate_unquotable_tools_blocked(tool):
    r = gate(tool, {"x": 1})
    assert r.returncode == 2 and tool in r.stderr


@pytest.mark.parametrize("name", ["mcp__weird_meshy__meshy_Image_To_3D", "mcp__x__meshy_image_to_3d",
                                  "mcp__plugin_fabrication_meshy__meshy_image-to-3d"])
def test_gate_unparsed_meshy_name_blocked(name):
    r = run_hook("meshy_gate.py", {"session_id": SESSION, "tool_name": name, "tool_input": {}})
    assert r.returncode == 2


def test_gate_symlink_swapped_reference_blocks(conn, tmp_path):
    ws = fab_db.workspace().resolve()
    ref = ws / "references" / "a.png"
    ref.parent.mkdir(parents=True)
    ref.write_bytes(b"x")
    fab_db.write(conn, "asset", "insert", {"design_id": D, "kind": "reference", "path": "references/a.png"})
    conn.commit()
    params = {"file_path": str(ref), "ai_model": "latest"}
    qid = approved(conn, params=params)
    path = write_transcript(tmp_path, [entry()])
    other = tmp_path / "other.png"
    other.write_bytes(b"y")
    ref.unlink()
    ref.symlink_to(other)
    r = gate("meshy_image_to_3d", params, transcript=path)
    assert r.returncode == 2
    assert status(conn, qid) == "approved"


# ---------------------------------------------------------------- gate: free tools

def test_gate_balance_is_free_and_touches_no_db():
    r = gate("meshy_check_balance", {})
    assert r.returncode == 0
    assert not db_file().exists()


@pytest.mark.parametrize("tool", ["meshy_get_task_status", "meshy_list_tasks", "meshy_list_usage"])
def test_gate_free_tools_allowed(tool):
    assert gate(tool, {"task_id": "abc"}).returncode == 0


def test_gate_cancel_blocks_confirm_delete():
    assert gate("meshy_cancel_task", {"task_id": "abc"}).returncode == 0
    assert gate("meshy_cancel_task", {"task_id": "abc", "confirm_delete": False}).returncode == 0
    r = gate("meshy_cancel_task", {"task_id": "abc", "confirm_delete": True})
    assert r.returncode == 2 and "confirm_delete" in r.stderr


def ws_dir(*parts):
    return fab_db.workspace().resolve().joinpath(*parts)


def test_gate_download_good_paths_allowed():
    for kind in ("generated-meshes", "concepts"):
        target = ws_dir(kind, D, "teapot.glb")
        assert gate("meshy_download_model", {"task_id": "abc", "save_to": str(target)}).returncode == 0, kind
    assert gate("meshy_download_model", {"task_id": "abc", "save_to": str(ws_dir("concepts", D, "a.PNG"))}
                ).returncode == 0
    assert not db_file().exists()


def test_gate_download_existing_dir_symlinked_parent_blocks(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (ws_dir("concepts")).mkdir(parents=True)
    ws_dir("concepts", D).symlink_to(outside)
    r = gate("meshy_download_model", {"task_id": "abc", "save_to": str(ws_dir("concepts", D, "a.glb"))})
    assert r.returncode == 2


@pytest.mark.parametrize("make", [
    lambda tmp: None,                                                  # no save_to
    lambda tmp: "",                                                    # empty
    lambda tmp: 5,                                                     # not a string
    lambda tmp: "concepts/" + D + "/a.glb",                            # relative
    lambda tmp: str(ws_dir("concepts", D, "..", "..", "x", "a.glb")),  # dot-dot
    lambda tmp: str(tmp / "elsewhere" / "a.glb"),                      # outside workspace
    lambda tmp: str(ws_dir("a.glb")),                                  # workspace root, wrong folder
    lambda tmp: str(ws_dir("references", D, "a.glb")),                 # wrong kind folder
    lambda tmp: str(ws_dir("concepts", D, "deep", "a.glb")),           # too deep
    lambda tmp: str(ws_dir("concepts", D, "a.exe")),                   # bad extension
    lambda tmp: str(ws_dir("concepts", D, "noext")),                   # no extension
    lambda tmp: str(ws_dir("concepts", "not a design", "a.glb")),      # bad design folder
], ids=["missing", "empty", "nonstring", "relative", "dotdot", "outside", "root", "wrong_folder", "deep",
        "bad_ext", "no_ext", "bad_design"])
def test_gate_download_bad_save_to_blocked(tmp_path, make):
    params = {"task_id": "abc"}
    value = make(tmp_path)
    if value is not None:
        params["save_to"] = value
    r = gate("meshy_download_model", params)
    assert r.returncode == 2 and "save_to" in r.stderr


def test_gate_download_onto_existing_file_or_symlink_blocked(tmp_path):
    folder = ws_dir("concepts", D)
    folder.mkdir(parents=True)
    (folder / "taken.png").write_bytes(b"x")
    assert gate("meshy_download_model", {"task_id": "abc", "save_to": str(folder / "taken.png")}).returncode == 2
    (folder / "link.png").symlink_to(tmp_path / "nowhere.png")  # dangling
    assert gate("meshy_download_model", {"task_id": "abc", "save_to": str(folder / "link.png")}).returncode == 2


# ---------------------------------------------------------------- gate: failing closed

def test_gate_unwritable_database_blocks_spend(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    env = {**os.environ, "CTA_FABRICATION_DIR": str(blocker / "sub")}
    payload = {"session_id": SESSION, "tool_name": PREFIXES[0] + "meshy_image_to_3d", "tool_input": MESH}
    r = run_hook("meshy_gate.py", payload, env=env)
    assert r.returncode == 2 and r.stderr.strip()
    free = {"session_id": SESSION, "tool_name": PREFIXES[0] + "meshy_get_task_status", "tool_input": {}}
    assert run_hook("meshy_gate.py", free, env=env).returncode == 0


def test_gate_malformed_stdin():
    assert run_hook("meshy_gate.py", None, raw="{ nope").returncode == 0
    assert run_hook("meshy_gate.py", None, raw="").returncode == 0
    bad = '{"tool_name": "mcp__meshy__meshy_image_to_3d", "tool_input": '  # truncated
    r = run_hook("meshy_gate.py", None, raw=bad)
    assert r.returncode == 2
    assert run_hook("meshy_gate.py", None, raw="[1, 2]").returncode == 0
    assert run_hook("meshy_gate.py", None, raw='{"tool_name": "mcp__meshy__meshy_image_to_3d"}').returncode == 2
    assert run_hook("meshy_gate.py", {"tool_name": "Bash", "tool_input": {"command": "ls"}}).returncode == 0


def test_gate_non_meshy_tool_allowed():
    assert run_hook("meshy_gate.py", {"tool_name": "mcp__other__search", "tool_input": {}}).returncode == 0


def test_gate_command_blocks_when_import_fails(tmp_path):
    root = tmp_path / "plugin"
    shutil.copytree(HOOKS, root / "hooks")
    shutil.copytree(PLUGIN / "scripts", root / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
    (root / "scripts" / "fab_meshy.py").write_text("raise ImportError('broken for test')\n")
    command = json.loads((HOOKS / "hooks.json").read_text())["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
    payload = {"session_id": SESSION, "tool_name": PREFIXES[0] + "meshy_image_to_3d", "tool_input": MESH}
    r = subprocess.run(["sh", "-c", command], input=json.dumps(payload), capture_output=True, text=True,
                       env={**os.environ, "CLAUDE_PLUGIN_ROOT": str(root)}, timeout=120)
    assert r.returncode == 2


def test_gate_command_blocks_when_script_is_missing(tmp_path):
    command = json.loads((HOOKS / "hooks.json").read_text())["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
    r = subprocess.run(["sh", "-c", command], input="{}", capture_output=True, text=True,
                       env={**os.environ, "CLAUDE_PLUGIN_ROOT": str(tmp_path / "nothing")}, timeout=120)
    assert r.returncode == 2


# ---------------------------------------------------------------- transcript_approves directly

def load_gate():
    spec = importlib.util.spec_from_file_location("meshy_gate_under_test", HOOKS / "meshy_gate.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_transcript_approves_compares_utc_datetimes(tmp_path):
    mod = load_gate()
    path = write_transcript(tmp_path, [entry("approve q4", ts="2026-12-09T12:00:00.500Z")])
    assert mod.transcript_approves(str(path), SESSION, "q4", "2026-12-09T12:00:00Z") is True
    assert mod.transcript_approves(str(path), SESSION, "q4", "2026-12-09T12:00:01Z") is False
    assert mod.transcript_approves(str(path), "nope", "q4", "2026-12-09T12:00:00Z") is False
    assert mod.transcript_approves(str(tmp_path / "missing.jsonl"), SESSION, "q4", "2026-12-09T12:00:00Z") is False


def test_transcript_ignores_garbage_lines(tmp_path):
    mod = load_gate()
    path = tmp_path / "t.jsonl"
    path.write_text("not json\n" + json.dumps(entry("approve q4", ts="2026-12-09T12:00:05.000Z")) + "\n[1]\n\n")
    assert mod.transcript_approves(str(path), SESSION, "q4", "2026-12-09T12:00:00Z") is True


def test_already_called_unreadable_transcript_refuses(tmp_path):
    mod = load_gate()
    since = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)
    assert mod.already_called(str(tmp_path / "missing.jsonl"), "meshy_image_to_3d", MESH, since, "own") is True


# ---------------------------------------------------------------- record hook

def spent(conn, tool="meshy_image_to_3d", params=None):
    qid = approved(conn, tool, params)
    fab_meshy.consume(conn, tool, MESH if params is None else params, SESSION, lambda row: None)
    return qid


def record(tool, params, response, prefix=PREFIXES[0]):
    return run_hook("meshy_record.py", {"session_id": SESSION, "tool_name": prefix + tool, "tool_input": params,
                                        "tool_response": response})


def task_of(conn, qid):
    return conn.execute("SELECT task_id FROM generation WHERE id=?", (qid,)).fetchone()[0]


def test_record_structured_content_first(conn):
    qid = spent(conn)
    response = {"content": [{"type": "text", "text": "Prompt echo. Task ID: otherthing1234\n"}],
                "structuredContent": {"task_id": "0190abcd-1234-real"}}
    assert record("meshy_image_to_3d", MESH, response).returncode == 0
    assert task_of(conn, qid) == "0190abcd-1234-real"


def test_record_text_json_fallback(conn):
    qid = spent(conn)
    response = {"content": [{"type": "text", "text": 'ok {"task_id": "0190abcd-1234-json", "x": 1}'}]}
    assert record("meshy_image_to_3d", MESH, response, prefix=PREFIXES[1]).returncode == 0
    assert task_of(conn, qid) == "0190abcd-1234-json"


def test_record_text_label_fallback(conn):
    qid = spent(conn)
    assert record("meshy_image_to_3d", MESH, "Task ID: 0190abcd-1234-label\nDone").returncode == 0
    assert task_of(conn, qid) == "0190abcd-1234-label"


@pytest.mark.parametrize("response", [
    "nothing useful", {"content": []}, None, {"structuredContent": {"task_id": "x"}}, {"structuredContent": 5}, [1, 2],
])
def test_record_unparseable_leaves_row(conn, response):
    qid = spent(conn)
    assert record("meshy_image_to_3d", MESH, response).returncode == 0
    assert task_of(conn, qid) is None


def test_record_ignores_other_tools_and_garbage(conn):
    qid = spent(conn)
    assert record("meshy_get_task_status", MESH, {"structuredContent": {"task_id": "0190abcd-1234-zzz"}}
                  ).returncode == 0
    assert task_of(conn, qid) is None
    assert run_hook("meshy_record.py", None, raw="garbage").returncode == 0


def test_record_survives_broken_database(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    env = {**os.environ, "CTA_FABRICATION_DIR": str(blocker / "sub")}
    payload = {"session_id": SESSION, "tool_name": PREFIXES[0] + "meshy_image_to_3d", "tool_input": MESH,
               "tool_response": {"structuredContent": {"task_id": "0190abcd-1234-real"}}}
    assert run_hook("meshy_record.py", payload, env=env).returncode == 0
