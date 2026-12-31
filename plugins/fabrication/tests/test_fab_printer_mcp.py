"""Printer MCP server tests. Fakes only: no network, no Keychain, no real printer."""
import importlib
import io
import json
import sqlite3
import sys
from pathlib import Path

import pytest

import fab_printer

PLUGIN = Path(__file__).resolve().parent.parent
FIXTURES = PLUGIN / "tests" / "fixtures" / "printer"
SERVER_NAME = "printer" + "_server"
SERVER_FILE = PLUGIN / "scripts" / (SERVER_NAME + ".py")
MARKER = "ZZ-CODE-MARKER"
SERIAL = "01S00A000000000"
FINGERPRINT = "a" * 64


def fixture(name):
    return json.loads((FIXTURES / f"{name}_state.json").read_text())


def entry(name, model):
    return {"name": name, "model": model, "serial": SERIAL, "host": "192.168.1.50",
            "fingerprint": FINGERPRINT, "issuer": f"BBL Device CA {model}-V2",
            "pinned_at": "2026-12-10T00:00:00Z"}


@pytest.fixture
def server(monkeypatch, tmp_path):
    monkeypatch.setenv("CTA_PRINTERS", str(tmp_path / "printers.toml"))
    monkeypatch.syspath_prepend(str(PLUGIN / "scripts"))
    sys.modules.pop(SERVER_NAME, None)
    mod = importlib.import_module(SERVER_NAME)
    monkeypatch.setattr(mod, "_read_code", lambda name: MARKER)
    return mod


@pytest.fixture
def printers():
    fab_printer.save_entry(entry("Vulcan", "N7"))
    fab_printer.save_entry(entry("Daedalus", "N10"))


def drive(server, requests, capsys):
    """Feed the requests (dicts or raw strings) to main(); return (replies, raw stdout, stderr)."""
    lines = [r if isinstance(r, str) else json.dumps(r) for r in requests]
    stdin, stdout = io.StringIO("\n".join(lines) + "\n"), io.StringIO()
    server.main(stdin, stdout)
    raw = stdout.getvalue()
    err = capsys.readouterr()
    return [json.loads(line) for line in raw.splitlines()], raw, err.err + err.out


def call(server, capsys, tool, arguments):
    replies, raw, err = drive(server, [{"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                        "params": {"name": tool, "arguments": arguments}}], capsys)
    (reply,) = replies
    result = reply["result"]
    (item,) = result["content"]
    assert item["type"] == "text"
    return json.loads(item["text"]), result, raw + err


# ---------------------------------------------------------------- protocol

def test_protocol_handshake_list_and_ping(server, capsys):
    replies, raw, err = drive(server, [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": "two", "method": "ping"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
    ], capsys)
    assert len(raw.splitlines()) == 3
    assert [r["id"] for r in replies] == [1, "two", 3]
    assert replies[0]["result"] == {"protocolVersion": "2025-03-26", "capabilities": {"tools": {}},
                                    "serverInfo": {"name": "cta-printer", "version": "1"}}
    assert replies[1]["result"] == {}
    tools = replies[2]["result"]["tools"]
    assert [t["name"] for t in tools] == ["printer_status", "printer_ams", "printer_nozzle"]
    for tool in tools:
        assert tool["inputSchema"]["required"] == ["printer"]
        assert tool["inputSchema"]["properties"]["printer"]["type"] == "string"
    assert all(r["jsonrpc"] == "2.0" for r in replies)
    assert err == ""


def test_unknown_method_is_32601_and_malformed_json_is_32700_then_serving_continues(server, capsys):
    replies, raw, err = drive(server, [
        {"jsonrpc": "2.0", "id": 1, "method": "resources/list"},
        "{not json",
        {"jsonrpc": "2.0", "id": 2, "method": "ping"},
        {"jsonrpc": "2.0", "method": "notifications/something"},
    ], capsys)
    assert replies[0]["error"]["code"] == -32601 and replies[0]["id"] == 1
    assert replies[1]["error"]["code"] == -32700 and replies[1]["id"] is None
    assert replies[2] == {"jsonrpc": "2.0", "id": 2, "result": {}}
    assert len(replies) == 3
    assert err == ""


def test_unknown_tool_is_an_error(server, capsys):
    replies, _, _ = drive(server, [{"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                    "params": {"name": "printer_print", "arguments": {}}}], capsys)
    assert replies[0]["error"]["code"] == -32602


# ---------------------------------------------------------------- tools

def test_ams_for_daedalus_returns_nine_slots_and_never_the_code(server, printers, monkeypatch, capsys):
    seen = []

    def fake_read_state(e, code, **kw):
        seen.append((e["name"], code))
        return fixture("h3c")

    monkeypatch.setattr(fab_printer, "read_state", fake_read_state)
    body, result, output = call(server, capsys, "printer_ams", {"printer": "daedalus"})
    (record,) = body["printers"]
    assert record["printer"] == "Daedalus" and record["reachable"] is True
    assert len(record["units"][0]["slots"]) == 9
    assert record["source"] == "printer"
    assert result["isError"] is False
    assert seen == [("Daedalus", MARKER)]
    assert MARKER not in output


def test_status_for_vulcan(server, printers, monkeypatch, capsys):
    monkeypatch.setattr(fab_printer, "read_state", lambda e, code, **kw: fixture("p2s"))
    body, _, _ = call(server, capsys, "printer_status", {"printer": "Vulcan"})
    (record,) = body["printers"]
    assert record["state"] == "FINISH" and record["product"] == "Bambu Lab P2S"
    assert record["printer"] == "Vulcan" and record["reachable"] is True


def test_refused_code_is_a_record_not_an_error(server, printers, monkeypatch, capsys):
    def refuse(e, code, **kw):
        raise fab_printer.PrinterError("access code refused for Vulcan: set it again in the Keychain")

    monkeypatch.setattr(fab_printer, "read_state", refuse)
    body, result, output = call(server, capsys, "printer_status", {"printer": "Vulcan"})
    assert body == {"printers": [{"printer": "Vulcan", "reachable": False,
                                  "error": "access code refused for Vulcan: set it again in the Keychain"}]}
    assert result["isError"] is False
    assert MARKER not in output


def test_all_answers_each_printer_independently(server, printers, monkeypatch, capsys):
    def read(e, code, **kw):
        if e["name"] == "Vulcan":
            raise fab_printer.PrinterError("no answer from Vulcan")
        return fixture("h3c")

    monkeypatch.setattr(fab_printer, "read_state", read)
    body, _, _ = call(server, capsys, "printer_status", {"printer": "all"})
    by_name = {r["printer"]: r for r in body["printers"]}
    assert set(by_name) == {"Vulcan", "Daedalus"}
    assert by_name["Vulcan"] == {"printer": "Vulcan", "reachable": False, "error": "no answer from Vulcan"}
    assert by_name["Daedalus"]["reachable"] is True and by_name["Daedalus"]["layer"] == 504


def test_no_answer_carries_no_host(server, printers, monkeypatch, capsys):
    def silent(e, code, **kw):
        raise fab_printer.PrinterError("no answer from Vulcan")

    monkeypatch.setattr(fab_printer, "read_state", silent)
    body, _, output = call(server, capsys, "printer_ams", {"printer": "Vulcan"})
    assert body["printers"][0] == {"printer": "Vulcan", "reachable": False, "error": "no answer from Vulcan"}
    assert "192.168" not in output


def test_other_exceptions_are_reported_by_type_only(server, printers, monkeypatch, capsys):
    def boom(e, code, **kw):
        raise RuntimeError(MARKER)

    monkeypatch.setattr(fab_printer, "read_state", boom)
    body, result, output = call(server, capsys, "printer_status", {"printer": "Vulcan"})
    assert body["printers"][0] == {"printer": "Vulcan", "reachable": False,
                                   "error": "read failed for Vulcan: RuntimeError"}
    assert result["isError"] is False
    assert MARKER not in output
    assert "Traceback" not in output


def test_a_failing_keychain_read_is_a_record_error(server, printers, monkeypatch, capsys):
    def no_code(name):
        raise fab_printer.PrinterError(f"no access code in the Keychain for {name}: see the fabrication README")

    monkeypatch.setattr(server, "_read_code", no_code)
    monkeypatch.setattr(fab_printer, "read_state", lambda *a, **k: pytest.fail("must not connect"))
    body, _, _ = call(server, capsys, "printer_status", {"printer": "Vulcan"})
    assert body["printers"][0]["reachable"] is False
    assert "no access code in the Keychain for Vulcan" in body["printers"][0]["error"]


def test_unknown_printer_name(server, printers, capsys):
    body, _, _ = call(server, capsys, "printer_status", {"printer": "Zeus"})
    assert body == {"printers": [{"printer": "Zeus", "reachable": False,
                                  "error": "no printer named Zeus: run fab.py printer discover"}]}


def test_bad_arguments_are_a_tool_error(server, printers, capsys):
    body, result, _ = call(server, capsys, "printer_status", {})
    assert result["isError"] is True
    assert "printer" in body["error"]


def _inventory(tmp_path, rows):
    folder = tmp_path / "inventory"
    folder.mkdir()
    db = sqlite3.connect(folder / "inventory.db")
    db.execute("CREATE TABLE printer (id INTEGER PRIMARY KEY, label TEXT NOT NULL UNIQUE, model TEXT,"
               " nozzle_mm REAL, name TEXT)")
    db.executemany("INSERT INTO printer (label, name, nozzle_mm) VALUES (?, ?, ?)", rows)
    db.commit()
    db.close()


def test_nozzle_matches_inventory_by_name(server, printers, monkeypatch, tmp_path, capsys):
    _inventory(tmp_path, [("P2S-1", "Vulcan", 0.4)])
    monkeypatch.setattr(fab_printer, "read_state", lambda e, code, **kw: fixture("p2s"))
    body, _, _ = call(server, capsys, "printer_nozzle", {"printer": "Vulcan"})
    (record,) = body["printers"]
    assert record["inventory_mm"] == 0.4 and record["source"] == "inventory" and record["match"] is True
    assert record["nozzles"][0]["diameter_mm"] == 0.4


def test_nozzle_matches_inventory_by_label_and_flags_a_mismatch(server, printers, monkeypatch, tmp_path, capsys):
    _inventory(tmp_path, [("vulcan", None, 0.6)])
    monkeypatch.setattr(fab_printer, "read_state", lambda e, code, **kw: fixture("p2s"))
    body, _, _ = call(server, capsys, "printer_nozzle", {"printer": "Vulcan"})
    record = body["printers"][0]
    assert record["inventory_mm"] == 0.6 and record["match"] is False


def test_nozzle_without_an_inventory_database(server, printers, monkeypatch, capsys):
    monkeypatch.setattr(fab_printer, "read_state", lambda e, code, **kw: fixture("p2s"))
    body, _, _ = call(server, capsys, "printer_nozzle", {"printer": "Vulcan"})
    record = body["printers"][0]
    assert record["inventory_mm"] is None and record["match"] is None and record["source"] == "inventory"


# ---------------------------------------------------------------- _read_code

def test_read_code_runs_security_without_logging_it(monkeypatch, capsys):
    monkeypatch.syspath_prepend(str(PLUGIN / "scripts"))
    sys.modules.pop(SERVER_NAME, None)
    mod = importlib.import_module(SERVER_NAME)
    calls = []

    class Done:
        returncode = 0
        stdout = MARKER + "\n"
        stderr = "SECURITY-STDERR"

    def fake_run(argv, **kw):
        calls.append((argv, kw))
        return Done()

    monkeypatch.setattr(mod.subprocess, "run", fake_run)
    assert mod._read_code("Vulcan") == MARKER
    ((argv, kw),) = calls
    assert argv[0] == "security" and argv[-2:] == ["-a", "Vulcan"]
    assert kw["capture_output"] is True and kw["stdin"] is mod.subprocess.DEVNULL
    out = capsys.readouterr()
    assert MARKER not in out.out + out.err


@pytest.mark.parametrize("returncode,stdout", [(44, ""), (0, "\n")])
def test_read_code_failure_is_a_printer_error_without_security_output(monkeypatch, capsys, returncode, stdout):
    monkeypatch.syspath_prepend(str(PLUGIN / "scripts"))
    sys.modules.pop(SERVER_NAME, None)
    mod = importlib.import_module(SERVER_NAME)

    class Done:
        stderr = "SECURITY-STDERR"

    done = Done()
    done.returncode, done.stdout = returncode, stdout
    monkeypatch.setattr(mod.subprocess, "run", lambda *a, **k: done)
    with pytest.raises(fab_printer.PrinterError) as exc:
        mod._read_code("Vulcan")
    assert str(exc.value) == "no access code in the Keychain for Vulcan: see the fabrication README"


# ---------------------------------------------------------------- source and config

def test_source_never_holds_the_keychain_command_whole():
    src = SERVER_FILE.read_text()
    assert ("find-generic" + "-password") not in src
    assert ("security find-generic") not in src
    assert ("-s cta-" + "printer") not in src
    assert "shell=True" not in src
    assert src.startswith("#!/usr/bin/env -S uv run --script\n# /// script\n# requires-python = \">=3.12\"")


def test_mcp_json_has_the_printer_server():
    config = json.loads((PLUGIN / ".mcp.json").read_text())
    assert config["mcpServers"]["printer"] == {
        "command": "uv",
        "args": ["tool", "run", "--isolated", "--python", ">=3.12", "python",
                 "${CLAUDE_PLUGIN_ROOT}/scripts/" + SERVER_NAME + ".py"]}
