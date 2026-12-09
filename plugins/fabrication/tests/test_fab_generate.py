import io
import json
import sys

import pytest

import fab

DID = "2026-12-07-test-dragon"
PARAMS = {"prompt": "a small dragon", "ai_model": "nano-banana-2"}


def run(capsys, *argv, stdin=None, monkeypatch=None):
    if stdin is not None:
        monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
    code = fab.main(list(argv))
    cap = capsys.readouterr()
    return code, cap.out, cap.err


def ok(capsys, *argv, **kw):
    code, out, err = run(capsys, *argv, **kw)
    assert code == 0, err
    return json.loads(out)


def add_design(capsys):
    ok(capsys, "design", "add", "--id", DID, "--title", "Test Dragon", "--kind", "toy")


def quote(capsys, monkeypatch, params=PARAMS, tool="meshy_text_to_image"):
    return ok(capsys, "generate", "quote", "--design", DID, "--tool", tool, "--stdin-json",
              stdin=json.dumps({"params": params}), monkeypatch=monkeypatch)


def test_quote_prints_quote_id_and_price(capsys, monkeypatch):
    add_design(capsys)
    out = quote(capsys, monkeypatch)
    assert out["quote"] == "q1"
    assert out["credits"] == 6
    assert out["status"] == "quoted"
    assert out["params"] == PARAMS


def test_quote_needs_stdin_json(capsys):
    add_design(capsys)
    code, _, err = run(capsys, "generate", "quote", "--design", DID, "--tool", "meshy_text_to_image")
    assert code == 2
    assert "--stdin-json" in err


@pytest.mark.parametrize("payload", [
    {"params": PARAMS, "extra": 1}, {"other": PARAMS}, {}, {"params": "text"}, [1], "x"])
def test_quote_stdin_only_params_object(capsys, monkeypatch, payload):
    add_design(capsys)
    code, _, err = run(capsys, "generate", "quote", "--design", DID, "--tool", "meshy_text_to_image",
                       "--stdin-json", stdin=json.dumps(payload), monkeypatch=monkeypatch)
    assert code == 2
    assert "error" in err


def test_quote_bad_json_exits_2(capsys, monkeypatch):
    add_design(capsys)
    code, _, _ = run(capsys, "generate", "quote", "--design", DID, "--tool", "meshy_text_to_image",
                     "--stdin-json", stdin="{nope", monkeypatch=monkeypatch)
    assert code == 2


def test_quote_unpriced_tool_exits_2(capsys, monkeypatch):
    add_design(capsys)
    code, _, _ = run(capsys, "generate", "quote", "--design", DID, "--tool", "meshy_rig",
                     "--stdin-json", stdin=json.dumps({"params": {}}), monkeypatch=monkeypatch)
    assert code == 2


def test_budget_close_and_quote_with_budget(capsys, monkeypatch):
    add_design(capsys)
    out = ok(capsys, "generate", "budget", "--design", DID, "--credits", "10")
    assert out == {"budget": "b1", "credits": 10, "status": "requested"}
    out = ok(capsys, "generate", "close", "b1")
    assert out["budget"] == "b1" and out["status"] == "closed"
    code, _, err = run(capsys, "generate", "quote", "--design", DID, "--tool", "meshy_text_to_image",
                       "--budget", "b1", "--stdin-json", stdin=json.dumps({"params": PARAMS}),
                       monkeypatch=monkeypatch)
    assert code == 2
    assert "budget" in err


@pytest.mark.parametrize("credits", ["0", "1001", "-3", "abc", "2.5"])
def test_budget_credits_range(capsys, credits):
    add_design(capsys)
    code, _, _ = run(capsys, "generate", "budget", "--design", DID, "--credits", credits)
    assert code == 2


def test_budget_cap_is_inclusive(capsys):
    add_design(capsys)
    assert ok(capsys, "generate", "budget", "--design", DID, "--credits", "1000")["credits"] == 1000


def test_close_bad_ref_exits_2(capsys):
    add_design(capsys)
    assert run(capsys, "generate", "close", "q1")[0] == 2
    assert run(capsys, "generate", "close", "b9")[0] == 2


def test_list_show_spend(capsys, monkeypatch):
    add_design(capsys)
    quote(capsys, monkeypatch)
    listed = ok(capsys, "generate", "list", "--design", DID)
    assert [r["id"] for r in listed["quotes"]] == [1]
    shown = ok(capsys, "generate", "show", "q1")
    assert shown["id"] == 1 and shown["status"] == "quoted"
    spent = ok(capsys, "generate", "spend", "--design", DID)
    assert spent["design_id"] == DID and spent["credits_spent"] == 0 and spent["quotes"] == 1
    assert run(capsys, "generate", "show", "b1")[0] == 2
    assert run(capsys, "generate", "show", "q99")[0] == 2


def test_update_task_id_and_cannot_approve_or_spend(capsys, monkeypatch):
    add_design(capsys)
    quote(capsys, monkeypatch)
    for status in ("approved", "spent"):
        code, _, err = run(capsys, "generate", "update", "q1", "--status", status)
        assert code == 2, status
        assert "error" in err
    assert ok(capsys, "generate", "show", "q1")["status"] == "quoted"
    out = ok(capsys, "generate", "update", "q1", "--task-id", "0190abcd-1234")
    assert out["task_id"] == "0190abcd-1234"


def test_update_asset_must_belong_to_design(capsys, monkeypatch):
    add_design(capsys)
    quote(capsys, monkeypatch)
    assert run(capsys, "generate", "update", "q1", "--asset-id", "99")[0] == 2
    assert run(capsys, "generate", "update", "q1", "--asset-id", "x")[0] == 2


def test_no_approve_subcommand(capsys):
    add_design(capsys)
    assert run(capsys, "generate", "approve", "q1")[0] == 2
    assert run(capsys, "generate", "consume", "q1")[0] == 2


def test_workspace_accepts_mesh_extensions(capsys):
    add_design(capsys)
    out = ok(capsys, "workspace", "--design", DID, "--kind", "mesh", "--ext", "glb")
    assert out["name"] == f"{DID}-mesh-1.glb"
    assert out["folder_relative"] == f"generated-meshes/{DID}"
    for ext in ("obj", "webp", "jpeg", "3mf"):
        assert ok(capsys, "workspace", "--design", DID, "--kind", "mesh", "--ext", ext)["name"].endswith(ext)
