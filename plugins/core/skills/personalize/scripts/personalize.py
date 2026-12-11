#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""Set the user's Claude Code output style to Plain Direct.

CLI (apply prints JSON; errors go to stderr with exit 2):
  personalize.py apply [--settings PATH] [--style NAME]
      Set the top-level outputStyle key in settings.json (default ~/.claude/settings.json).
      Backs up an existing file first. Writes nothing when the style is already set.
      Reports user-level style files that share the shipped style's name in `shadow`.
  personalize.py show-block
      Print the claude.ai instructions block as raw text.
Stdlib only.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent
DEFAULT_SETTINGS = Path.home() / ".claude" / "settings.json"
DEFAULT_STYLE = "core:Plain Direct"
STYLE_NAME = "Plain Direct"
BLOCK_FILE = SKILL_DIR / "references" / "claude-ai-instructions.md"


class PersonalizeError(Exception):
    """The settings file cannot be changed safely."""


def _frontmatter_name(path: Path) -> str | None:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    match = re.match(r"---\r?\n(.*?)\r?\n---", text, re.DOTALL)
    if not match:
        return None
    for line in match.group(1).splitlines():
        key, sep, value = line.partition(":")
        if sep and key.strip() == "name":
            return value.strip().strip("\"'")
    return None


def find_shadow(settings: Path) -> list[str]:
    folder = settings.parent / "output-styles"
    if not folder.is_dir():
        return []
    return [str(p) for p in sorted(folder.glob("*.md")) if _frontmatter_name(p) == STYLE_NAME]


def apply(settings: Path, style: str) -> dict:
    settings = Path(settings).expanduser()
    shadow = find_shadow(settings)
    result = {"settings": str(settings), "old": None, "new": style, "changed": True,
              "backup": None, "shadow": shadow}
    if not settings.exists():
        settings.parent.mkdir(parents=True, exist_ok=True)
        settings.write_text(json.dumps({"outputStyle": style}, indent=2) + "\n", encoding="utf-8")
        return result
    try:
        data = json.loads(settings.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise PersonalizeError(f"{settings} is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise PersonalizeError(f"{settings} must hold a JSON object at the top level")
    result["old"] = data.get("outputStyle")
    if result["old"] == style:
        result["changed"] = False
        return result
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup = settings.with_name(f"{settings.name}.bak-{stamp}")
    shutil.copy2(settings, backup)
    result["backup"] = str(backup)
    data["outputStyle"] = style
    settings.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return result


def show_block() -> str:
    text = BLOCK_FILE.read_text(encoding="utf-8")
    match = re.search(r"```text\r?\n(.*?)\r?\n```", text, re.DOTALL)
    if not match:
        raise PersonalizeError(f"no text block in {BLOCK_FILE}")
    return match.group(1) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_apply = sub.add_parser("apply", help="set outputStyle in settings.json")
    p_apply.add_argument("--settings", type=Path, default=DEFAULT_SETTINGS)
    p_apply.add_argument("--style", default=DEFAULT_STYLE)
    sub.add_parser("show-block", help="print the claude.ai instructions block")
    args = parser.parse_args(argv)
    try:
        if args.cmd == "apply":
            print(json.dumps(apply(args.settings, args.style), indent=2))
        else:
            sys.stdout.write(show_block())
    except (PersonalizeError, OSError) as exc:
        print(f"personalize: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
