#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""PreToolUse hook for the Meshy MCP server: the credit-spend gate.

- Free tools pass. `meshy_download_model` needs an absolute, new `save_to` inside the design's
  `generated-meshes/<design>` or `concepts/<design>` folder with an image or mesh extension.
  `meshy_cancel_task` with `confirm_delete` is refused.
- The five generation tools spend only through `fab_meshy.consume`: an approved ledger row for exactly this
  tool and these parameters, approved by this session's owner. The approval proof is a genuine typed user
  entry in the session transcript (`transcript_approves`); the database status alone is not enough.
- Every other Meshy tool, and any tool name containing `__meshy_` that does not parse, is refused.

Fails closed: any error on a spend or unparsed Meshy tool exits 2 with the reason on stderr. The hooks.json
command ends `|| exit 2`, so a process failure (missing uv, old Python, import error) blocks too.
Malformed input for a non-Meshy tool exits 0.
"""
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

TOOL_RE = re.compile(r"^mcp__(?:plugin_fabrication_)?meshy__(meshy_[a-z0-9_]+)$")
APPROVE_RE = re.compile(r"approve(\s+[qb][0-9]+)+", re.IGNORECASE)
REF_RE = re.compile(r"[qb][0-9]+", re.IGNORECASE)
SAVE_EXTS = frozenset({".glb", ".stl", ".obj", ".png", ".jpg", ".webp"})
SAVE_FOLDERS = ("generated-meshes", "concepts")
CHUNK = 1 << 16
WINDOW = timedelta(minutes=60)  # an approval is good for 60 minutes from the owner's typed line


class Refuse(Exception):
    """A reason to block, shown on stderr."""


def canonical(params: dict) -> str:
    return json.dumps(params, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _parse_time(text) -> datetime | None:
    if not isinstance(text, str):
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _reverse_lines(path: str):
    """Yield the lines of a file from the last to the first without loading it whole."""
    with open(path, "rb") as handle:
        handle.seek(0, os.SEEK_END)
        pos = handle.tell()
        tail = b""
        while pos > 0:
            step = min(CHUNK, pos)
            pos -= step
            handle.seek(pos)
            parts = (handle.read(step) + tail).split(b"\n")
            tail = parts[0]
            for line in reversed(parts[1:]):
                yield line
        yield tail


def _typed_text(entry: dict) -> str | None:
    """The text of a genuine typed user entry, else None."""
    if entry.get("type") != "user" or entry.get("isSidechain") is True or entry.get("isMeta") is True:
        return None
    message = entry.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        return content
    if isinstance(content, list) and content and all(
            isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str) for b in content):
        return "\n".join(b["text"] for b in content)
    return None


def approval_time(transcript_path: str, session_id: str, ref: str, after: str) -> datetime | None:
    """When this session's transcript holds the owner's typed `approve ... <ref>` after `after`, else None."""
    floor = _parse_time(after)
    if floor is None or not session_id or not isinstance(transcript_path, str) or not transcript_path:
        return None
    ref = ref.lower()
    try:
        for raw in _reverse_lines(transcript_path):
            try:
                entry = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(entry, dict):
                continue
            when = _parse_time(entry.get("timestamp"))
            if when is not None and when <= floor:
                if entry.get("type") in ("user", "assistant"):
                    return None  # everything earlier is older than the quote
                continue
            if entry.get("sessionId") != session_id or when is None:
                continue
            text = _typed_text(entry)
            if text is None:
                continue
            text = text.strip()
            if APPROVE_RE.fullmatch(text) and ref in {r.lower() for r in REF_RE.findall(text)}:
                return when
    except OSError:
        return None
    return None


def transcript_approves(transcript_path: str, session_id: str, ref: str, after: str) -> bool:
    return approval_time(transcript_path, session_id, ref, after) is not None


def already_called(transcript_path: str, tool: str, params: dict, since: datetime, own_id) -> bool:
    """True when the transcript holds, after `since`, an assistant call of this Meshy tool with exactly these
    parameters other than the current call (`own_id`): the approval was already used."""
    wanted = canonical(params)
    try:
        for raw in _reverse_lines(transcript_path):
            try:
                entry = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(entry, dict):
                continue
            when = _parse_time(entry.get("timestamp"))
            if when is not None and when <= since and entry.get("type") in ("user", "assistant"):
                return False
            message = entry.get("message")
            content = message.get("content") if entry.get("type") == "assistant" and isinstance(message, dict) else None
            for block in content if isinstance(content, list) else ():
                if not (isinstance(block, dict) and block.get("type") == "tool_use"):
                    continue
                name = block.get("name")
                match = TOOL_RE.match(name) if isinstance(name, str) else None
                if (match and match.group(1) == tool and block.get("id") != own_id
                        and isinstance(block.get("input"), dict) and canonical(block["input"]) == wanted):
                    return True
    except OSError:
        return False
    return False


def check_save_to(params: dict, fab_db) -> None:
    value = params.get("save_to")
    if not isinstance(value, str) or not value:
        raise Refuse("meshy_download_model needs 'save_to': an absolute new file path inside the design's "
                     "generated-meshes/<design> or concepts/<design> folder")
    path = Path(value)
    if not path.is_absolute():
        raise Refuse(f"save_to {value!r} must be an absolute path")
    if ".." in path.parts:
        raise Refuse(f"save_to {value!r} must not contain '..'")
    if path.suffix.lower() not in SAVE_EXTS:
        raise Refuse("save_to must end in .glb, .stl, .obj, .png, .jpg or .webp")
    root = fab_db.workspace().resolve()
    parent = Path(os.path.realpath(path.parent))
    ok = (parent.parent.parent == root and parent.parent.name in SAVE_FOLDERS
          and fab_db.DESIGN_ID_RE.match(parent.name))
    if not ok:
        raise Refuse(f"save_to {value!r} must sit directly in <workspace>/generated-meshes/<design> or "
                     "<workspace>/concepts/<design>; get the folder from 'fab.py workspace'")
    if os.path.lexists(path):
        raise Refuse(f"save_to {value!r} already exists (file or symlink): pick a new file name")


def spend(tool: str, params: dict, data: dict, fab_db, fab_meshy) -> None:
    if tool not in fab_meshy.GENERATION_TOOLS:
        raise Refuse(f"{tool} cannot be quoted: only the five generation tools can be approved and spent; "
                     "it stays blocked")
    session_id = data.get("session_id")
    if not isinstance(session_id, str) or not session_id:
        raise Refuse("no session id in the hook input: cannot check the owner's approval")
    transcript = data.get("transcript_path")

    def verify(row: dict) -> str | None:
        try:
            fab_meshy.check_local_paths(conn, row["design_id"], params)
        except fab_db.FabError as exc:
            return str(exc)
        if row["budget_id"] is not None:
            if row["tool"] not in fab_meshy.IMAGE_TOOLS:
                return "meshes need their own approval: a budget covers image rounds only"
            budget = conn.execute("SELECT session_id, requested_at, status FROM generation_budget WHERE id=?",
                                  (row["budget_id"],)).fetchone()
            if not budget or budget["status"] != "approved":
                return (f"b{row['budget_id']} not approved in this session: the budget is "
                        f"{budget['status'] if budget else 'missing'}, not approved")
            ref, stored, after = f"b{row['budget_id']}", budget["session_id"], budget["requested_at"]
        else:
            ref, stored, after = f"q{row['id']}", row["session_id"], row["quoted_at"]
        approved_at = (approval_time(transcript, session_id, ref, after)
                       if stored and stored == session_id else None)
        if approved_at is not None:
            if datetime.now(timezone.utc) > approved_at + WINDOW:
                return f"approval of {ref} expired: it lasts 60 minutes from the owner's 'approve {ref}'; ask again"
            if already_called(transcript, tool, params, approved_at, data.get("tool_use_id")):
                return f"{ref}: this exact call was already made after its approval; quote it again"
            return None
        return (f"{ref} not approved in this session: the owner's own typed message 'approve {ref}' was not "
                "found in this session's transcript")

    conn = fab_db.connect()
    try:
        fab_meshy.consume(conn, tool, params, session_id, verify)
    except fab_db.FabError as exc:
        raise Refuse(str(exc)) from None
    finally:
        conn.close()


def decide(raw: str) -> None:
    """Raise Refuse (or any exception) to block; return to allow."""
    try:
        data = json.loads(raw)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        if "__meshy_" in raw:
            raise Refuse("unreadable hook input for a Meshy tool")
        return
    name = data.get("tool_name")
    if not isinstance(name, str):
        if "__meshy_" in raw:
            raise Refuse("hook input has no readable tool name")
        return
    match = TOOL_RE.match(name)
    if not match:
        if "__meshy_" in name:
            raise Refuse(f"unrecognised Meshy tool name {name!r}: blocked")
        return
    tool = match.group(1)
    params = data.get("tool_input")
    here = Path(__file__).resolve().parent.parent / "scripts"
    sys.path.insert(0, str(here))
    import fab_db
    import fab_meshy
    if tool in fab_meshy.FREE_TOOLS:
        if tool == "meshy_download_model":
            check_save_to(params if isinstance(params, dict) else {}, fab_db)
        elif tool == "meshy_cancel_task" and isinstance(params, dict) and params.get("confirm_delete"):
            raise Refuse("meshy_cancel_task with confirm_delete deletes the task for good: the owner does "
                         "that in Meshy, not here")
        return
    if not isinstance(params, dict):
        raise Refuse(f"{tool}: no tool parameters in the hook input")
    spend(tool, params, data, fab_db, fab_meshy)


def main() -> int:
    raw = ""
    try:
        raw = sys.stdin.read()
        decide(raw)
        return 0
    except Refuse as exc:
        print(f"Meshy gate: {exc}", file=sys.stderr)
        return 2
    except BaseException as exc:  # fail closed on anything unexpected
        if "__meshy_" not in raw:
            return 0  # not a Meshy call (or unreadable input that never named one)
        print(f"Meshy gate: failed closed ({type(exc).__name__}: {exc})", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
