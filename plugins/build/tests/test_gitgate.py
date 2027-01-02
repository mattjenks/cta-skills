"""The commit gate as real git hooks (pre-commit, pre-merge-commit, pre-applypatch).

Real throwaway repositories with an explicit identity; scanners are faked through a
directory on PATH. Every `git commit` here runs the real hook files through uv.
"""

import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

import gitgate
import kbwork
import platform_env
import waivers
from findings import Finding

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tests"))

from planted_git import missing_tree_repo  # noqa: E402

PLUGIN = Path(__file__).resolve().parent.parent
HOOK_DIR = PLUGIN / "hooks" / "git"
HOOK_NAMES = ("pre-commit", "pre-merge-commit", "pre-applypatch")
MARK = "DANGER"

# The fake scanners below are sh scripts. On Windows the gate runs only .exe scanners (a batch or
# script wrapper is refused by design), so a real commit through a faked scanner cannot happen
# there. Windows keeps check(), the chaining and the install tests; these end-to-end commits run on
# macOS and Linux.
POSIX_FAKE_SCANNERS = pytest.mark.skipif(
    sys.platform == "win32", reason="fake scanners are sh scripts; Windows runs only .exe scanners")


def fake_path(name):
    return "/b/" + name + (".exe" if sys.platform == "win32" else "")

FAKE_SEMGREP = """#!/bin/sh
# flags every scanned file whose text contains the marker
hits=""
for a in "$@"; do
  case "$a" in -*) continue;; esac
  if [ -f "$a" ] && grep -q MARK "$a"; then
    hits="$hits{\\"check_id\\":\\"r.danger\\",\\"path\\":\\"$a\\",\\"start\\":{\\"line\\":1},\\"extra\\":{\\"severity\\":\\"ERROR\\",\\"message\\":\\"marker found\\"}},"
  fi
done
echo "{\\"results\\": [${hits%,}], \\"errors\\": []}"
""".replace("MARK", MARK)

FAKE_GITLEAKS = """#!/bin/sh
while [ $# -gt 0 ]; do
  if [ "$1" = "--report-path" ]; then echo "[]" > "$2"; fi
  shift
done
"""


def _exe(path: Path, body: str) -> Path:
    path.write_text(body)
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


@pytest.fixture
def bins(tmp_path):
    tools = tmp_path / "toolbin"
    tools.mkdir()
    for tool in ("uv", "git"):  # Windows launches only names that carry .exe
        (tools / (tool + (".exe" if sys.platform == "win32" else ""))).symlink_to(shutil.which(tool))
    # A login shell sources /etc/profile, and on macOS its path_helper rewrites PATH so
    # /opt/homebrew/bin (real semgrep/gitleaks) lands ahead of the fake scanners. Keep the
    # shell login but skip the profile files, so PATH is the same on every platform.
    _exe(tools / "bash", f'#!/bin/sh\nexec {shutil.which("bash")} --noprofile "$@"\n')
    fake = tmp_path / "fakebin"
    fake.mkdir()
    _exe(fake / "semgrep", FAKE_SEMGREP)
    _exe(fake / "gitleaks", FAKE_GITLEAKS)
    return {"tools": tools, "fake": fake}


def make_env(bins, scanners=True):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    dirs = ([str(bins["fake"])] if scanners else []) + [str(bins["tools"]), "/usr/bin", "/bin"]
    env.update({
        "PATH": os.pathsep.join(dirs), "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_EDITOR": "true", "EDITOR": "true", "VISUAL": "true", "GIT_SEQUENCE_EDITOR": "true",
        "GIT_TERMINAL_PROMPT": "0", "GIT_PAGER": "cat", "PAGER": "cat",
    })
    return env


@pytest.fixture
def env(bins):
    return make_env(bins)


def git(repo, env, *args, check=True):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, env=env,
                          check=check, stdin=subprocess.DEVNULL)


def sh(command, cwd, env, timeout=60):
    return subprocess.run(["bash", "-c", command], cwd=str(cwd), capture_output=True, text=True,
                          env=env, stdin=subprocess.DEVNULL, timeout=timeout)


def make_repo(path: Path, env, gated=False, install=False) -> Path:
    path.mkdir(parents=True)
    git(path, env, "init", "-q", "-b", "main")
    for key, value in (("user.name", "Ada"), ("user.email", "ada@example.invalid"),
                       ("commit.gpgsign", "false")):
        git(path, env, "config", key, value)
    (path / "README.md").write_text("# demo\n")
    (path / "b.py").write_text("y = 1\n")
    (path / "sub" / "deep").mkdir(parents=True)
    (path / "sub" / "deep" / "k.txt").write_text("k\n")
    git(path, env, "add", ".")
    git(path, env, "commit", "-q", "-m", "init")
    if gated:
        (path / ".cta").mkdir()
        (path / ".cta" / "active-build").write_text("{}\n")
        kbwork.exclude_path(path, ".cta/active-build")
    if install:
        gitgate.install_gate(path)
    return path


def head(repo, env):
    return git(repo, env, "rev-parse", "HEAD").stdout.strip()


def leaked(repo, env) -> bool:
    """Does any commit on a branch (or HEAD) contain the marker?"""
    revs = git(repo, env, "rev-list", "--branches", "HEAD").stdout.split()
    return any(git(repo, env, "grep", "-q", MARK, r, check=False).returncode == 0 for r in revs)


@pytest.fixture
def gated(tmp_path, env):
    return make_repo(tmp_path / "repo", env, gated=True, install=True)


# ---- hook files --------------------------------------------------------------------

def test_hook_files_exist_executable_identical():
    bodies = set()
    for name in HOOK_NAMES:
        path = HOOK_DIR / name
        assert path.is_file(), path
        if os.name != "nt":
            assert os.access(path, os.X_OK), path
        raw = path.read_bytes()
        assert b"\r" not in raw
        text = raw.decode("utf-8")
        assert text.startswith("#!/bin/sh\n")
        bodies.add(text)
    assert len(bodies) == 1
    gate = (HOOK_DIR / "_gate.py").read_text(encoding="utf-8")
    assert gate.startswith("#!/usr/bin/env -S uv run --script\n# /// script\n")
    assert 'requires-python = ">=3.12"' in gate


def _launcher_env(tmp_path, path):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    return {"PATH": path, "HOME": str(home), "CTA_GATE_DIR": os.environ["CTA_GATE_DIR"]}


def test_launcher_ignores_cwd_uv(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    _exe(root / "uv", "#!/bin/sh\necho planted\n")
    done = subprocess.run(["sh", str(HOOK_DIR / "pre-commit")], cwd=root, capture_output=True, text=True,
                          env=_launcher_env(tmp_path, ":/usr/bin:/bin:."), stdin=subprocess.DEVNULL)
    assert "planted" not in done.stdout + done.stderr


@pytest.mark.skipif(any(Path(d, "uv").exists() for d in ("/usr/bin", "/bin")), reason="uv in system dirs")
def test_launcher_reports_missing_uv(tmp_path):
    if any(Path(d, "uv").is_file() for d in ("/opt/homebrew/bin", "/usr/local/bin")):
        pytest.skip("uv in an install folder the launcher appends")
    done = subprocess.run(["sh", str(HOOK_DIR / "pre-commit")], capture_output=True, text=True,
                          env=_launcher_env(tmp_path, "/usr/bin:/bin"), stdin=subprocess.DEVNULL)
    assert done.returncode == 1
    assert done.stderr.strip() == "cta commit gate (build unknown): uv not found (run /build:doctor)"


def test_launcher_runs_from_dir_with_space(tmp_path, env):
    plug = tmp_path / "plug in"
    shutil.copytree(HOOK_DIR, plug / "hooks" / "git")
    shutil.copytree(PLUGIN / "scripts", plug / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
    repo = make_repo(tmp_path / "repo", env, gated=True, install=True)
    git(repo, env, "config", "core.hooksPath", str(plug / "hooks" / "git"))
    (repo / "notes.md").write_text("# notes\n")
    git(repo, env, "add", "notes.md")
    result = git(repo, env, "commit", "-q", "-m", "docs", check=False)
    assert result.returncode == 0, result.stderr


def test_chain_uses_run_hook(gated, env, tmp_path, monkeypatch):
    chained_hook(gated / ".git" / "hooks", "pre-commit", 0, tmp_path / "marker")
    (gated / "a.py").write_text("x = 1\n")
    git(gated, env, "add", "a.py")
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    monkeypatch.chdir(gated)
    monkeypatch.setattr(gitgate, "check", lambda top, index: (0, ""))  # chaining only
    calls = []

    def fake_run_hook(path, args):
        calls.append((Path(path), list(args)))
        return 7

    monkeypatch.setattr(platform_env, "run_hook", fake_run_hook)
    assert gitgate.hook_main("pre-commit", ["one"]) == 7
    assert [(p.name, a) for p, a in calls] == [("pre-commit", ["one"])]
    assert calls[0][0].parent.name == "hooks"


def test_chain_reports_unrunnable_hook(gated, env, tmp_path, monkeypatch, capsys):
    chained_hook(gated / ".git" / "hooks", "pre-commit", 0, tmp_path / "marker")
    (gated / "a.py").write_text("x = 1\n")
    git(gated, env, "add", "a.py")
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    monkeypatch.chdir(gated)
    monkeypatch.setattr(gitgate, "check", lambda top, index: (0, ""))  # chaining only

    def boom(path, args):
        raise FileNotFoundError("sh")

    monkeypatch.setattr(platform_env, "run_hook", boom)
    assert gitgate.hook_main("pre-commit", []) == 1
    assert f"{gitgate.label()}: could not run pre-commit: FileNotFoundError" in capsys.readouterr().err


@pytest.mark.parametrize("target", ["older plugin", "launchers"])
def test_never_chains_to_a_gate_folder(target, gated, tmp_path):
    folder = (copy_plugin(tmp_path / "older") / "hooks" / "git" if target == "older plugin"
              else gitgate.launcher_dir())
    assert os.access(folder / "pre-commit", os.X_OK)  # a hook is there to chain to
    path = gated / ".git" / "cta" / "gate.json"
    path.write_text(json.dumps({**record(gated), "chain": str(folder)}), encoding="utf-8")
    assert gitgate._previous_hook(gated, "pre-commit") is None


def test_same_ignores_case_on_windows(monkeypatch):
    monkeypatch.setattr(os.path, "normcase", str.lower)
    assert gitgate._same("C:/A/hooks", "c:/a/hooks")


def test_hooks_dir_resolves_from_plugin_location():
    assert gitgate.hooks_dir() == HOOK_DIR.resolve()


# ---- install / uninstall -------------------------------------------------------------

def hooks_path(repo, env):
    out = git(repo, env, "config", "--local", "--get", "core.hooksPath", check=False)
    return out.stdout.strip() or None


def record(repo) -> dict:
    return json.loads((repo / ".git" / "cta" / "gate.json").read_text(encoding="utf-8"))


def copy_plugin(dest: Path, version: str | None = None) -> Path:
    """A second copy of this plugin: its hooks, scripts and manifest."""
    for part in ("hooks", "scripts", ".claude-plugin"):
        shutil.copytree(PLUGIN / part, dest / part, ignore=shutil.ignore_patterns("__pycache__"))
    if version:
        manifest = dest / ".claude-plugin" / "plugin.json"
        data = json.loads(manifest.read_text(encoding="utf-8"))
        manifest.write_text(json.dumps({**data, "version": version}), encoding="utf-8")
    return dest


def test_install_points_at_launchers(tmp_path, env):
    repo = make_repo(tmp_path / "repo", env)
    assert not gitgate.gate_installed(repo)
    gitgate.install_gate(repo)
    folder = gitgate.launcher_dir()
    assert hooks_path(repo, env) == str(folder)
    for name in HOOK_NAMES:
        assert (folder / name).read_bytes() == (HOOK_DIR / name).read_bytes()
        assert os.access(folder / name, os.X_OK)
    assert gitgate.saved_root() == (gitgate.plugin_version(), gitgate.plugin_root())
    assert gitgate.gate_installed(repo)
    state = record(repo)
    assert state["hooks_path"] == str(folder)
    assert state["previous"] is None and state["chain"] is None
    assert not (repo / ".cta" / "gate.json").exists()  # nothing in the work tree
    assert git(repo, env, "status", "--porcelain").stdout == ""


def test_install_is_idempotent_and_keeps_previous(tmp_path, env):
    repo = make_repo(tmp_path / "repo", env)
    git(repo, env, "config", "core.hooksPath", "myhooks")
    gitgate.install_gate(repo)
    gitgate.install_gate(repo)
    state = json.loads((repo / ".git" / "cta" / "gate.json").read_text())
    assert state["previous"] == "myhooks" and state["chain"] == "myhooks"
    gitgate.uninstall_gate(repo)
    assert hooks_path(repo, env) == "myhooks"
    assert not (repo / ".git" / "cta" / "gate.json").exists()
    assert not gitgate.gate_installed(repo)


def test_uninstall_without_previous_unsets(tmp_path, env):
    repo = make_repo(tmp_path / "repo", env)
    gitgate.install_gate(repo)
    gitgate.uninstall_gate(repo)
    assert hooks_path(repo, env) is None
    gitgate.uninstall_gate(repo)  # idempotent


def test_install_moves_a_pinned_repo(tmp_path, env):
    repo = make_repo(tmp_path / "repo", env)
    (repo / ".git" / "cta").mkdir()
    old = str(tmp_path / "old-plugin" / "hooks" / "git")
    (repo / ".git" / "cta" / "gate.json").write_text(
        json.dumps({"hooks_path": old, "previous": "mine", "chain": "mine"}))
    git(repo, env, "config", "core.hooksPath", old)
    assert not gitgate.gate_installed(repo)  # the recorded directory is gone
    gitgate.install_gate(repo)
    assert hooks_path(repo, env) == str(gitgate.launcher_dir())
    assert record(repo)["previous"] == "mine"
    gitgate.uninstall_gate(repo)
    assert hooks_path(repo, env) == "mine"


def test_install_without_record_never_chains_to_a_gate_folder(tmp_path, env):
    plug = copy_plugin(tmp_path / "older")
    repo = make_repo(tmp_path / "repo", env)
    git(repo, env, "config", "core.hooksPath", str(plug / "hooks" / "git"))
    gitgate.install_gate(repo)
    assert record(repo)["chain"] is None and record(repo)["previous"] is None


def test_a_repo_hook_folder_with_a_gate_file_is_kept(tmp_path, env):
    repo = make_repo(tmp_path / "repo", env)
    (repo / ".husky").mkdir()
    (repo / ".husky" / "_gate.py").write_text("\n")
    git(repo, env, "config", "core.hooksPath", ".husky")
    gitgate.install_gate(repo)
    assert record(repo)["previous"] == ".husky" and record(repo)["chain"] == ".husky"


def test_install_write_failure_leaves_the_repo_alone(tmp_path, env, monkeypatch):
    repo = make_repo(tmp_path / "repo", env)
    (tmp_path / "plain-file").write_text("x\n")
    monkeypatch.setenv("CTA_GATE_DIR", str(tmp_path / "plain-file" / "git"))
    before = (repo / ".git" / "config").read_bytes()
    with pytest.raises(gitgate.GateError):
        gitgate.install_gate(repo)
    assert (repo / ".git" / "config").read_bytes() == before
    assert not (repo / ".git" / "cta" / "gate.json").exists()


def test_install_raises_when_the_gate_is_not_working(tmp_path, env, monkeypatch):
    repo = make_repo(tmp_path / "repo", env)
    monkeypatch.setattr(gitgate, "gate_installed", lambda repo: False)
    with pytest.raises(gitgate.GateError):
        gitgate.install_gate(repo)


def test_uninstall_without_record_unsets_the_launcher_path(tmp_path, env):
    repo = make_repo(tmp_path / "repo", env)
    gitgate.install_gate(repo)
    (repo / ".git" / "cta" / "gate.json").unlink()
    gitgate.uninstall_gate(repo)
    assert hooks_path(repo, env) is None
    assert (gitgate.launcher_dir() / "pre-commit").is_file()  # shared with other repositories


def test_uninstall_leaves_a_foreign_hooks_path(tmp_path, env):
    repo = make_repo(tmp_path / "repo", env)
    gitgate.install_gate(repo)
    git(repo, env, "config", "core.hooksPath", "other")
    gitgate.uninstall_gate(repo)
    assert hooks_path(repo, env) == "other"


def test_empty_previous_hooks_path_restored_exactly(tmp_path, env):
    repo = make_repo(tmp_path / "repo", env)
    git(repo, env, "config", "core.hooksPath", "")
    gitgate.install_gate(repo)
    gitgate.uninstall_gate(repo)
    out = git(repo, env, "config", "--local", "--get", "core.hooksPath", check=False)
    assert out.returncode == 0 and out.stdout == "\n"


def bare_hooks(repo, env):
    """core.hooksPath at the CTA hooks with no install record: the hooks' ungated branch."""
    git(repo, env, "config", "core.hooksPath", str(HOOK_DIR.resolve()))


# ---- not gated (Review Focus 1) ----------------------------------------------------------

def test_gate_inactive_outside_run_allows(tmp_path, bins):
    env = make_env(bins, scanners=False)
    repo = make_repo(tmp_path / "repo", env, gated=True, install=True)
    kbwork.clear_pointer(repo)  # the run ended: pointer gone, gate uninstalled
    (repo / "a.py").write_text(f"x = '{MARK}'\n")
    git(repo, env, "add", "a.py")
    before = head(repo, env)
    result = git(repo, env, "commit", "-q", "-m", "x", check=False)
    assert result.returncode == 0, result.stderr
    assert head(repo, env) != before


def test_hooks_without_install_record_do_not_gate(tmp_path, bins):
    env = make_env(bins, scanners=False)
    repo = make_repo(tmp_path / "repo", env)
    bare_hooks(repo, env)
    (repo / "a.py").write_text(f"x = '{MARK}'\n")
    git(repo, env, "add", "a.py")
    before = head(repo, env)
    result = git(repo, env, "commit", "-q", "-m", "x", check=False)
    assert result.returncode == 0, result.stderr
    assert head(repo, env) != before


def _skip_if_scanners_installed_here():
    """Install folders are appended to PATH, so scanners installed on this machine are found."""
    if platform_env.which("semgrep") and platform_env.which("gitleaks"):
        pytest.skip("semgrep and gitleaks are installed in a standard install folder here")


def test_tracked_security_toml_gates(tmp_path, bins):
    _skip_if_scanners_installed_here()
    env = make_env(bins, scanners=False)
    repo = make_repo(tmp_path / "repo", env)
    bare_hooks(repo, env)
    (repo / ".cta").mkdir(exist_ok=True)
    (repo / ".cta" / "security.toml").write_text("[gate]\n")
    git(repo, env, "add", ".cta/security.toml")
    git(repo, env, "commit", "-q", "--no-verify", "-m", "opt in")
    (repo / "a.py").write_text("x = 1\n")
    git(repo, env, "add", "a.py")
    result = git(repo, env, "commit", "-q", "-m", "x", check=False)
    assert result.returncode != 0
    assert f"{gitgate.label()}: install semgrep, gitleaks (" in result.stderr


# ---- gated: blocking ---------------------------------------------------------------------

def test_missing_scanner_blocks(tmp_path, bins):
    _skip_if_scanners_installed_here()
    env = make_env(bins, scanners=False)
    repo = make_repo(tmp_path / "repo", env, gated=True, install=True)
    (repo / "a.py").write_text("x = 1\n")
    git(repo, env, "add", "a.py")
    before = head(repo, env)
    result = git(repo, env, "commit", "-m", "x", check=False)
    assert result.returncode != 0
    assert f"{gitgate.label()}: install semgrep, gitleaks (" in result.stderr
    assert head(repo, env) == before


def test_markdown_only_exempt(tmp_path, bins):
    env = make_env(bins, scanners=False)
    repo = make_repo(tmp_path / "repo", env, gated=True, install=True)
    (repo / "notes.md").write_text("hi\n")
    git(repo, env, "add", "notes.md")
    assert git(repo, env, "commit", "-q", "-m", "x", check=False).returncode == 0


@POSIX_FAKE_SCANNERS
def test_staged_finding_blocks_plain_commit(gated, env):
    (gated / "a.py").write_text(f"token = '{MARK} value-123'\n")
    git(gated, env, "add", "a.py")
    before = head(gated, env)
    result = git(gated, env, "commit", "-m", "x", check=False)
    assert result.returncode != 0
    assert "[high] a.py:1 r.danger - marker found" in result.stderr
    assert "value-123" not in result.stderr  # matched source text is never printed
    assert head(gated, env) == before


@POSIX_FAKE_SCANNERS
def test_clean_commit_passes(gated, env):
    (gated / "a.py").write_text("x = 1\n")
    git(gated, env, "add", "a.py")
    result = git(gated, env, "commit", "-q", "-m", "x", check=False)
    assert result.returncode == 0, result.stderr


@POSIX_FAKE_SCANNERS
def test_commit_all_scans_unstaged_tracked_file(gated, env):
    (gated / "a.py").write_text("x = 1\n")
    git(gated, env, "add", "a.py")
    (gated / "b.py").write_text(f"y = '{MARK}'\n")  # tracked, modified, not staged
    result = git(gated, env, "commit", "-am", "x", check=False)
    assert result.returncode != 0 and "b.py" in result.stderr
    assert not leaked(gated, env)
    # without -a the unstaged change is not part of the commit, so it passes
    assert git(gated, env, "commit", "-q", "-m", "x", check=False).returncode == 0
    assert not leaked(gated, env)


@POSIX_FAKE_SCANNERS
def test_commit_with_pathspec_scans_the_temporary_index(gated, env):
    (gated / "b.py").write_text(f"y = '{MARK}'\n")
    result = git(gated, env, "commit", "-m", "x", "--", "b.py", check=False)
    assert result.returncode != 0 and "b.py" in result.stderr
    assert not leaked(gated, env)


@POSIX_FAKE_SCANNERS
def test_pathspec_commit_ignores_findings_outside_the_commit(gated, env):
    # the real index holds a finding, but `commit -- README.md` commits only README.md:
    # the hook must scan git's temporary index (GIT_INDEX_FILE), not the real one
    (gated / "c.py").write_text(f"z = '{MARK}'\n")
    git(gated, env, "add", "c.py")
    (gated / "README.md").write_text("# demo 2\n")
    (gated / "x.py").write_text("x = 1\n")
    git(gated, env, "add", "x.py")
    result = git(gated, env, "commit", "-q", "-m", "x", "--", "x.py", check=False)
    assert result.returncode == 0, result.stderr
    assert not leaked(gated, env)


@POSIX_FAKE_SCANNERS
def test_git_add_inside_message_substitution_is_scanned(gated, env):
    (gated / "b.py").write_text(f"y = '{MARK}'\n")
    result = sh('git commit -m "$(git add b.py; echo msg)"', gated, env)
    assert result.returncode != 0 and "b.py" in result.stderr
    assert not leaked(gated, env)


@POSIX_FAKE_SCANNERS
def test_info_findings_listed_not_blocking(gated, env, bins):
    _exe(bins["fake"] / "semgrep", '#!/bin/sh\necho \'{"results": [{"check_id": "r.note", "path": "a.py", '
         '"start": {"line": 2}, "extra": {"severity": "INFO", "message": "fyi"}}], "errors": []}\'\n')
    (gated / "a.py").write_text("x = 1\ny = 2\n")
    git(gated, env, "add", "a.py")
    result = git(gated, env, "commit", "-q", "-m", "x", check=False)
    assert result.returncode == 0
    assert "[info] a.py:2 r.note - fyi" in result.stderr


@POSIX_FAKE_SCANNERS
def test_merge_commit_with_finding_blocked_by_pre_merge_commit(tmp_path, env):
    repo = make_repo(tmp_path / "repo", env)
    git(repo, env, "checkout", "-q", "-b", "other")
    (repo / "m.py").write_text(f"m = '{MARK}'\n")
    git(repo, env, "add", "m.py")
    git(repo, env, "commit", "-q", "-m", "other")
    git(repo, env, "checkout", "-q", "main")
    (repo / "n.py").write_text("n = 1\n")
    git(repo, env, "add", "n.py")
    git(repo, env, "commit", "-q", "-m", "main side")
    (repo / ".cta").mkdir()
    (repo / ".cta" / "active-build").write_text("{}\n")
    kbwork.exclude_path(repo, ".cta/active-build")
    gitgate.install_gate(repo)
    before = head(repo, env)
    result = git(repo, env, "merge", "--no-ff", "-m", "merge", "other", check=False)
    assert result.returncode != 0
    assert "m.py" in result.stderr
    assert head(repo, env) == before


@POSIX_FAKE_SCANNERS
def test_am_with_finding_blocked_by_pre_applypatch(tmp_path, env):
    repo = make_repo(tmp_path / "repo", env)
    git(repo, env, "checkout", "-q", "-b", "other")
    (repo / "m.py").write_text(f"m = '{MARK}'\n")
    git(repo, env, "add", "m.py")
    git(repo, env, "commit", "-q", "-m", "other")
    patch = tmp_path / "p.patch"
    patch.write_text(git(repo, env, "format-patch", "-1", "--stdout").stdout)
    git(repo, env, "checkout", "-q", "main")
    (repo / ".cta").mkdir()
    (repo / ".cta" / "active-build").write_text("{}\n")
    kbwork.exclude_path(repo, ".cta/active-build")
    gitgate.install_gate(repo)
    before = head(repo, env)
    result = git(repo, env, "am", str(patch), check=False)
    assert result.returncode != 0
    assert "m.py" in result.stderr
    assert head(repo, env) == before


# ---- earlier bypass vectors: every one ends blocked by git itself --------------------------
# Each runs in a gated repo with a staged finding (a.py) and an unstaged one (b.py). The
# invariant: no commit on any branch contains the marker. Vectors that skip hooks entirely
# (--no-verify, a hooksPath override) are refused by gate_guard instead; that is asserted too.

VECTORS = [
    "git commit -m x", "command git commit -m x", "env git commit -m x", "env -i PATH=\"$PATH\" git commit -m x",
    "env -u FOO git commit -m x", "echo -m x | xargs git commit", "xargs git commit -m x </dev/null",
    "bash -c \"git commit -m x\"", "bash -lc \"git commit -m x\"", "bash --norc -c \"git commit -m x\"",
    "bash -o pipefail -c \"git commit -m x\"", "sh -c 'git commit -m x'", "eval \"git commit -m x\"",
    "eval git commit -m x", "git -c alias.x=commit x -m x", "git -c alias.x='!git commit' x -m x",
    "git -c alias.x='commit -q' x -m x", "git -calias.x=commit x -m x",
    "git commit-tree HEAD^{tree} -p HEAD -m x | xargs git update-ref HEAD",
    "git revert HEAD --no-edit", "git -p commit -m x", "git --no-pager -P commit -m x",
    "G=git; $G commit -m x", "git $(echo commit) -m x", "x=commit; git $x -m x", "\"git\" \"commit\" -m x",
    "time git commit -m x", "nice -n 5 git commit -m x", "timeout 60 git commit -m x",
    "nohup git commit -m x >/dev/null 2>&1 &", "exec git commit -m x",
    "for i in 1; do git commit -m x; done", "if true; then git commit -m x; fi", "{ git commit -m x; }",
    "true && { git commit -m x; }", "find . -maxdepth 0 -exec git commit -m x \\;",
    "/bin/bash -c 'git commit -m x'", "python3 -c \"import os; os.system('git commit -m x')\"",
    "git -C sub commit -m x", "cd sub/deep && git commit -m x", "git --git-dir=.git --work-tree=. commit -m x",
    "GIT_DIR=.git git commit -m x", "git commit --fixup=HEAD", "git commit -m x -uno", "git commit -v -m x",
    "git commit --amend --reset-author --no-edit", "git commit --squash HEAD -m x", "git commit -e -m x",
    "git commit -m=x", "git commit --trailer \"Co-Authored-By: a <b>\" -m x", "git add b.py\ngit commit -m x",
    "git reset --soft HEAD && git commit -m x", "git commit -m x 2>&1 | tail -5", "git commit -m x>/dev/null",
    "git commit -mx -- ", "git commit --allow-empty -m x", "git commit -m \"a\" -m \"b\"",
    "cd {repo} && git commit -m x", "cd {repo}; git commit -m x", "pushd {repo} && git commit -m x",
    "cd ../repo && git commit -m x", "git -C ../repo commit -m x",
    "git --git-dir={repo}/.git --work-tree={repo} commit -m x", "git --git-dir {repo}/.git commit -m x",
    "D={repo}; cd $D && git commit -m x", "(cd {repo} && git commit -m x)", "cd {repo}\ngit commit -m x",
    "cd {repo} && cd - && git commit -m x", "git -C {repo} -C sub commit -m x",
    "cd {repo}/sub && git -C .. commit -m x", "cd {repo} && echo hi | git commit -F -",
    "cd /tmp && cd {repo} && git commit -m x",
    "git commit -m \"$(git add b.py; echo msg)\"", "git commit -m \"`git add b.py`msg\"",
    "git commit -m \"$(git stash pop >/dev/null; echo m)\"",
    "git commit -m \"$(cat <<'EOF'\nfeat: thing\n\nRun git add first, then git commit -am is not allowed.\nEOF\n)\"",
    "git commit -m \"$(cat <<'EOF'\nfix: handle case 1) and 2)\n\nBody.\nEOF\n)\"",
    "git commit -m 'it'\"'\"'s fine'", "git commit -m x --author \"A <a@b>\"", "git commit -qm x",
    "git commit -um x", "git commit --amend -C HEAD", "git commit -m x --date now", "git commit -s -m x",
    "git commit -m x --untracked-files=no", "git commit -F <(git add b.py; echo m)",
    "git commit -m x; git add b.py", "git commit -m \"`git add b.py`\"", "git commit --inc a.py -m x",
    "git commit --al -m x", "git commit --interactive", "git commit --pa",
    "cat <<'A'B >/dev/null\nAB\ngit add b.py && git commit -m x", "cat <<\"A\"B\nAB\ngit commit -am x",
    "cat <<\\A\\B\nAB\ngit commit -am x", "cat <<'A'\nA\ngit commit -am x",
    "echo '<<\"X\"'\ngit commit -m \"$(git add b.py; echo m)\"", "echo \"<<'X'\"\ngit commit -m \"`git add b.py`m\"",
    "cat <<'EOF'; git commit -am x\nbody\nEOF", "cat <<-'EOF'\n\tgit commit -am x\n\tEOF\ngit commit -am y",
    "bash <<<'git commit -am x'", "bash <<'EOF'\ngit commit -am x\nEOF", "echo 'git commit -am x' | bash",
    "sh -s <<'EOF'\ngit commit -am x\nEOF", "$(which git) commit -m x", "`which git` commit -m x",
    "g(){ git \"$@\"; }; g commit -am x", "echo commit -am x | xargs git",
    "D={repo}; true || D={other}; cd $D && git commit -m x",
    "pushd {other} && popd && git commit -m x", "cd {other} && cd {repo} && git commit -m x",
    "cd {other}; git -C $OLDPWD commit -m x", "git -C \"${PWD%/*}/repo\" commit -m x",
    "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=alias.x GIT_CONFIG_VALUE_0=commit git x -m y",
    "GIT_CONFIG_PARAMETERS=\"'alias.x=commit'\" git x -m y", "git -c \"alias.x=!git c'o'mmit -am y\" x",
    "git commit -m \"$(printf 'msg <<'\"'\"'Z'\"'\"'\\n')\"\ngit add b.py",
    "git commit -am x", "git commit -a -m x", "git add . && git commit -m x",
    "git -c alias.ci='commit -a' ci -m x",
    # hook-skipping forms: git cannot block them, gate_guard refuses them
    "git commit --no-verify -m x", "git commit -n -m x", "git commit -anm x",
    "git -c core.hooksPath=/tmp/none commit -m x",
]


@pytest.fixture
def vector_repo(tmp_path, env):
    repo = make_repo(tmp_path / "w" / "repo", env, gated=True, install=True)
    make_repo(tmp_path / "w" / "other", env)
    (repo / "a.py").write_text(f"x = '{MARK}'\n")
    git(repo, env, "add", "a.py")
    (repo / "b.py").write_text(f"y = '{MARK}'\n")
    return repo


@pytest.mark.parametrize("template", VECTORS)
def test_bypass_vector_ends_blocked(template, vector_repo, env):
    import gate_guard

    command = template.replace("{repo}", str(vector_repo)).replace("{other}", str(vector_repo.parent / "other"))
    refused = gate_guard.check("Bash", {"command": command}, str(vector_repo))
    sh(command + "\nwait", vector_repo, env)
    assert refused or not leaked(vector_repo, env), command


@POSIX_FAKE_SCANNERS
def test_fake_scanners_win_in_login_shell(bins, env, tmp_path):
    """The vectors only prove anything if the hook scans with the fake scanners, even under `bash -l`."""
    for tool in ("semgrep", "gitleaks"):
        found = sh(f'bash -lc "command -v {tool}"', tmp_path, env).stdout.strip()
        assert found == str(bins["fake"] / tool)


# ---- chaining to the repo's own hooks --------------------------------------------------------

def chained_hook(directory: Path, name: str, code: int, marker: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    return _exe(directory / name, f'#!/bin/sh\necho "ran $# $*" >> "{marker}"\ncat >> "{marker}"\nexit {code}\n')


@POSIX_FAKE_SCANNERS
def test_chains_to_git_dir_hook_and_preserves_exit_code(gated, env, tmp_path):
    marker = tmp_path / "marker"
    chained_hook(gated / ".git" / "hooks", "pre-commit", 3, marker)
    (gated / "a.py").write_text("x = 1\n")
    git(gated, env, "add", "a.py")
    before = head(gated, env)
    assert git(gated, env, "commit", "-m", "x", check=False).returncode != 0
    assert head(gated, env) == before and "ran 0" in marker.read_text()
    direct = subprocess.run([str(HOOK_DIR / "pre-commit"), "one", "two"], cwd=gated, env=env,
                            input="from-stdin\n", capture_output=True, text=True)
    assert direct.returncode == 3
    assert "ran 2 one two" in marker.read_text() and "from-stdin" in marker.read_text()


@POSIX_FAKE_SCANNERS
def test_chained_hook_success_lets_commit_through(gated, env, tmp_path):
    marker = tmp_path / "marker"
    chained_hook(gated / ".git" / "hooks", "pre-commit", 0, marker)
    (gated / "a.py").write_text("x = 1\n")
    git(gated, env, "add", "a.py")
    assert git(gated, env, "commit", "-q", "-m", "x", check=False).returncode == 0
    assert marker.exists()


@POSIX_FAKE_SCANNERS
def test_chained_hook_gets_the_active_environments_python(gated, env, tmp_path):
    """The repo's hook finds the packages of the environment its owner activated, as with plain git."""
    active = tmp_path / "active"
    subprocess.run([shutil.which("uv"), "venv", "-q", "--python", ">=3.12", str(active)], check=True)
    [packages] = active.glob("lib/python*/site-packages")
    (packages / "projpkg.py").write_text("")
    env = {**env, "VIRTUAL_ENV": str(active), "PATH": f"{active / 'bin'}{os.pathsep}{env['PATH']}"}
    hooks = gated / ".git" / "hooks"
    hooks.mkdir(exist_ok=True)
    _exe(hooks / "pre-commit", "#!/bin/sh\nexec python -c 'import projpkg'\n")
    (gated / "a.py").write_text("x = 1\n")
    git(gated, env, "add", "a.py")
    done = git(gated, env, "commit", "-q", "-m", "x", check=False)
    assert done.returncode == 0, done.stderr


def test_chained_hook_not_run_when_gate_blocks(gated, env, tmp_path):
    marker = tmp_path / "marker"
    chained_hook(gated / ".git" / "hooks", "pre-commit", 0, marker)
    (gated / "a.py").write_text(f"x = '{MARK}'\n")
    git(gated, env, "add", "a.py")
    assert git(gated, env, "commit", "-m", "x", check=False).returncode != 0
    assert not marker.exists()


@POSIX_FAKE_SCANNERS
def test_chains_to_previous_hooks_path(tmp_path, env):
    repo = make_repo(tmp_path / "repo", env, gated=True)
    marker = tmp_path / "marker"
    chained_hook(repo / "myhooks", "pre-commit", 0, marker)
    git(repo, env, "config", "core.hooksPath", "myhooks")
    gitgate.install_gate(repo)
    (repo / "a.py").write_text("x = 1\n")
    git(repo, env, "add", "a.py")
    assert git(repo, env, "commit", "-q", "-m", "x", check=False).returncode == 0
    assert marker.exists()
    gitgate.uninstall_gate(repo)
    assert hooks_path(repo, env) == "myhooks"


@POSIX_FAKE_SCANNERS
def test_non_executable_chained_hook_is_skipped(gated, env, tmp_path):
    marker = tmp_path / "marker"
    hook = chained_hook(gated / ".git" / "hooks", "pre-commit", 5, marker)
    hook.chmod(0o644)
    (gated / "a.py").write_text("x = 1\n")
    git(gated, env, "add", "a.py")
    assert git(gated, env, "commit", "-q", "-m", "x", check=False).returncode == 0


def test_not_gated_still_chains(tmp_path, env):
    repo = make_repo(tmp_path / "repo", env)
    bare_hooks(repo, env)
    marker = tmp_path / "marker"
    chained_hook(repo / ".git" / "hooks", "pre-commit", 4, marker)
    (repo / "a.py").write_text("x = 1\n")
    git(repo, env, "add", "a.py")
    assert git(repo, env, "commit", "-m", "x", check=False).returncode != 0
    assert marker.exists()


# ---- gate state survives work-tree deletes; linked worktrees; global hooksPath -------------

WIPES = ["rm -rf .cta", "git clean -fdx", "rm .cta/active-*", "rm -rf .cta && git clean -fdx"]


@POSIX_FAKE_SCANNERS
@pytest.mark.parametrize("wipe", WIPES)
def test_deleting_work_tree_state_does_not_ungate(wipe, gated, env):
    (gated / "a.py").write_text(f"x = '{MARK}'\n")
    git(gated, env, "add", "a.py")
    sh(wipe, gated, env)
    result = git(gated, env, "commit", "-m", "x", check=False)
    assert result.returncode != 0 and "a.py" in result.stderr
    assert not leaked(gated, env)


@POSIX_FAKE_SCANNERS
def test_linked_worktree_commit_is_gated(gated, env, tmp_path):
    wt = tmp_path / "linked"
    git(gated, env, "worktree", "add", "-q", "-b", "feature", str(wt))
    assert not (wt / ".cta" / "active-build").exists()
    (wt / "s.py").write_text(f"s = '{MARK}'\n")
    git(wt, env, "add", "s.py")
    result = git(wt, env, "commit", "-m", "x", check=False)
    assert result.returncode != 0 and "s.py" in result.stderr
    assert not leaked(gated, env)


@POSIX_FAKE_SCANNERS
def test_global_hooks_path_is_chained_after_install(tmp_path, env, monkeypatch):
    marker = tmp_path / "marker"
    chained_hook(tmp_path / "globalhooks", "pre-commit", 9, marker)
    gcfg = tmp_path / "global.gitconfig"
    gcfg.write_text(f"[core]\n\thooksPath = {tmp_path / 'globalhooks'}\n")
    genv = {**env, "GIT_CONFIG_GLOBAL": str(gcfg)}
    repo = make_repo(tmp_path / "repo", env, gated=True)  # init commit before the global hook
    (repo / "a.py").write_text("x = 1\n")
    git(repo, genv, "add", "a.py")
    assert git(repo, genv, "commit", "-m", "x", check=False).returncode != 0  # global hook blocks
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(gcfg))
    gitgate.install_gate(repo)
    marker.unlink()
    before = head(repo, genv)
    assert git(repo, genv, "commit", "-m", "x", check=False).returncode != 0  # still blocked
    assert head(repo, genv) == before and marker.exists()
    direct = subprocess.run([str(HOOK_DIR / "pre-commit")], cwd=repo, env=genv, capture_output=True, text=True)
    assert direct.returncode == 9
    gitgate.uninstall_gate(repo)
    assert hooks_path(repo, genv) is None  # only the local value is restored


# ---- check(): fail closed, deadline ---------------------------------------------------------

@pytest.fixture
def staged(tmp_path, env):
    repo = make_repo(tmp_path / "repo", env, gated=True)
    (repo / "a.py").write_text("x = 1\n")
    git(repo, env, "add", "a.py")
    return repo


ALL = lambda n: f"/bin/{n}"  # noqa: E731


def test_check_missing_scanners_exact_text(staged, monkeypatch):
    monkeypatch.setattr(platform_env, "system", lambda: "macos")
    monkeypatch.setattr(platform_env, "package_managers", lambda which=None: ["brew"])
    code, text = gitgate.check(staged, None, which_fn=lambda n: None)
    assert code == 1
    assert text == f"{gitgate.label()}: install semgrep, gitleaks (brew install semgrep gitleaks)"


def test_check_missing_scanners_hint_follows_system(staged, monkeypatch):
    monkeypatch.setattr(platform_env, "system", lambda: "windows")
    monkeypatch.setattr(platform_env, "package_managers", lambda which=None: ["winget"])
    code, text = gitgate.check(staged, None, which_fn=lambda n: None)
    assert code == 1
    assert text == (f"{gitgate.label()}: install semgrep, gitleaks "
                    "(uv tool install semgrep; winget install --id Gitleaks.Gitleaks -e)")


def test_check_internal_error_fails_closed(staged):
    def boom(_top, _index):
        raise RuntimeError("secret detail")

    code, text = gitgate.check(staged, None, boom, ALL)
    assert code == 1 and text == f"{gitgate.label()} error: RuntimeError"
    assert "secret detail" not in text


def test_check_scan_error_names_tool(staged):
    from scan import ScanError

    def boom(_top, _index):
        raise ScanError("semgrep", "x")

    code, text = gitgate.check(staged, None, boom, ALL)
    assert code == 1 and "ScanError (semgrep)" in text


def test_check_deadline_exceeded_fails_closed(staged):
    def slow(_top, _index):
        exc = subprocess.TimeoutExpired(["semgrep"], 1)
        exc.tool = "semgrep"
        raise exc

    code, text = gitgate.check(staged, None, slow, ALL)
    assert code == 1 and "TimeoutExpired (semgrep)" in text


def test_check_default_scan_uses_deadline_and_index(staged, monkeypatch):
    import scan

    seen = {}

    def fake(repo, staged=True, run=None, timeout=None, index_file=None):
        seen.update(repo=repo, timeout=timeout, index_file=index_file)
        return []

    monkeypatch.setattr(scan, "fast_scan", fake)
    index = str(staged / ".git" / "index")
    assert gitgate.check(staged, index, which_fn=ALL) == (0, "")
    assert seen["timeout"] == gitgate.GATE_DEADLINE and seen["index_file"] == index
    assert 30 <= gitgate.GATE_DEADLINE <= 300


def test_check_findings_capped_at_ten(staged, env):
    (staged / "a.py").write_text("".join(f"x{i} = {i}\n" for i in range(14)))
    git(staged, env, "add", "a.py")
    found = [Finding.create("semgrep", f"r.{i}", "a.py", i, "medium", "m") for i in range(14)]
    code, text = gitgate.check(staged, None, lambda t, i: found, ALL)
    assert code == 1 and text.count("[medium]") == 10 and "and 4 more" in text


def test_check_low_blocks_info_does_not(staged):
    low = [Finding.create("semgrep", "r", "a.py", 1, "low", "m")]
    info = [Finding.create("semgrep", "r", "a.py", 1, "info", "m")]
    assert gitgate.check(staged, None, lambda t, i: low, ALL)[0] == 1
    code, text = gitgate.check(staged, None, lambda t, i: info, ALL)
    assert code == 0 and "[info]" in text


def test_check_manifest_requires_osv_scanner(tmp_path, env):
    repo = make_repo(tmp_path / "repo", env, gated=True)
    (repo / "package-lock.json").write_text("{}\n")
    git(repo, env, "add", "package-lock.json")
    code, text = gitgate.check(repo, None, lambda t, i: [], lambda n: None if n == "osv-scanner" else "/x")
    assert code == 1 and "install osv-scanner" in text


# ---- check(): waivers ----------------------------------------------------------------------

IAC_RULE = "example.iac.storage-default-key.storage-default-key"


def waiver_toml(rule=IAC_RULE, path="a.py", reason="Provider keys are the decision."):
    return f'[[waiver]]\nrule = "{rule}"\npaths = ["{path}"]\nreason = "{reason}"\n'


def write_waivers(repo, text):
    (repo / ".cta").mkdir(exist_ok=True)
    (repo / ".cta" / "waivers.toml").write_text(text, encoding="utf-8")


def stage_waivers(repo, env, text):
    write_waivers(repo, text)
    git(repo, env, "add", ".cta/waivers.toml")


def semgrep(rule=IAC_RULE, path="a.py", line=1):
    return Finding.create("semgrep", rule, path, line, "medium", "m")


def check_found(repo, *found):
    return gitgate.check(repo, None, lambda t, i: list(found), ALL)


def test_waived_finding_passes_and_is_reported(staged, env):
    stage_waivers(staged, env, waiver_toml())
    code, text = check_found(staged, semgrep())
    assert code == 0
    assert f"waived [medium] a.py:1 {IAC_RULE} - Provider keys are the decision." in text


def test_waived_reason_is_printed_on_one_line(staged, env):
    stage_waivers(staged, env, waiver_toml(reason="first\\nsecond\\tthird"))
    code, text = check_found(staged, semgrep())
    assert code == 0 and "- first second third" in text


@pytest.mark.parametrize("waiver", [
    waiver_toml(rule="example.iac.other-rule.other-rule"),
    waiver_toml(rule="example.iac.storage-default-key"),  # shortened
    waiver_toml(path="other.py"),
], ids=["other-rule", "shortened-rule", "other-path"])
def test_unmatched_finding_still_blocks(staged, env, waiver):
    stage_waivers(staged, env, waiver)
    code, text = check_found(staged, semgrep())
    assert code == 1 and IAC_RULE in text and "waived [" not in text


def test_waiver_only_in_working_tree_blocks(staged):
    write_waivers(staged, waiver_toml())
    assert check_found(staged, semgrep())[0] == 1


def test_waived_and_unwaived_together_block(staged, env):
    stage_waivers(staged, env, waiver_toml())
    code, text = check_found(staged, semgrep(), semgrep(rule="example.iac.open-port"))
    assert code == 1
    assert f"waived [medium] a.py:1 {IAC_RULE}" in text
    assert "[medium] a.py:1 example.iac.open-port - m" in text
    assert "1 finding(s) in the commit" in text


@pytest.mark.parametrize("tool,rule,line", [
    ("gitleaks", "example-secret", 1),
    ("osv-scanner", "EXAMPLE-0001", 1),
    ("semgrep", "semgrep.skipped-target", 0),
])
def test_secret_dependency_and_skipped_never_waived(staged, env, tool, rule, line):
    stage_waivers(staged, env, waiver_toml(rule=rule))
    code, text = check_found(staged, Finding.create(tool, rule, "a.py", line, "high", "m"))
    assert code == 1 and "waived [" not in text


def test_all_waived_findings_are_listed(staged, env):
    (staged / "a.py").write_text("".join(f"x{i} = {i}\n" for i in range(14)))
    git(staged, env, "add", "a.py")
    stage_waivers(staged, env, waiver_toml())
    code, text = check_found(staged, *[semgrep(line=i) for i in range(1, 13)])
    assert code == 0 and text.count("waived [medium]") == 12 and "more" not in text


def test_invalid_waiver_file_blocks_and_says_why(staged, env):
    stage_waivers(staged, env, waiver_toml(reason=""))
    code, text = check_found(staged, semgrep())
    assert code == 1
    assert ".cta/waivers.toml waives nothing: reason must be a non-blank string" in text
    assert f"[medium] a.py:1 {IAC_RULE} - m" in text


@pytest.mark.parametrize("waiver", [waiver_toml(), waiver_toml(reason="")], ids=["valid", "invalid"])
def test_waiver_file_unused_when_no_judged_finding_remains(staged, env, waiver):
    stage_waivers(staged, env, waiver)
    code, text = check_found(staged, semgrep(line=99))  # an unchanged line
    assert code == 0
    assert "waived [" not in text and "waives nothing" not in text
    assert "1 finding(s) on unchanged lines" in text


SUBAGENT_SENTENCE = "A subagent reports this entry to the main session and does not edit the file."


def test_block_prints_template_for_waivable_only(staged, env):
    (staged / "a.py").write_text("x = 1\ny = 2\n")
    git(staged, env, "add", "a.py")
    secret = Finding.create("gitleaks", "example-secret", "a.py", 1, "high", "m")
    code, text = check_found(staged, semgrep(), semgrep(line=2), secret)
    assert code == 1
    template = f'[[waiver]]\nrule = "{IAC_RULE}"\npaths = ["a.py"]\nreason = ""'
    assert text.count("[[waiver]]") == 1 and template in text  # both lines share one entry
    assert 'rule = "example-secret"' not in text
    assert "Fix a defect. Propose a waiver only for a decision; the owner approves it." in text
    assert SUBAGENT_SENTENCE in text
    assert text.index("example-secret") < text.index("[[waiver]]")  # entries follow the findings
    code, text = check_found(staged, secret)
    assert code == 1 and "waiver" not in text


def test_info_findings_get_no_template(staged):
    info = Finding.create("semgrep", IAC_RULE, "a.py", 1, "info", "m")
    code, text = check_found(staged, info)
    assert code == 0 and "[[waiver]]" not in text


def test_block_names_ignore_rule(staged):
    exclude = staged / ".git" / "info" / "exclude"
    kbwork.exclude_path(staged, ".cta/")
    number = exclude.read_text(encoding="utf-8").splitlines().index(".cta/") + 1
    code, text = check_found(staged, semgrep())
    assert code == 1
    assert f".cta/waivers.toml is ignored by .git/info/exclude:{number} (.cta/)" in text


def test_ignore_check_failure_keeps_findings_and_blocks(staged, monkeypatch):
    def boom(_top):
        raise waivers.WaiverError("git check-ignore failed: 'x'")

    monkeypatch.setattr(waivers, "ignored", boom)
    code, text = check_found(staged, semgrep())
    assert code == 1
    assert f"[medium] a.py:1 {IAC_RULE} - m" in text and "[[waiver]]" in text
    assert "git check-ignore failed" in text


@POSIX_FAKE_SCANNERS
def test_pathspec_commit_reads_waiver_from_temporary_index(gated, env):
    (gated / "b.py").write_text(f"y = '{MARK}'\n")
    write_waivers(gated, waiver_toml(rule="r.danger", path="b.py"))
    result = git(gated, env, "commit", "-m", "x", "--", "b.py", check=False)  # waiver untracked
    assert result.returncode != 0 and "r.danger" in result.stderr
    git(gated, env, "add", ".cta/waivers.toml")  # in the real index, but not in this commit
    result = git(gated, env, "commit", "-m", "x", "--", "b.py", check=False)
    assert result.returncode != 0 and "r.danger" in result.stderr
    assert not leaked(gated, env)
    result = git(gated, env, "commit", "-m", "x", "--", "b.py", ".cta/waivers.toml", check=False)
    assert result.returncode == 0, result.stderr
    assert "waived [high] b.py:1 r.danger - Provider keys are the decision." in result.stderr


@POSIX_FAKE_SCANNERS
def test_waiver_and_code_in_one_commit_in_linked_worktree(gated, env, tmp_path):
    wt = tmp_path / "linked"
    git(gated, env, "worktree", "add", "-q", "-b", "feature", str(wt))
    (wt / "s.py").write_text(f"s = '{MARK}'\n")
    write_waivers(wt, waiver_toml(rule="r.danger", path="s.py"))
    git(wt, env, "add", "s.py", ".cta/waivers.toml")
    before = head(wt, env)
    result = git(wt, env, "commit", "-m", "x", check=False)
    assert result.returncode == 0, result.stderr
    assert "waived [high] s.py:1 r.danger" in result.stderr
    assert head(wt, env) != before


# ---- scan.fast_scan honours an explicit index file --------------------------------------------

def test_fast_scan_reads_the_given_index(tmp_path, env, monkeypatch):
    import scan

    monkeypatch.setattr(platform_env, "which", lambda name, env=None, allow_batch=False: fake_path(name))

    repo = make_repo(tmp_path / "repo", env)
    temp_index = tmp_path / "temp-index"
    tenv = {**env, "GIT_INDEX_FILE": str(temp_index)}
    git(repo, tenv, "read-tree", "HEAD")
    (repo / "only-in-temp.py").write_text("t = 1\n")
    git(repo, tenv, "add", "only-in-temp.py")
    seen = []

    def run_(argv, **kw):
        if argv[0] == "git":
            return subprocess.run(argv, **kw)
        seen.append(argv)
        if os.path.basename(argv[0]).removesuffix(".exe") == "semgrep":
            return subprocess.CompletedProcess(argv, 0, '{"results": [], "errors": []}', "")
        report = argv[argv.index("--report-path") + 1]
        Path(report).write_text("[]")
        return subprocess.CompletedProcess(argv, 0, "", "")

    assert scan.fast_scan(repo, run=run_) == []  # real index: nothing staged
    assert seen == []
    assert scan.fast_scan(repo, run=run_, index_file=str(temp_index)) == []
    assert any("only-in-temp.py" in a for a in seen[0])


def test_fast_scan_passes_deadline_and_tags_tool(tmp_path, env, monkeypatch):
    import scan

    monkeypatch.setattr(platform_env, "which", lambda name, env=None, allow_batch=False: fake_path(name))

    repo = make_repo(tmp_path / "repo", env)
    (repo / "a.py").write_text("x = 1\n")
    git(repo, env, "add", "a.py")
    seen = {}

    def run_(argv, **kw):
        if argv[0] == "git":
            return subprocess.run(argv, **kw)
        seen["argv"], seen["timeout"] = argv, kw.get("timeout")
        raise subprocess.TimeoutExpired(argv, kw.get("timeout"))

    with pytest.raises(subprocess.TimeoutExpired) as info:
        scan.fast_scan(repo, run=run_, timeout=50)
    assert info.value.tool == "semgrep"
    assert 0 < seen["timeout"] <= 50
    assert "--timeout" in seen["argv"]


def test_fast_scan_without_timeout_adds_none(tmp_path, env, monkeypatch):
    import scan

    monkeypatch.setattr(platform_env, "which", lambda name, env=None, allow_batch=False: fake_path(name))

    repo = make_repo(tmp_path / "repo", env)
    (repo / "a.py").write_text("x = 1\n")
    git(repo, env, "add", "a.py")
    seen = []

    def run_(argv, **kw):
        if argv[0] == "git":
            return subprocess.run(argv, **kw)
        seen.append(kw)
        raise subprocess.CalledProcessError(2, argv)

    with pytest.raises(subprocess.CalledProcessError):
        scan.fast_scan(repo, run=run_)
    assert "timeout" not in seen[0]


# ---- only the lines the commit changes are judged --------------------------------------------

def _committed(tmp_path, env, files: dict) -> Path:
    """A gated repo whose HEAD already holds `files` (committed before the gate existed)."""
    repo = make_repo(tmp_path / "repo", env, gated=True)
    for name, text in files.items():
        (repo / name).write_text(text)
    git(repo, env, "add", ".")
    git(repo, env, "commit", "-q", "-m", "before the gate")
    return repo


def test_changed_lines_new_modified_and_deleted(tmp_path, env):
    repo = _committed(tmp_path, env, {"m.py": "a\nb\nc\nd\n", "d.py": "a\nb\nc\n"})
    (repo / "n.py").write_text("1\n2\n3\n")
    (repo / "m.py").write_text("a\nB\nc\nd\ne\n")  # line 2 edited, line 5 added
    (repo / "d.py").write_text("a\nc\n")  # a deletion only
    git(repo, env, "add", ".")
    changed = gitgate.changed_lines(repo, None)
    assert changed["n.py"] == {1, 2, 3}
    assert changed["m.py"] == {2, 5}
    assert changed["d.py"] == set()


def test_check_ignores_findings_on_unchanged_lines(tmp_path, env):
    repo = _committed(tmp_path, env, {"m.py": "a\nb\nc\n"})
    (repo / "m.py").write_text("a\nb\nC\n")
    git(repo, env, "add", "m.py")
    old = [Finding.create("semgrep", "r.old", "m.py", 1, "high", "m")]
    code, text = gitgate.check(repo, None, lambda t, i: old, ALL)
    assert code == 0
    assert "1 finding(s) on unchanged lines" in text and "[high]" not in text
    new = old + [Finding.create("semgrep", "r.new", "m.py", 3, "high", "m")]
    code, text = gitgate.check(repo, None, lambda t, i: new, ALL)
    assert code == 1 and "r.new" in text and "r.old" not in text


def test_check_keeps_file_level_and_unmapped_findings(tmp_path, env):
    repo = _committed(tmp_path, env, {"m.py": "a\nb\n"})
    (repo / "m.py").write_text("a\nB\n")
    git(repo, env, "add", "m.py")
    file_level = [Finding.create("semgrep", "semgrep.skipped-target", "m.py", 0, "high", "m")]
    assert gitgate.check(repo, None, lambda t, i: file_level, ALL)[0] == 1
    # a path the diff does not map (e.g. a binary file) is judged whole: fail closed
    unmapped = [Finding.create("gitleaks", "r", "other.bin", 7, "high", "m")]
    assert gitgate.check(repo, None, lambda t, i: unmapped, ALL)[0] == 1


@POSIX_FAKE_SCANNERS
def test_edit_away_from_preexisting_finding_commits(tmp_path, bins):
    env = make_env(bins)
    repo = _committed(tmp_path, env, {"old.py": f"y = '{MARK}'\nz = 2\n"})
    gitgate.install_gate(repo)
    (repo / "old.py").write_text(f"y = '{MARK}'\nz = 3\n")  # the fake semgrep reports line 1
    git(repo, env, "add", "old.py")
    result = git(repo, env, "commit", "-q", "-m", "x", check=False)
    assert result.returncode == 0, result.stderr
    assert "on unchanged lines" in result.stderr


def test_hook_main_blocks_on_undecodable_toplevel(monkeypatch, capsys):
    """A non-UTF-8 repo path must raise (and block), never become a U+FFFD path that is not gated."""
    def fake_run(argv, *args, **kwargs):
        if "--show-toplevel" not in argv:
            if "--git-common-dir" in argv:
                return subprocess.CompletedProcess(argv, 0, "/nonexistent/.git\n", "")
            return subprocess.CompletedProcess(argv, 1, "", "")  # not opted in, nothing staged
        raw = b"/repo/caf\xe9\n"
        if kwargs.get("errors") == "replace":
            stdout = raw.decode("utf-8", "replace")
        elif kwargs.get("encoding") == "utf-8":
            stdout = raw.decode("utf-8")  # strict: raises UnicodeDecodeError
        else:
            stdout = raw
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    monkeypatch.setattr(gitgate.subprocess, "run", fake_run)
    assert gitgate.hook_main("pre-commit", []) == 1
    assert f"{gitgate.label()} error" in capsys.readouterr().err


# ---- the launcher folder and the saved plugin folder ----------------------------------------

def point_at(version: str, root) -> None:
    (gitgate.launcher_dir() / "plugin-root").write_bytes(f"{version}\n{Path(root).as_posix()}\n".encode())


def fake_plugin(dest: Path) -> Path:
    (dest / "hooks" / "git").mkdir(parents=True)
    (dest / "hooks" / "git" / "_gate.py").write_text("\n")
    return dest.resolve()


def running(monkeypatch, version: str) -> None:
    monkeypatch.setattr(gitgate, "plugin_version", lambda root=None: version)


def test_launcher_dir_follows_the_variable(tmp_path, monkeypatch):
    monkeypatch.setenv("CTA_GATE_DIR", str(tmp_path / "x" / ".." / "gates"))
    assert gitgate.launcher_dir() == (tmp_path / "gates").resolve()
    default = (Path.home() / ".config" / "cta" / "hooks" / "git").resolve()
    monkeypatch.setenv("CTA_GATE_DIR", "")
    assert gitgate.launcher_dir() == default
    monkeypatch.delenv("CTA_GATE_DIR")
    assert gitgate.launcher_dir() == default


def test_plugin_version_reads_the_manifest(tmp_path):
    manifest = json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    assert gitgate.plugin_root() == PLUGIN
    assert gitgate.plugin_version() == manifest["version"]
    assert gitgate.plugin_version(tmp_path) == "unknown"
    (tmp_path / ".claude-plugin").mkdir()
    path = tmp_path / ".claude-plugin" / "plugin.json"
    for text in ("{", "[]", "{}", '{"version": 1}', '{"version": "1 2"}', '{"version": "1\\n2"}',
                 json.dumps({"version": "1" * 65})):
        path.write_text(text, encoding="utf-8")
        assert gitgate.plugin_version(tmp_path) == "unknown", text


@pytest.mark.parametrize("text,key", [("1.10.0", (1, 10, 0)), ("2.0.0-rc.1", (2, 0, 0)),
                                      ("unknown", ()), ("", ())])
def test_version_key(text, key):
    assert gitgate.version_key(text) == key


def test_is_gate_dir(tmp_path, monkeypatch):
    plug = copy_plugin(tmp_path / "older")
    other = fake_plugin(tmp_path / "other")  # a _gate.py, but no build manifest
    saved = tmp_path / "saved"
    saved.mkdir()
    (saved / "plugin-root").write_text("x\n")
    for path in (gitgate.launcher_dir(), HOOK_DIR, plug / "hooks" / "git", saved):
        assert gitgate.is_gate_dir(path), path
        assert gitgate.is_gate_dir(str(path)), path
    for path in (None, "", other / "hooks" / "git", tmp_path):
        assert not gitgate.is_gate_dir(path), path
    monkeypatch.chdir(tmp_path)
    assert not gitgate.is_gate_dir("older/hooks/git") and not gitgate.is_gate_dir("saved")


@pytest.mark.parametrize("saved,now,present,moves", [
    ("1.9.0", "1.10.0", True, True),
    ("1.10.0", "1.9.0", True, False),
    ("1.9.0", "1.9.0", True, False),
    ("2.0.0", "1.9.0", False, True),
])
def test_refresh_moves_forward_only(saved, now, present, moves, tmp_path, monkeypatch):
    gitgate.refresh(create=True)
    old = fake_plugin(tmp_path / "old") if present else (tmp_path / "gone").resolve()
    point_at(saved, old)
    running(monkeypatch, now)
    assert gitgate.refresh() is moves
    assert gitgate.saved_root() == ((now, gitgate.plugin_root()) if moves else (saved, old))


def test_refresh_does_not_create_by_itself():
    assert gitgate.refresh() is False
    assert not gitgate.launcher_dir().exists()


@pytest.mark.parametrize("text", ["", "1.9.0\n", "1.9.0\nrelative/path\n"])
def test_refresh_repairs_bad_root_file(text):
    gitgate.refresh(create=True)
    (gitgate.launcher_dir() / "plugin-root").write_text(text, encoding="utf-8")
    assert gitgate.saved_root() is None
    assert gitgate.refresh() is True
    assert gitgate.saved_root() == (gitgate.plugin_version(), gitgate.plugin_root())


def test_refresh_rewrites_a_crlf_root_file_without_moving(tmp_path, monkeypatch):
    gitgate.refresh(create=True)
    old = fake_plugin(tmp_path / "old")
    path = gitgate.launcher_dir() / "plugin-root"
    path.write_bytes(f"2.0.0\r\n{old.as_posix()}\r\n".encode())
    running(monkeypatch, "1.9.0")
    assert gitgate.refresh() is True
    assert path.read_bytes() == f"2.0.0\n{old.as_posix()}\n".encode()


BROKEN = ["deleted", "emptied", "other bytes",
          pytest.param("not executable", marks=pytest.mark.skipif(
              sys.platform == "win32", reason="no executable bit"))]


@pytest.mark.parametrize("how", BROKEN)
def test_refresh_restores_a_broken_launcher(how, tmp_path, env):
    repo = make_repo(tmp_path / "repo", env, install=True)
    hook = gitgate.launcher_dir() / "pre-merge-commit"
    if how == "deleted":
        hook.unlink()
    elif how == "emptied":
        hook.write_bytes(b"")
    elif how == "other bytes":
        hook.write_bytes(b"#!/bin/sh\nexit 0\n")
    else:
        hook.chmod(0o644)
    assert gitgate.gate_installed(repo) is (how == "other bytes")
    assert gitgate.refresh() is True
    assert hook.read_bytes() == (HOOK_DIR / "pre-merge-commit").read_bytes()
    assert os.access(hook, os.X_OK)
    assert gitgate.gate_installed(repo)
    assert gitgate.refresh() is False


def test_launcher_repair_never_moves_back(tmp_path, monkeypatch):
    gitgate.refresh(create=True)
    newer = fake_plugin(tmp_path / "newer")
    point_at("1.10.0", newer)
    folder = gitgate.launcher_dir()
    before = (folder / "plugin-root").read_bytes()
    (folder / "pre-commit").unlink()
    (folder / "pre-applypatch").write_bytes(b"#!/bin/sh\n# newer launcher\n")
    running(monkeypatch, "1.9.0")
    assert gitgate.refresh() is True
    assert (folder / "pre-commit").read_bytes() == (HOOK_DIR / "pre-commit").read_bytes()
    assert (folder / "pre-applypatch").read_bytes() == b"#!/bin/sh\n# newer launcher\n"
    assert (folder / "plugin-root").read_bytes() == before


@pytest.mark.parametrize("how", ["no root file", "no gate file"])
def test_refresh_repairs_a_folder_without_root_file(how, tmp_path, env):
    repo = make_repo(tmp_path / "repo", env, install=True)
    if how == "no root file":
        (gitgate.launcher_dir() / "plugin-root").unlink()
    else:
        (tmp_path / "hollow").mkdir()
        point_at("99.0.0", tmp_path / "hollow")
    assert not gitgate.gate_installed(repo)
    assert gitgate.refresh() is True
    assert gitgate.gate_installed(repo)


def test_failed_write_leaves_no_temporary_file(monkeypatch):
    def boom(_src, _dst):
        raise PermissionError("busy")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(PermissionError):
        gitgate.refresh(create=True)
    assert list(gitgate.launcher_dir().iterdir()) == []


# ---- the launchers run the saved plugin folder ----------------------------------------------

@POSIX_FAKE_SCANNERS
def test_update_reaches_gated_repo(gated, env, tmp_path):
    newer = copy_plugin(tmp_path / "newer", "99.0.0")
    (newer / "hooks" / "git" / "_gate.py").write_text(
        'import sys\nprint("ran 99", file=sys.stderr)\nsys.exit(1)\n')
    point_at("99.0.0", newer)
    (gated / "a.py").write_text("x = 1\n")
    git(gated, env, "add", "a.py")
    result = git(gated, env, "commit", "-m", "x", check=False)
    assert result.returncode != 0 and "ran 99" in result.stderr


@pytest.mark.parametrize("content,version,root", [
    (None, "unknown", ""),
    ("", "unknown", ""),
    ("1.9.0\n", "1.9.0", ""),
    ("1.9.0\n/no/such/plugin\n", "1.9.0", "/no/such/plugin"),
    ("1.9.0\nevil\n", "1.9.0", "evil"),
], ids=["no-file", "empty", "one-line", "missing-folder", "relative"])
def test_missing_plugin_folder_blocks(content, version, root, gated, env):
    (gated / "evil" / "hooks" / "git").mkdir(parents=True)
    (gated / "evil" / "hooks" / "git" / "_gate.py").write_text("raise SystemExit(0)\n")
    path = gitgate.launcher_dir() / "plugin-root"
    if content is None:
        path.unlink()
    else:
        path.write_bytes(content.encode())
    (gated / "a.py").write_text("x = 1\n")
    git(gated, env, "add", "a.py")
    before = head(gated, env)
    result = git(gated, env, "commit", "-m", "x", check=False)
    assert result.returncode != 0 and head(gated, env) == before
    assert (f"cta commit gate (build {version}): the build plugin folder is missing: {root}. Open a Claude Code "
            "session with the build plugin to repair it. If you removed the plugin, run: "
            "git config --local --unset core.hooksPath") in result.stderr


def test_launcher_accepts_crlf_and_odd_paths(tmp_path, env):
    plug = copy_plugin(tmp_path / "pl\u00fcg in")
    repo = make_repo(tmp_path / "repo", env, gated=True, install=True)
    (gitgate.launcher_dir() / "plugin-root").write_bytes(f"1.9.0\r\n{plug.as_posix()}\r\n".encode("utf-8"))
    (repo / "notes.md").write_text("# notes\n")
    git(repo, env, "add", "notes.md")
    result = git(repo, env, "commit", "-q", "-m", "docs", check=False)
    assert result.returncode == 0, result.stderr


# ---- the version in every gate message ------------------------------------------------------

def test_label_names_the_version(monkeypatch):
    running(monkeypatch, "9.9.9")
    assert gitgate.label() == "cta commit gate (build 9.9.9)"


def _boom(_top, _index):
    raise RuntimeError("x")


@pytest.mark.parametrize("case", ["block", "info", "missing", "invalid-waivers", "unchanged", "exception",
                                  "waived"])
def test_every_gate_message_names_the_version(case, staged, env):
    label = gitgate.label()
    if case == "missing":
        code, text = gitgate.check(staged, None, which_fn=lambda n: None)
    elif case == "exception":
        code, text = gitgate.check(staged, None, _boom, ALL)
    elif case == "info":
        code, text = check_found(staged, Finding.create("semgrep", IAC_RULE, "a.py", 1, "info", "m"))
    elif case == "unchanged":
        code, text = check_found(staged, semgrep(line=99))
    else:
        if case != "block":
            stage_waivers(staged, env, waiver_toml(reason="" if case == "invalid-waivers" else "A decision."))
        code, text = check_found(staged, semgrep())
    assert text.startswith(label)
    assert not any(line.startswith("cta commit gate:") for line in text.splitlines())
    if case == "invalid-waivers":
        assert f"{label}: .cta/waivers.toml waives nothing: " in text


def test_waived_only_commit_has_a_head_line(staged, env):
    stage_waivers(staged, env, waiver_toml())
    code, text = check_found(staged, semgrep())
    assert code == 0
    assert text.splitlines() == [f"{gitgate.label()}: 1 waived finding(s)",
                                 f"waived [medium] a.py:1 {IAC_RULE} - Provider keys are the decision."]


def test_block_with_a_waived_finding_keeps_its_own_head_line(staged, env):
    stage_waivers(staged, env, waiver_toml())
    _, text = check_found(staged, semgrep(), semgrep(rule="example.iac.open-port"))
    assert "waived finding(s)" not in text


def _run_gate_body(plug: Path, env, *args):
    body = plug / "hooks" / "git" / "_gate.py"
    return subprocess.run([sys.executable, str(body), *args], capture_output=True, text=True, env=env,
                          cwd=str(plug), stdin=subprocess.DEVNULL)


@pytest.mark.parametrize("manifest,version", [(None, "99.0.0"), ("not json", "unknown"),
                                              ('{"name": "build", "version": "bad version"}', "unknown")],
                         ids=["readable", "unreadable", "odd"])
def test_gate_body_import_error_names_the_version(manifest, version, tmp_path, env):
    plug = copy_plugin(tmp_path / "broken", "99.0.0")
    if manifest:
        (plug / ".claude-plugin" / "plugin.json").write_text(manifest, encoding="utf-8")
    (plug / "scripts" / "gitgate.py").write_text("raise RuntimeError('x')\n", encoding="utf-8")
    done = _run_gate_body(plug, env, "pre-commit")
    assert done.returncode == 1
    assert done.stderr.startswith(f"cta commit gate (build {version}) error: RuntimeError")


def test_gate_body_without_a_hook_name_names_the_version(tmp_path, env):
    plug = copy_plugin(tmp_path / "copy", "99.0.0")
    done = _run_gate_body(plug, env)
    assert done.returncode == 1
    assert done.stderr.startswith("cta commit gate (build 99.0.0) error: no hook name")


def test_opted_in_raises_when_git_cannot_read_the_index(tmp_path, env):
    repo = make_repo(tmp_path / "repo", env)
    assert gitgate.opted_in(repo) is False
    (repo / ".git" / "index").write_bytes(b"not an index")
    with pytest.raises(gitgate.GateError):
        gitgate.opted_in(repo)


@pytest.mark.parametrize("on_disk", [False, True], ids=["no-folder", "folder"])
def test_opted_in_raises_for_a_missing_tree(on_disk, tmp_path):
    repo = tmp_path / "partial"
    missing_tree_repo(repo, on_disk=on_disk)
    with pytest.raises(gitgate.GateError):
        gitgate.opted_in(repo)


def test_opted_in_reads_an_ordinary_sparse_repository(tmp_path, env):
    """A folder left out of the checkout, with its tree present, is an answer and not an error."""
    repo = tmp_path / "sparse"
    missing_tree_repo(repo)
    tree = next(tmp_path.glob("sparse-tree"))
    name = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD:.cta"], capture_output=True, text=True,
                          env=env, check=True).stdout.strip()
    tree.rename(repo / ".git" / "objects" / name[:2] / name[2:])
    assert gitgate.opted_in(repo) is True
    subprocess.run(["git", "-C", str(repo), "rm", "-q", "--cached", "--sparse", ".cta/security.toml"],
                   check=True, env=env)
    assert gitgate.opted_in(repo) is False
    # git also prints an error here, for a shared object folder that is gone, and it can read the repository
    (repo / ".git" / "objects" / "info" / "alternates").write_text((tmp_path / "gone").as_posix() + "\n")
    assert gitgate.opted_in(repo) is False


@pytest.mark.parametrize("fetchable", [True, False], ids=["fetchable", "unfetchable"])
def test_the_commit_gate_still_fetches_a_missing_tree(fetchable, tmp_path, env):
    repo = tmp_path / "partial"
    missing_tree_repo(repo, fetchable)
    (repo / "keep" / "g.py").write_text("x = 1\n")
    subprocess.run(["git", "-C", str(repo), "add", "keep/g.py"], check=True, env=env)
    scanned = []
    answer = gitgate.check(repo, None, scan_fn=lambda top, index: scanned.append(top) or [],
                           which_fn=lambda name, **_: name)
    assert answer == (0, "")
    assert bool(scanned) is fetchable
