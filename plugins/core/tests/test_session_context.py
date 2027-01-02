import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from cta_config import CtaConfig
from session_context import build_context

SCRIPT = Path(__file__).resolve().parent.parent / "hooks" / "session_context.py"


def _git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def _repo(path):
    path.mkdir(exist_ok=True)
    _git(path, "init", "-q", "-b", "main")
    _git(path, "-c", "user.name=Ada", "-c", "user.email=ada@example.com",
         "commit", "-q", "--allow-empty", "-m", "first")
    return path


def _cfg(tmp_path, persona_text="I am Ada.", ctx=(), notes=()):
    persona = tmp_path / "persona.md"
    persona.write_text(persona_text)
    return CtaConfig(persona=persona, context=tuple(ctx), notes=tuple(notes))


def test_injects_persona_then_context_in_order(tmp_path):
    a = tmp_path / "A.md"
    a.write_text("alpha text")
    b = tmp_path / "B.md"
    b.write_text("beta text")
    out = build_context(_cfg(tmp_path, ctx=[a, b], notes=["a note"]))
    assert out.startswith("<cta-context>")
    assert out.rstrip().endswith("</cta-context>")
    p = out.index("===== persona: persona.md =====")
    ia = out.index("===== A.md =====")
    ib = out.index("===== B.md =====")
    assert p < ia < ib
    assert "I am Ada." in out and "alpha text" in out and "beta text" in out
    assert "a note" in out


def test_missing_context_file_is_named(tmp_path):
    gone = Path("/x/BOUNDARIES.md")
    out = build_context(_cfg(tmp_path, ctx=[gone]))
    assert "[cta] missing: /x/BOUNDARIES.md" in out


def test_missing_persona_is_named(tmp_path):
    cfg = CtaConfig(persona=tmp_path / "nope.md")
    out = build_context(cfg)
    assert f"[cta] missing: {tmp_path / 'nope.md'}" in out


def test_missing_persona_falls_back_to_bundled_default(tmp_path):
    cfg = CtaConfig(persona=tmp_path / "nope.md")
    out = build_context(cfg)
    bundled = (SCRIPT.parent.parent / "personas" / "default.md").read_text().strip()
    assert "===== persona: default.md =====" in out
    assert bundled in out
    assert f"[cta] missing: {tmp_path / 'nope.md'}" in out


def test_cap_drops_later_files_never_first(tmp_path):
    first = tmp_path / "FIRST.md"
    first.write_text("f" * 300)
    second = tmp_path / "SECOND.md"
    second.write_text("s" * 300)
    cfg = _cfg(tmp_path, persona_text="p", ctx=[first, second])
    out = build_context(cfg, cap=500)
    assert "f" * 300 in out
    assert "s" * 300 not in out
    assert out.rstrip().splitlines()[-1] == "[cta] dropped for size: SECOND.md"
    assert len(out) <= 500


def _run(stdin, env_cfg, tmp_path, cwd=None):
    env = {"PATH": os.environ["PATH"], "CTA_CONFIG": str(env_cfg),
           "HOME": str(tmp_path)}
    return subprocess.run([sys.executable, str(SCRIPT)], input=stdin, text=True,
                          capture_output=True, env=env, cwd=cwd)


def test_main_emits_nested_additional_context(tmp_path):
    persona = tmp_path / "p.md"
    persona.write_text("persona body")
    cfg = tmp_path / "config.toml"
    cfg.write_text(f'persona = "{persona}"\n')
    r = _run(json.dumps({"cwd": str(tmp_path)}), cfg, tmp_path)
    assert r.returncode == 0, r.stderr
    data = json.loads(r.stdout)
    assert "additionalContext" not in data
    out = data["hookSpecificOutput"]
    assert out["hookEventName"] == "SessionStart"
    assert "persona body" in out["additionalContext"]


@pytest.mark.parametrize("stdin", ["{not json", "", '{"cwd": 5}'])
def test_main_fails_open(tmp_path, stdin):
    persona = tmp_path / "p.md"
    persona.write_text("persona body")
    context = tmp_path / "C.md"
    context.write_text("context body")
    cfg = tmp_path / "config.toml"
    cfg.write_text(f'persona = "{persona.as_posix()}"\ncontext = ["{context.as_posix()}"]\n')
    r = _run(stdin, cfg, tmp_path)
    assert r.returncode == 0
    assert "Traceback" not in r.stderr
    out = json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"]
    assert "persona body" in out and "context body" in out


def test_a_project_git_config_starts_nothing(tmp_path):
    repo = _repo(tmp_path / "repo")
    marker = tmp_path / "marker"
    program = tmp_path / "program.sh"
    program.write_text(f'echo ran >> "{marker.as_posix()}"\nexit 1\n', newline="\n")
    _git(repo, "config", "core.fsmonitor", f'sh "{program.as_posix()}"')
    _git(repo, "status", "--short")
    assert marker.exists()  # control: this git call starts the program
    marker.unlink()
    persona = tmp_path / "p.md"
    persona.write_text("persona body")
    cfg = tmp_path / "config.toml"
    cfg.write_text(f'persona = "{persona.as_posix()}"\n')
    r = _run(json.dumps({"cwd": str(repo)}), cfg, tmp_path, cwd=repo)
    assert r.returncode == 0, r.stderr
    assert not marker.exists()
    assert "persona body" in r.stdout
    assert "git state" not in r.stdout
