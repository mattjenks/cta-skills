"""Every git call a hook file makes turns the file monitor off, or only runs `rev-parse`.

A project's git config can name a program that git starts. `gitgate.py` lives outside the hook folders;
the planted guard and session tests in `plugins/build/tests` cover it.
"""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def git_calls(source: str) -> list[tuple[int, bool]]:
    """(line, safe) for each list that starts with "git"."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if not (isinstance(node, ast.List) and node.elts):
            continue
        values = [e.value if isinstance(e, ast.Constant) else None for e in node.elts]
        if values[0] == "git":
            found.append((node.lineno, "core.fsmonitor=" in values or "rev-parse" in values))
    return found


def test_hook_files_call_git_with_the_file_monitor_off():
    calls = [(path.relative_to(ROOT).as_posix(), line, safe)
             for path in sorted(ROOT.glob("plugins/*/hooks/**/*.py"))
             for line, safe in git_calls(path.read_text(encoding="utf-8"))]
    assert calls, "the scan found no git call"
    assert [f"{path}:{line}" for path, line, safe in calls if not safe] == []


def test_the_scan_reports_a_bare_call():
    assert git_calls('import subprocess\nsubprocess.run(["git", "-C", path, "status"])\n') == [(2, False)]
