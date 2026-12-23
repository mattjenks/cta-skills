#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""CTA commit gate body, run by the sh launchers next to it as `_gate.py <hook-name> [args...]`.

Scans the index git is about to commit; blocks (exit 1) on findings, a missing scanner,
the deadline or any error; then chains to the repo's own hook. See scripts/gitgate.py.
"""

import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parent.parent.parent / "scripts"))


def _own_version() -> str:
    """The plugin version read without gitgate, which may be what failed to import."""
    try:
        manifest = HERE.parent.parent.parent / ".claude-plugin" / "plugin.json"
        version = json.loads(manifest.read_text(encoding="utf-8"))["version"]
        return version if re.fullmatch(r"[0-9A-Za-z.+-]{1,64}", version) else "unknown"
    except Exception:
        return "unknown"


try:
    import platform_env

    os.environ.update(platform_env.augment_path())
    if platform_env.system() == "windows":
        os.environ["NoDefaultCurrentDirectoryInExePath"] = "1"
    import gitgate
except Exception as exc:  # broken install: fail closed
    print(f"cta commit gate (build {_own_version()}) error: {type(exc).__name__}", file=sys.stderr)
    sys.exit(1)

if len(sys.argv) < 2:
    print(f"{gitgate.label()} error: no hook name", file=sys.stderr)
    sys.exit(1)

sys.exit(gitgate.hook_main(sys.argv[1], sys.argv[2:]))
