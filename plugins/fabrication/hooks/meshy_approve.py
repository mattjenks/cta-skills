#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""UserPromptSubmit hook: turn the owner's typed `approve q<id> [b<id> ...]` into approved ledger rows.

Only a prompt whose whole stripped text is the approve command counts; the pattern is checked before the
database is opened, so ordinary prompts cost nothing. It never blocks: any error exits 0 silently. The
database status is bookkeeping; the spend gate re-checks the session transcript.
"""
import json
import re
import sys
from pathlib import Path

APPROVE_RE = re.compile(r"approve(\s+[qb][0-9]+)+", re.IGNORECASE)
REF_RE = re.compile(r"[qb][0-9]+", re.IGNORECASE)


def main() -> None:
    try:
        data = json.loads(sys.stdin.read())
        prompt = data.get("prompt")
        session_id = data.get("session_id")
        if not isinstance(prompt, str) or not isinstance(session_id, str) or not session_id:
            return
        text = prompt.strip()
        if not APPROVE_RE.fullmatch(text):
            return
        refs = list(dict.fromkeys(ref.lower() for ref in REF_RE.findall(text.split(None, 1)[1])))
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
        import fab_db
        import fab_meshy
        conn = fab_db.connect()
        try:
            results = [fab_meshy.approve(conn, ref, session_id) for ref in refs]
        finally:
            conn.close()
        lines = "; ".join(f"{r['ref']} {r['result']}" for r in results)
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": f"[meshy] Owner approval recorded: {lines}."}}))
    except Exception:
        return


if __name__ == "__main__":
    main()
    sys.exit(0)
