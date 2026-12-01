"""No skill, template, grader or test under plugins/ names the retired doc names.

A project's requirements document is prd.md and each build plan is <topic>-plan.md.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLUGINS = ROOT / "plugins"

REQS = re.compile(r"reqs\\?\.md")
BARE_PLAN = re.compile(r"(?<![\w>.-])plan\\?\.md")


def _text_files():
    for path in sorted(PLUGINS.rglob("*")):
        if not path.is_file() or "__pycache__" in path.parts:
            continue
        try:
            yield path, path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue


def _hits(pattern):
    found = []
    for path, text in _text_files():
        for n, line in enumerate(text.splitlines(), 1):
            if pattern.search(line):
                found.append(f"{path.relative_to(ROOT)}:{n}: {line.strip()}")
    return found


def test_no_reqs_md():
    hits = _hits(REQS)
    assert not hits, "name prd.md instead of reqs.md:\n" + "\n".join(hits)


def test_no_bare_plan_md():
    hits = _hits(BARE_PLAN)
    assert not hits, "name <topic>-plan.md instead of plan.md:\n" + "\n".join(hits)
