"""Every git call a hook file makes turns the file monitor off and sets its own environment, or only runs
`rev-parse`.

A project's git config can name a program that git starts. This is a reminder for a new hook: it reads
list literals, and the planted tests in `plugins/build/tests` show that the environment turns fetching
off. They also cover `gitgate.py`, which lives outside the hook folders.
"""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def git_calls(source: str) -> list[tuple[int, bool]]:
    """(line, safe) for each list that starts with "git"."""
    found = []
    tree = ast.parse(source)
    own_env = {id(arg) for call in ast.walk(tree) if isinstance(call, ast.Call)
               and any(k.arg == "env" for k in call.keywords) for arg in call.args}
    for node in ast.walk(tree):
        if not (isinstance(node, ast.List) and node.elts):
            continue
        values = [e.value if isinstance(e, ast.Constant) else None for e in node.elts]
        if values[0] == "git":
            quiet = "core.fsmonitor=" in values and id(node) in own_env
            found.append((node.lineno, quiet or "rev-parse" in values))
    return found


def test_hook_files_call_git_with_the_file_monitor_off():
    calls = [(path.relative_to(ROOT).as_posix(), line, safe)
             for path in sorted(ROOT.glob("plugins/*/hooks/**/*.py"))
             for line, safe in git_calls(path.read_text(encoding="utf-8"))]
    assert calls, "the scan found no git call"
    assert [f"{path}:{line}" for path, line, safe in calls if not safe] == []


def test_the_scan_reports_an_unsafe_call():
    assert git_calls('run(["git", "-C", path, "status"], env=env)\n') == [(1, False)]
    assert git_calls('run(["git", "-c", "core.fsmonitor=", "ls-files"])\n') == [(1, False)]
    assert git_calls('run(["git", "-c", "core.fsmonitor=", "ls-files"], env=env)\n') == [(1, True)]
