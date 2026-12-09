#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""PostToolUse hook: record the Meshy task id on the ledger row a generation call just spent.

The id comes from `tool_response.structuredContent.task_id` first. Only when there is no structured
content does it fall back to the response text, which can echo model-chosen prompts. Best effort: it never
blocks and any error exits 0.
"""
import json
import re
import sys
from pathlib import Path

TOOL_RE = re.compile(r"^mcp__(?:plugin_fabrication_)?meshy__(meshy_[a-z0-9_]+)$")
TASK_ID_RE = re.compile(r"[A-Za-z0-9-]{8,64}")
TASK_JSON_RE = re.compile(r'"task_id"\s*:\s*"([A-Za-z0-9-]{8,64})"')
TASK_LABEL_RE = re.compile(r"Task ID:\s*([A-Za-z0-9-]{8,64})")


def _text(response) -> str:
    if isinstance(response, str):
        return response
    if isinstance(response, dict):
        return _text(response.get("content"))
    if isinstance(response, list):
        return "\n".join(b["text"] for b in response
                         if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str))
    return ""


def find_task_id(response) -> str | None:
    if isinstance(response, dict) and "structuredContent" in response:
        structured = response["structuredContent"]
        value = structured.get("task_id") if isinstance(structured, dict) else None
        return value if isinstance(value, str) and TASK_ID_RE.fullmatch(value) else None
    text = _text(response)
    for pattern in (TASK_JSON_RE, TASK_LABEL_RE):
        match = pattern.search(text)
        if match:
            return match.group(1)
    return None


def main() -> None:
    try:
        data = json.loads(sys.stdin.read())
        match = TOOL_RE.match(data.get("tool_name", ""))
        params = data.get("tool_input")
        if not match or not isinstance(params, dict):
            return
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
        import fab_db
        import fab_meshy
        tool = match.group(1)
        if tool not in fab_meshy.GENERATION_TOOLS:
            return
        task_id = find_task_id(data.get("tool_response"))
        if not task_id:
            return
        conn = fab_db.connect()
        try:
            fab_meshy.record_task(conn, tool, params, task_id)
        finally:
            conn.close()
    except Exception:
        return


if __name__ == "__main__":
    main()
    sys.exit(0)
