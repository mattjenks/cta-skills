#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""SessionStart (no matcher, so every source) hook: bring the commit gate up to this plugin.

It repairs the shared launcher folder and moves the saved plugin path forward (`gitgate.refresh`,
which creates nothing for someone who never installed the gate). It then moves the session's
repository to the launchers when that repository has a gate record and its hooks path is still
the recorded one (`gitgate.migrate`). It prints one `systemMessage` line when it moves a
repository and is silent otherwise. It never exits non-zero.

The repository is found from the payload `cwd` only: an unreadable payload moves nothing.
"""

import json
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))


def main() -> int:
    try:
        import gitgate

        gitgate.refresh()
        data = json.loads(sys.stdin.buffer.read().decode("utf-8"))
        cwd = data.get("cwd") if isinstance(data, dict) else None
        if isinstance(cwd, str) and cwd and gitgate.migrate(Path(cwd)):
            name = gitgate._toplevel(Path(cwd)).name
            print(json.dumps({"systemMessage": f"cta commit gate (build {gitgate.plugin_version()}): "
                                               f"moved {name} to the shared launchers"}))
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
