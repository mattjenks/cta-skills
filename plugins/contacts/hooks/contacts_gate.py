#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""PreToolUse hook for the contacts MCP server: each write waits for the owner's own Allow.

- `contact_find`, `contact_get` and `contact_status` pass with no output.
- A write that passes `check_write` returns `permissionDecision: ask`, with every value in the reason.
- Everything else from this server is blocked, as is a write in a permission mode that may not prompt.

Fails closed: exit 2 blocks, and stderr holds a fixed sentence with no value in it. The hooks.json
command ends `|| exit 2` and sets `onFailure: block`, so a hook that cannot run or times out blocks too.
Another server's tool exits 0.
"""
import json
import re
import sys
from pathlib import Path

TOOL_RE = re.compile(r"^mcp__(?:plugin_contacts_)?contacts__(contact_[a-z_]+)$")
# How this server's tool names start. A server that someone else named `contacts` may hold other tools.
OURS = ("mcp__plugin_contacts_contacts__", "mcp__contacts__contact_")
READ_TOOLS = ("contact_find", "contact_get", "contact_status")
NO_PROMPT_MODES = ("bypassPermissions", "dontAsk")
UNCLEAR = "Contacts gate: blocked. The contact request could not be checked."
NO_PROMPT = "Contacts gate: blocked. A contact change needs your Allow, and this permission mode may not ask."


class Refuse(Exception):
    """A fixed sentence to block with."""


def names_this_server(text: str) -> bool:
    return any(start in text for start in OURS)


def decide(raw: str) -> str:
    """The text to print. Raise to block."""
    try:
        data = json.loads(raw)
    except ValueError:
        data = None
    name = data.get("tool_name") if isinstance(data, dict) else None
    if not isinstance(name, str):
        if names_this_server(raw):
            raise Refuse(UNCLEAR)
        return ""
    match = TOOL_RE.fullmatch(name)
    if not match:
        if name.startswith(OURS):
            raise Refuse(UNCLEAR)
        return ""
    tool = match.group(1)
    if tool in READ_TOOLS:
        return ""
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
    from contacts_core import check_write, prompt_text

    request = check_write(tool, data.get("tool_input"))  # refuses an unknown tool
    if data.get("permission_mode") in NO_PROMPT_MODES:
        raise Refuse(NO_PROMPT)
    return json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "ask",
        "permissionDecisionReason": prompt_text(request)}})


def main() -> int:
    try:
        # Bytes, so the prompt shows the same text whatever the locale is.
        output = decide(sys.stdin.buffer.read().decode("utf-8"))
        if output:
            print(output)
        return 0
    except Refuse as exc:
        print(exc, file=sys.stderr)
        return 2
    except BaseException:  # fail closed; an exception's text can hold a value
        print(UNCLEAR, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
