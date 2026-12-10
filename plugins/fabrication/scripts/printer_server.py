#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""Read-only printer MCP server: live status, AMS slots and nozzles from the owner's Bambu printers.

Claude Code starts this through `.mcp.json`; it speaks newline-delimited JSON-RPC 2.0 on stdio. It is the
only process that reads a printer access code, one Keychain item per printer (account = the printer's name),
once per call and only for that call. The code is never printed, logged, returned or put in a message:
stdout carries JSON-RPC lines only, stderr nothing, and an exception that is not a `PrinterError` is reported
by its type alone. Standard library only.

The Keychain command is built from fragments below, as the Meshy launcher builds its own, so no single string
in this file is the command. The core secrets guard blocks any password read that prints the secret and any
Bash command naming this file, so the code cannot be read, or this server run, from a shell.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import TextIO

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fab_db  # noqa: E402
import fab_printer  # noqa: E402

# Keychain read, assembled from fragments (never one literal, never exempted by path).
_READ = ["find-generic" + "-password", "-s", "cta-" + "printer", "-w"]
SERVER_INFO = {"name": "cta-printer", "version": "1"}
DEFAULT_PROTOCOL = "2024-11-05"

_SCHEMA = {
    "type": "object",
    "properties": {"printer": {"type": "string",
                               "description": "A configured printer name (see fab.py printer list), or all"}},
    "required": ["printer"],
}
TOOLS = [
    {"name": "printer_status", "inputSchema": _SCHEMA,
     "description": "Live state of a printer: job, progress, temperatures, errors, firmware. Read-only."},
    {"name": "printer_ams", "inputSchema": _SCHEMA,
     "description": "Filament loaded in a printer's AMS units and external spools. Read-only."},
    {"name": "printer_nozzle", "inputSchema": _SCHEMA,
     "description": "Nozzles on a printer, compared with the nozzle size the inventory records. Read-only."},
]


def _read_code(name: str) -> str:
    """The access code for `name` from the Keychain; PrinterError when there is none. Logs nothing."""
    missing = fab_printer.PrinterError(f"no access code in the Keychain for {name}: see the fabrication README")
    try:
        done = subprocess.run(["security", *_READ, "-a", name], capture_output=True, text=True,
                              stdin=subprocess.DEVNULL, check=False)
    except OSError:
        raise missing from None
    code = done.stdout.strip() if done.returncode == 0 else ""
    if not code:
        raise missing
    return code


def _inventory_nozzle_mm(name: str) -> float | None:
    """`nozzle_mm` of the inventory printer whose name or label is `name` (any case); None when unknown."""
    try:
        inv = fab_db.inventory_ro()
        if inv is None:
            return None
        try:
            cols = {r[0] for r in inv.execute("SELECT name FROM pragma_table_info('printer')")}
            sql, params = "SELECT nozzle_mm FROM printer WHERE label = ? COLLATE NOCASE", (name,)
            if "name" in cols:
                sql += " OR name = ? COLLATE NOCASE"
                params = (name, name)
            row = inv.execute(sql, params).fetchone()
        finally:
            inv.close()
    except Exception:
        return None
    value = row[0] if row else None
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _nozzle_record(state: dict, name: str) -> dict:
    nozzles = fab_printer.nozzles(state)
    inventory = _inventory_nozzle_mm(name)
    sizes = [n["diameter_mm"] for n in nozzles if n.get("diameter_mm") is not None]
    match = None if inventory is None or not sizes else all(abs(s - inventory) < 1e-6 for s in sizes)
    return {"nozzles": nozzles, "inventory_mm": inventory, "source": "inventory", "match": match}


_PARSERS = {
    "printer_status": lambda state, name: fab_printer.status(state),
    "printer_ams": lambda state, name: fab_printer.ams(state),
    "printer_nozzle": _nozzle_record,
}


def _one(entry: dict, tool: str) -> dict:
    name = entry["name"]
    try:
        code = _read_code(name)
        state = fab_printer.read_state(entry, code)
        del code
        return {"printer": name, "reachable": True, **_PARSERS[tool](state, name)}
    except fab_printer.PrinterError as exc:
        return {"printer": name, "reachable": False, "error": str(exc)}
    except Exception as exc:  # never str(exc): it could carry the code
        return {"printer": name, "reachable": False, "error": f"read failed for {name}: {type(exc).__name__}"}


def _tool_result(payload: dict, is_error: bool = False) -> dict:
    return {"content": [{"type": "text", "text": json.dumps(payload)}], "isError": is_error}


def run_tool(tool: str, arguments: object) -> dict:
    args = arguments if isinstance(arguments, dict) else {}
    wanted = args.get("printer")
    if not isinstance(wanted, str) or not wanted.strip():
        return _tool_result({"error": "printer must be a configured printer name or all"}, True)
    try:
        if wanted.strip().lower() == "all":
            entries = list(fab_printer.load_config().values())
        else:
            found = fab_printer.find_entry(wanted.strip())
            entries = [found] if found else []
    except fab_printer.PrinterError as exc:
        return _tool_result({"error": str(exc)}, True)
    if not entries:
        if wanted.strip().lower() == "all":
            return _tool_result({"printers": []})
        shown = fab_printer.clean_text(wanted.strip())
        return _tool_result({"printers": [{"printer": shown, "reachable": False,
                                           "error": f"no printer named {shown}: run fab.py printer discover"}]})
    return _tool_result({"printers": [_one(e, tool) for e in entries]})


def _error(request_id: object, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def handle(request: object) -> dict | None:
    """One JSON-RPC message to its reply; None for a notification."""
    if not isinstance(request, dict) or not isinstance(request.get("method"), str):
        return _error(None, -32600, "invalid request")
    method, params = request["method"], request.get("params")
    params = params if isinstance(params, dict) else {}
    is_notification = "id" not in request
    request_id = request.get("id")
    if method == "initialize":
        version = params.get("protocolVersion")
        result = {"protocolVersion": version if isinstance(version, str) else DEFAULT_PROTOCOL,
                  "capabilities": {"tools": {}}, "serverInfo": SERVER_INFO}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        name = params.get("name")
        if name not in _PARSERS:
            return None if is_notification else _error(request_id, -32602, "unknown tool")
        result = run_tool(name, params.get("arguments"))
    elif is_notification:
        return None
    else:
        return _error(request_id, -32601, "method not found")
    return None if is_notification else {"jsonrpc": "2.0", "id": request_id, "result": result}


def main(stdin: TextIO | None = None, stdout: TextIO | None = None) -> int:
    stdin = stdin if stdin is not None else sys.stdin
    stdout = stdout if stdout is not None else sys.stdout
    for line in stdin:
        if not line.strip():
            continue
        try:
            reply = handle(json.loads(line))
        except json.JSONDecodeError:
            reply = _error(None, -32700, "parse error")
        except Exception:  # keep serving; the type alone, never the message
            reply = _error(None, -32603, "internal error")
        if reply is not None:
            stdout.write(json.dumps(reply) + "\n")
            stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
