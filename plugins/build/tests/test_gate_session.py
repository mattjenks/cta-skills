"""gate_session: the SessionStart hook that moves a gated repository to the shared launchers."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import gitgate

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tests"))

from planted_git import control, missing_tree_repo, plant_fsmonitor  # noqa: E402

HOOK = Path(__file__).resolve().parent.parent / "hooks" / "gate_session.py"


@pytest.fixture(autouse=True)
def _own_git_config(monkeypatch):
    for key in [k for k in os.environ if k.startswith("GIT_")]:
        monkeypatch.delenv(key)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True,
                          stdin=subprocess.DEVNULL)


def make_repo(path: Path) -> Path:
    path.mkdir(parents=True)
    git(path, "init", "-q", "-b", "main")
    for key, value in (("user.name", "Ada"), ("user.email", "ada@example.invalid"),
                       ("commit.gpgsign", "false")):
        git(path, "config", key, value)
    git(path, "commit", "-q", "--allow-empty", "-m", "init")
    return path


def pin(repo: Path, folder: Path) -> None:
    """Leave `repo` as an older build did: the config and the record name a plugin hook folder."""
    gitgate.install_gate(repo)
    record = gitgate.read_state(repo)
    record["hooks_path"] = str(folder)
    gitgate.state_path(repo).write_text(json.dumps(record), encoding="utf-8")
    git(repo, "config", "--local", "core.hooksPath", str(folder))


def hooks_path(repo: Path) -> str:
    return git(repo, "config", "--local", "--get", "core.hooksPath").stdout.rstrip("\n")


def snapshot(repo: Path) -> tuple:
    common = repo / ".git"
    record = common / "cta" / "gate.json"
    return (common / "config").read_bytes(), record.read_bytes() if record.exists() else None


def run(cwd, stdin=None, process_cwd=None):
    payload = json.dumps({"hook_event_name": "SessionStart", "source": "startup", "cwd": str(cwd)})
    return subprocess.run([sys.executable, str(HOOK)], input=payload if stdin is None else stdin,
                          capture_output=True, text=True, encoding="utf-8", env=dict(os.environ),
                          cwd=str(process_cwd or cwd))


def quiet(done):
    assert done.returncode == 0, done.stderr
    assert done.stdout == "" and done.stderr == ""


@pytest.fixture
def pinned(tmp_path):
    repo = make_repo(tmp_path / "demo")
    pin(repo, tmp_path / "gone" / "1.0.0" / "hooks" / "git")
    return repo


@pytest.mark.parametrize("where", ["root", "subfolder", "worktree"])
def test_pinned_repo_is_moved(where, pinned, tmp_path):
    cwd = pinned
    if where == "subfolder":
        cwd = pinned / "a" / "b"
        cwd.mkdir(parents=True)
    elif where == "worktree":
        cwd = tmp_path / "linked"
        git(pinned, "worktree", "add", "-q", str(cwd))
    done = run(cwd)
    assert done.returncode == 0, done.stderr
    name = cwd.name if where == "worktree" else pinned.name
    assert json.loads(done.stdout) == {"systemMessage": (
        f"cta commit gate (build {gitgate.plugin_version()}): moved {name} to the shared launchers")}
    assert hooks_path(pinned) == str(gitgate.launcher_dir())
    assert gitgate.gate_installed(pinned)


def test_a_project_git_config_starts_nothing(pinned):
    marker = plant_fsmonitor(pinned)
    control(pinned, marker, ".cta/security.toml")
    done = run(pinned)
    assert done.returncode == 0, done.stderr
    assert "to the shared launchers" in json.loads(done.stdout)["systemMessage"]
    assert not marker.exists()


@pytest.mark.parametrize("fetchable", [True, False], ids=["fetchable", "unfetchable"])
def test_a_repo_with_a_missing_tree_is_moved_and_fetches_nothing(fetchable, tmp_path):
    repo = tmp_path / "partial"
    marker = missing_tree_repo(repo, fetchable)
    pin(repo, tmp_path / "gone" / "1.0.0" / "hooks" / "git")
    done = run(repo)
    assert done.returncode == 0, done.stderr
    assert "to the shared launchers" in json.loads(done.stdout)["systemMessage"]
    assert gitgate.gate_installed(repo)
    assert marker is None or not marker.exists()


def test_current_repo_prints_nothing(tmp_path):
    repo = make_repo(tmp_path / "demo")
    gitgate.install_gate(repo)
    before = snapshot(repo)
    quiet(run(repo))
    assert snapshot(repo) == before


def test_tracked_opt_in_without_a_record_is_left_alone(tmp_path):
    repo = make_repo(tmp_path / "demo")
    (repo / ".cta").mkdir()
    (repo / ".cta" / "security.toml").write_text("[gate]\n", encoding="utf-8")
    git(repo, "add", ".cta/security.toml")
    before = snapshot(repo)
    quiet(run(repo))
    assert snapshot(repo) == before
    assert not gitgate.launcher_dir().exists()


@pytest.mark.parametrize("value", [".husky", None])
def test_a_hooks_path_changed_by_someone_else_is_left_alone(value, pinned):
    args = ["--unset", "core.hooksPath"] if value is None else ["core.hooksPath", value]
    git(pinned, "config", "--local", *args)
    before = snapshot(pinned)
    quiet(run(pinned))
    assert snapshot(pinned) == before
    assert gitgate.migrate(pinned) is False


def test_migrate_says_whether_it_moved(pinned, tmp_path):
    assert gitgate.migrate(pinned) is True
    assert gitgate.migrate(pinned) is False
    assert gitgate.migrate(tmp_path) is False  # not a git repository


@pytest.mark.parametrize("stdin", ["nope", "", "[]", "{}"])
def test_unreadable_payload_prints_nothing(stdin, pinned):
    before = snapshot(pinned)
    quiet(run(pinned, stdin=stdin))
    assert snapshot(pinned) == before


def test_folder_outside_git_prints_nothing(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    quiet(run(outside))


def test_session_start_refreshes_the_saved_path(tmp_path):
    folder = gitgate.launcher_dir()
    folder.mkdir(parents=True)
    quiet(run(tmp_path))
    assert gitgate.saved_root() == (gitgate.plugin_version(), gitgate.plugin_root())


def test_a_failure_exits_zero_and_prints_nothing(pinned, tmp_path, monkeypatch):
    blocker = tmp_path / "file"
    blocker.write_text("", encoding="utf-8")
    monkeypatch.setenv("CTA_GATE_DIR", str(blocker / "git"))
    quiet(run(pinned))


# ---- an install that stops between the record and the hooks path --------------------------

def keep(repo: Path, value: str) -> None:
    """Give a pinned record the previous hook folder `value`, as an install over it would."""
    record = gitgate.read_state(repo)
    record["previous"] = record["chain"] = value
    gitgate.state_path(repo).write_text(json.dumps(record), encoding="utf-8")


def recorded(repo: Path) -> tuple:
    record = gitgate.read_state(repo)
    return record["previous"], record["chain"]


def test_a_locked_config_keeps_the_record_and_the_next_session_moves(pinned):
    keep(pinned, "mine")
    lock = pinned / ".git" / "config.lock"
    lock.write_text("", encoding="utf-8")
    before = snapshot(pinned)
    quiet(run(pinned))
    assert snapshot(pinned) == before
    lock.unlink()
    assert run(pinned).returncode == 0
    assert gitgate.gate_installed(pinned)
    assert recorded(pinned) == ("mine", "mine")


def test_a_locked_config_on_a_first_install_leaves_no_record(tmp_path):
    repo = make_repo(tmp_path / "demo")
    git(repo, "config", "--local", "core.hooksPath", "myhooks")
    (repo / ".git" / "config.lock").write_text("", encoding="utf-8")
    with pytest.raises(gitgate.GateError):
        gitgate.install_gate(repo)
    assert not gitgate.state_path(repo).exists()
    assert hooks_path(repo) == "myhooks"


def stop_before_the_hooks_path(repo: Path, monkeypatch) -> None:
    """Run an install that is killed after it wrote the record."""
    def killed(top, value):
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(gitgate, "_set_hooks_path", killed)
        with pytest.raises(KeyboardInterrupt):
            gitgate.install_gate(repo)


@pytest.fixture(params=["pinned", "first", "unset"])
def interrupted(request, tmp_path, monkeypatch):
    """(repo, its hooks path before, the previous value the record must keep)."""
    repo = make_repo(tmp_path / "demo")
    if request.param == "pinned":
        old = tmp_path / "gone" / "hooks" / "git"
        pin(repo, old)
        keep(repo, "mine")
        before, previous = str(old), "mine"
    elif request.param == "first":
        git(repo, "config", "--local", "core.hooksPath", "myhooks")
        before = previous = "myhooks"
    else:
        before = previous = None
    stop_before_the_hooks_path(repo, monkeypatch)
    assert gitgate.read_state(repo)["moved_from"] == before
    return repo, before, previous


@pytest.mark.parametrize("finish", ["migrate", "install_gate"])
def test_an_interrupted_install_is_finished(finish, interrupted):
    repo, _, previous = interrupted
    getattr(gitgate, finish)(repo)
    assert gitgate.gate_installed(repo)
    assert recorded(repo) == (previous, previous)
    assert "moved_from" not in gitgate.read_state(repo)


def test_uninstall_after_an_interrupted_install_restores_the_previous_value(interrupted):
    repo, _, previous = interrupted
    gitgate.uninstall_gate(repo)
    value = subprocess.run(["git", "-C", str(repo), "config", "--local", "--get", "core.hooksPath"],
                           capture_output=True, text=True).stdout.rstrip("\n")
    assert value == (previous or "")
    assert not gitgate.state_path(repo).exists()


def test_a_completed_install_is_left_alone_when_the_old_value_returns(tmp_path):
    repo = make_repo(tmp_path / "demo")
    git(repo, "config", "--local", "core.hooksPath", "myhooks")
    gitgate.install_gate(repo)
    assert "moved_from" not in gitgate.read_state(repo)
    git(repo, "config", "--local", "core.hooksPath", "myhooks")
    before = snapshot(repo)
    assert gitgate.migrate(repo) is False
    assert snapshot(repo) == before
