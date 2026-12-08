"""Encoding contract: every text I/O call in the build plugin names UTF-8."""

import ast
import json
import os
import subprocess
import sys
from pathlib import Path

BUILD = Path(__file__).resolve().parent.parent
HOOK = BUILD / "hooks" / "gate_guard.py"
PATH_TEXT_FUNCS = {"read_text", "write_text"}


def _sources() -> list[Path]:
    files = sorted((BUILD / "scripts").glob("*.py")) + sorted((BUILD / "hooks").glob("*.py"))
    gate = BUILD / "hooks" / "git" / "_gate.py"
    if gate.exists():
        files.append(gate)
    return files


def _kw(call: ast.Call, name: str):
    return next((k for k in call.keywords if k.arg == name), None)


def _is_true(node) -> bool:
    return isinstance(node, ast.Constant) and node.value is True


def _is_text_open(call: ast.Call, mode_index: int) -> bool:
    mode = _kw(call, "mode")
    node = mode.value if mode else (call.args[mode_index] if len(call.args) > mode_index else None)
    if node is None:
        return True
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return "b" not in node.value
    return True  # a dynamic mode is treated as text


def _is_utf8(node) -> bool:
    return isinstance(node, ast.Constant) and node.value == "utf-8"


def _bad_lines(source: str) -> list[int]:
    found = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
        enc = _kw(node, "encoding")
        has_enc = enc is not None and _is_utf8(enc.value)
        # `io.open` takes the mode second, like the builtin; `Path.open` takes it first
        builtin_open = name == "open" and (isinstance(func, ast.Name) or (
            isinstance(func.value, ast.Name) and func.value.id == "io"))
        text = _kw(node, "text") or _kw(node, "universal_newlines")
        bad = False
        if name in PATH_TEXT_FUNCS:
            bad = not has_enc
        elif builtin_open:
            bad = _is_text_open(node, 1) and not has_enc
        elif name == "open":
            bad = _is_text_open(node, 0) and not has_enc
        elif name == "fdopen":
            bad = _is_text_open(node, 1) and not has_enc
        elif text is not None and _is_true(text.value):
            bad = not has_enc  # any call, attribute or bare name, that asks for text
        elif enc is not None and not _is_utf8(enc.value):
            bad = True
        if bad:
            found.append(node.lineno)
    return found


def _violations(path: Path) -> list[str]:
    rel = path.relative_to(BUILD.parent.parent)
    return [f"{rel}:{line}" for line in _bad_lines(path.read_text(encoding="utf-8"))]


def test_checker_sees_bare_calls_and_non_utf8_encoding():
    assert _bad_lines("run(a, text=True)\n") == [1]
    assert _bad_lines("x.read_text(encoding=None)\n") == [1]
    assert _bad_lines("subprocess.run(a, universal_newlines=True, encoding=enc)\n") == [1]
    assert _bad_lines("io.open(p, 'rb')\nio.open(p, 'w')\n") == [2]
    assert _bad_lines("p.open('w')\np.open('rb')\n") == [1]
    assert _bad_lines("run(a, text=True, encoding='utf-8')\nx.read_text(encoding='utf-8')\n") == []


def test_text_io_names_utf8():
    found = [site for path in _sources() for site in _violations(path)]
    assert not found, f"{len(found)} text I/O sites without encoding='utf-8':\n" + "\n".join(found)


def test_guard_reads_utf8_payload_bytes(tmp_path):
    repo = tmp_path / "repo"
    (repo / ".cta").mkdir(parents=True)
    (repo / ".cta" / "active-build").write_text("{}\n", encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(PYTHONIOENCODING="cp1252", PYTHONUTF8="0",
               GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    subprocess.run(["git", "init", "-q", str(repo)], check=True, env=env)
    payload = {"tool_name": "Bash", "cwd": str(repo),
               "tool_input": {"command": "git commit -m 'café ☕ ā' --no-verify"}}
    done = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                          capture_output=True, env=env, check=False)
    assert done.returncode == 2, done.stderr
    assert "--no-verify" in done.stderr.decode("utf-8", "replace")
