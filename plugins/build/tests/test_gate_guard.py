"""gate_guard: the thin PreToolUse guard that protects the git-hook commit gate."""

import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import gate_guard
import gitgate
from gate_guard import check

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tests"))

from planted_git import control, missing_tree_repo, plant_fsmonitor  # noqa: E402

HOOK = Path(__file__).resolve().parent.parent / "hooks" / "gate_guard.py"
HOOK_DIR = Path(__file__).resolve().parent.parent / "hooks" / "git"
ENV = {**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
       "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


def make_repo(path: Path, gated: bool) -> Path:
    path.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(path)], check=True, env=ENV)
    if gated:
        (path / ".cta").mkdir()
        (path / ".cta" / "active-build").write_text("{}\n")
    return path


@pytest.fixture
def gated(tmp_path):
    return make_repo(tmp_path / "repo", True)


@pytest.fixture
def plain(tmp_path):
    return make_repo(tmp_path / "plain", False)


def bash(command, cwd):
    return check("Bash", {"command": command}, str(cwd))


REFUSED = [
    "git commit --no-verify -m x", "git commit -m x --no-verify", "git commit --no-veri -m x",
    "git push --no-verify",  # false positive by design: the text is refused wherever it appears
    "git commit -n -m x", "git commit -nm x", "git commit -anm x", "git commit -a -n -m x",
    "git commit -qn -m x", "git -C . commit -n -m x",
    "git -c core.hooksPath=/tmp/none commit -m x", "git config core.hooksPath /tmp/none",
    "git config --unset core.hookspath", "git config --local --unset-all core.HooksPath",
    "GIT_CONFIG_GLOBAL=/tmp/g git commit -m x", "GIT_CONFIG_PARAMETERS=\"'a.b=c'\" git commit -m x",
    "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.x GIT_CONFIG_VALUE_0=y git commit -m x",
    "export GIT_CONFIG_SYSTEM=/tmp/s", "git -c core.fsmonitor=x status", "git -ccore.x=y commit -m x",
    "git --config-env=core.x=V commit -m x", "git -c include.path=/tmp/a.cfg commit -m x",
    "rm .cta/gate.json", "echo '{}' > .cta/gate.json", "sed -i 's/a/b/' .cta/gate.json",
    "mv .cta/gate.json /tmp/g", "cp /tmp/g .cta/gate.json", "echo x | tee .cta/gate.json",
    "chmod -x " + str(HOOK_DIR / "pre-commit"), "rm -rf " + str(HOOK_DIR),
    "echo exit 0 > plugins/build/hooks/git/pre-commit",
    "rm .cta/active-build", "mv .cta/active-build /tmp/x", "unlink .cta/active-build",
    "rm -f ./.cta/active-build", "ls .git/hooks", "cp x .git/hooks/pre-commit",
    "sed -i '/hooks/d' .git/config", "echo > .git/config",
    "bash -c \"git commit --no-verify -m x\"", "git com\"mit\" -n -m x", "git commit -m \"$(echo x)\" -n",
    "git -c alias.x='commit -n' x -m y", "git -c alias.x='!git commit --no-verify' x",
    "git config --remove-section core", "git config --rename-section core old",
    "git config include.path /tmp/a.cfg", "git config --add includeIf.gitdir:/x/.path /tmp/a.cfg",
    "echo x >> .git/config.worktree", "rm -r .git/cta", "echo '{}' > .git/cta/gate.json",
    # --no-verify still refused wherever it could reach git as an argument or as code
    "git commit '--no-verify' -m x", "git commit --no-\"\"verify -m x", "git commit -m x -- --no-verify",
    "git commit -c -m --no-verify", "git commit -C HEAD -m x --no-verify",
    "git commit --reuse -m --no-verify", "git commit -Sm --no-verify", "git commit -um --no-verify",
    "git commit -m \"$(git commit --no-verify -m y)\"", "git commit -m \"x `git commit --no-verify`\"",
    "F=--no-verify; git commit $F -m x", "git commit -m x && git commit --no-verify -m y",
    "sh -c 'git commit -m \"x\" --no-verify'", "echo git commit --no-verify -m x | bash",
    "cat <<'EOF' | bash\ngit commit --no-verify -m x\nEOF",
    "bash <<'EOF'\ngit commit --no-verify -m x\nEOF",
    "bash -c \"$(cat <<'EOF'\ngit commit --no-verify -m x\nEOF\n)\"",
    "eval \"$(cat <<'EOF'\ngit commit --no-verify -m x\nEOF\n)\"",
    "git commit $(cat <<'EOF'\n--no-verify\nEOF\n) -m x",
    "git commit -c -m \"$(cat <<'EOF'\n--no-verify\nEOF\n)\"",
    "cat \"x <<END\"\ngit commit --no-verify -m x\nEND",
    "cat <<EOF\n$(git commit --no-verify -m x)\nEOF",
    "bash < <(cat <<'EOF'\ngit commit --no-verify -m x\nEOF\n)",
    "cat <<'EOF' > >(bash)\ngit commit --no-verify -m x\nEOF",
    "tee >(bash) <<'EOF'\ngit commit --no-verify -m x\nEOF",
    "git -c alias.x='!git commit --no-verify' x -F - <<'EOF'\nmsg\nEOF",
    "cat <<'EOF'\nmsg\nEOF\ngit commit --no-verify -m x",
    "git commit -m 'unbalanced --no-verify",  # cannot be parsed: matched strictly
]


@pytest.mark.parametrize("command", REFUSED)
def test_refused_in_gated_repo(command, gated):
    assert bash(command, gated), command


@pytest.mark.parametrize("command", REFUSED)
def test_allowed_outside_gated_repo(command, plain):
    assert bash(command, plain) is None, command


ALLOWED = [
    "git commit -m x", "git commit -am x", "git commit -m 'fix: n things'", "git commit -m x -uno",
    "git commit -m x -S", "git commit -mnote", "git log -n 5", "git status", "cat .cta/gate.json",
    "cat .cta/active-build", "git -c user.name=Ada commit -m x", "ls .cta", "git add . && git commit -m x",
    "git config user.name Ada", "echo hi > notes.txt", "git commit -m \"$(cat <<'EOF'\nfeat: x\nEOF\n)\"",
    # --no-verify named as data: in a commit message, or in a heredoc written to a file
    "git commit -m \"docs: record why the gate was skipped with --no-verify\"",
    "git commit -m 'skip: --no-verify was used once' -m 'second paragraph'",
    "git commit --message=\"mention --no-verify\"", "git commit --message \"mention --no-verify\"",
    "git commit -am \"mention --no-verify\"", "git -C . commit -m \"mention --no-verify\"",
    "git commit -m \"$(cat <<'EOF'\nfix: explain --no-verify\n\n1) don't use it (ever\nEOF\n)\"",
    "cat > notes.md <<'EOF'\nThe gate refuses --no-verify.\nEOF",
    "cat <<EOF > notes.md\nplain --no-verify text\nEOF",
    "tee notes.md <<'EOF'\n--no-verify\nEOF",
    "git commit -F - <<'EOF'\nfix: about --no-verify\nEOF",
]


@pytest.mark.parametrize("command", ALLOWED)
def test_normal_commands_allowed_in_gated_repo(command, gated):
    assert bash(command, gated) is None, command


def test_literal_cd_or_dash_c_target_decides_gating(gated, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    assert bash(f"cd {gated} && git commit -n -m x", elsewhere)
    assert bash(f"git -C {gated} commit --no-verify -m x", elsewhere)
    assert bash(f"cd {gated}/.cta && rm active-build", elsewhere)
    assert bash("git commit --no-verify -m x", elsewhere) is None


def test_tracked_security_toml_gates(plain):
    (plain / ".cta").mkdir()
    (plain / ".cta" / "security.toml").write_text("[gate]\n")
    subprocess.run(["git", "-C", str(plain), "add", ".cta/security.toml"], check=True, env=ENV)
    assert bash("git commit --no-verify -m x", plain)


def test_message_names_the_reason(gated):
    assert "--no-verify" in bash("git commit --no-verify -m x", gated)
    assert "hooksPath" in bash("git config core.hooksPath x", gated)


# ---- Write / Edit / MultiEdit -------------------------------------------------------

@pytest.mark.parametrize("tool,extra", [
    ("Write", {"content": "{}"}), ("Edit", {"old_string": "a", "new_string": "b"}),
    ("MultiEdit", {"edits": [{"old_string": "a", "new_string": "b"}]}),
])
def test_file_tools_refused_on_gate_files(tool, extra, plain, gated):
    for repo in (plain, gated):
        assert check(tool, {"file_path": str(repo / ".cta" / "gate.json"), **extra}, str(repo))
        assert check(tool, {"file_path": ".cta/gate.json", **extra}, str(repo))
    assert check(tool, {"file_path": str(HOOK_DIR / "pre-commit"), **extra}, str(plain))
    assert check(tool, {"file_path": str(gated / ".git" / "config"), **extra}, str(gated))
    assert check(tool, {"file_path": str(gated / ".git" / "config.worktree"), **extra}, str(gated))
    assert check(tool, {"file_path": str(plain / ".git" / "cta" / "gate.json"), **extra}, str(plain))
    assert check(tool, {"file_path": str(gated / "a.py"), **extra}, str(gated)) is None


def test_symlink_into_hook_dir_is_refused(tmp_path):
    link = tmp_path / "h"
    link.symlink_to(HOOK_DIR)
    assert check("Write", {"file_path": str(link / "pre-commit"), "content": ""}, str(tmp_path))


def test_garbage_input_allows(gated):
    assert check("Bash", None, str(gated)) is None
    assert check("Bash", {"command": 5}, str(gated)) is None
    assert check("Read", {"file_path": ".cta/gate.json"}, str(gated)) is None
    assert check("Write", {"file_path": 5}, str(gated)) is None


def test_hook_process_exit_codes(gated):
    def run(payload):
        return subprocess.run([sys.executable, str(HOOK)], input=json.dumps(payload),
                              capture_output=True, text=True, env=ENV)

    blocked = run({"tool_name": "Bash", "tool_input": {"command": "git commit -n -m x"}, "cwd": str(gated)})
    assert blocked.returncode == 2 and "gate guard" in blocked.stderr
    allowed = run({"tool_name": "Bash", "tool_input": {"command": "git commit -m x"}, "cwd": str(gated)})
    assert allowed.returncode == 0, allowed.stderr
    bad = subprocess.run([sys.executable, str(HOOK)], input="nope", capture_output=True, text=True)
    assert bad.returncode == 0


def test_gating_error_on_a_trigger_fails_closed(gated, monkeypatch):
    def boom(*_a, **_k):
        raise RuntimeError("x")

    monkeypatch.setattr(gate_guard, "_gated_dirs", boom)
    assert bash("git commit --no-verify -m x", gated)
    assert bash("git commit -m x", gated) is None


# ---- PowerShell ----------------------------------------------------------------------

def ps(command, cwd):
    return check("PowerShell", {"command": command}, str(cwd))


PS_REFUSED = [
    "git commit --no-verify -m x", "git commit -n -m x", "git config core.hooksPath x",
    "$env:GIT_CONFIG_GLOBAL='x'; git commit -m x", "$env:git_config_global='x'; git commit -m x",
    "git.exe commit -n -m x", "& Git commit -n -m x",
    "Remove-Item .git\\hooks\\pre-commit", "Set-Content .git\\config ''",
    "del .cta\\active-build", "Remove-Item .cta\\active` -build",
    # renaming the build pointer is removing it, as Bash mv is
    "Rename-Item .cta\\active-build x", "rni .cta\\active-build x", "ren .cta\\active-build x",
]


@pytest.mark.parametrize("command", PS_REFUSED)
def test_powershell_refused(command, gated, plain):
    assert ps(command, gated), command
    assert ps(command, plain) is None, command


@pytest.mark.parametrize("command", [
    "REMOVE-ITEM .GIT\\Hooks\\pre-commit", 'del "C:\\x\\hooks\\git\\pre-commit"',
])
def test_powershell_mixed_case_and_slashes_refused(command, gated, plain):
    assert ps(command, gated), command
    assert ps(command, plain) is None, command


@pytest.mark.parametrize("command", ["git commit -m x", "Get-Content README.md", "git status",
                                     "Rename-Item notes.txt old-notes.txt"])
def test_powershell_allowed(command, gated):
    assert ps(command, gated) is None, command


@pytest.mark.parametrize("command", ["Set-Location {g}; git commit -n -m x",
                                     "sl {g}; git commit -n -m x",
                                     "PUSH-LOCATION {g}; git commit -n -m x"])
def test_powershell_set_location_candidate(command, gated, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    assert ps(command.format(g=gated), elsewhere)
    assert ps("git commit -n -m x", elsewhere) is None


@pytest.mark.parametrize("command", [
    "grep -n \"copy\" plugins/build/hooks/git/_gate.py", "echo move del sc ni > notes.txt",
])
def test_bash_unchanged_by_powershell_aliases(command, gated):
    assert bash(command, gated) is None, command


def test_bash_git_exe_short_n_refused(gated, plain):
    assert bash("git.exe commit -n -m x", gated)
    assert bash("git.exe commit -n -m x", plain) is None


def test_hooks_json_matcher():
    hooks = json.loads((HOOK.parent / "hooks.json").read_text(encoding="utf-8"))
    assert hooks["hooks"]["PreToolUse"][0]["matcher"] == "Bash|PowerShell|Write|Edit|MultiEdit"
    assert hooks["hooks"]["SessionStart"][0]["matcher"] == "compact"


def test_powershell_payload_key_is_command(gated):
    # Claude Code hooks reference: the PowerShell tool_input carries the string in `command`.
    assert check("PowerShell", {"command": "git commit -n -m x"}, str(gated))
    assert check("PowerShell", {"script": "git commit -n -m x"}, str(gated)) is None


def test_shelltext_powershell_variants():
    import shelltext

    assert shelltext.slash_variant("a\\b") == "a/b"
    out = shelltext.powershell_variants("Remove-Item .cta\\active` -build")
    assert any("active-build" in v for v in out) and len(out) == len(set(out))
    assert any(".cta/active-build" in v for v in out)


# ---- the waiver file -------------------------------------------------------------------

WAIVER = ".cta/waivers.toml"
ENTRY_A = ('[[waiver]]\nrule = "example.iac.open-port"\npaths = ["stacks/a/main.tf"]\n'
           'reason = "lab network only"\n')
ENTRY_B = ('[[waiver]]\nrule = "example.iac.public-bucket"\npaths = ["stacks/b/main.tf"]\n'
           'reason = "static site assets"\n')
ASK_CASES = [
    ("Write", {"content": ENTRY_A}), ("Edit", {"old_string": "a", "new_string": "b"}),
    ("MultiEdit", {"edits": [{"old_string": "a", "new_string": "b"}]}),
]


def waive(repo, tool="Write", extra=None, mode="default", path=None):
    extra = {"content": ENTRY_A} if extra is None else extra
    return check(tool, {"file_path": path or str(repo / WAIVER), **extra}, str(repo), mode)


def test_ask_modes():
    assert gate_guard.ASK_MODES == ("default", "auto")
    assert issubclass(gate_guard.Ask, str)


@pytest.mark.parametrize("mode", ["default", "auto"])
@pytest.mark.parametrize("tool,extra", ASK_CASES)
def test_waiver_edit_asks(tool, extra, mode, plain, gated):
    for repo in (plain, gated):
        assert isinstance(waive(repo, tool, extra, mode), gate_guard.Ask)


@pytest.mark.parametrize("mode", ["acceptEdits", "plan", "dontAsk", "bypassPermissions", None,
                                  "new-mode"])
@pytest.mark.parametrize("tool,extra", ASK_CASES)
def test_waiver_edit_refused_in_other_modes(tool, extra, mode, plain, gated):
    for repo in (plain, gated):
        reason = waive(repo, tool, extra, mode)
        assert reason and not isinstance(reason, gate_guard.Ask)
        assert "switch" in reason.lower() and "by hand" in reason


@pytest.mark.parametrize("path", [".CTA/Waivers.toml", WAIVER, "link", "dirlink/waivers.toml"])
def test_waiver_path_spellings(path, plain):
    (plain / ".cta").mkdir()
    (plain / "link").symlink_to(plain / WAIVER)
    (plain / "dirlink").symlink_to(plain / ".cta")
    assert isinstance(waive(plain, path=path), gate_guard.Ask)
    refused = waive(plain, path=path, mode="plan")
    assert refused and not isinstance(refused, gate_guard.Ask)


def test_other_waivers_toml_allowed(plain):
    for mode in ("default", "plan"):
        assert waive(plain, path="src/waivers.toml", mode=mode) is None


def test_waiver_hook_process(plain):
    def run(mode):
        payload = {"tool_name": "Write", "cwd": str(plain), "permission_mode": mode,
                   "tool_input": {"file_path": WAIVER, "content": ENTRY_A}}
        return subprocess.run([sys.executable, str(HOOK)], input=json.dumps(payload),
                              capture_output=True, text=True, env=ENV)

    asked = run("default")
    assert asked.returncode == 0, asked.stderr
    out = json.loads(asked.stdout)["hookSpecificOutput"]
    assert out["hookEventName"] == "PreToolUse" and out["permissionDecision"] == "ask"
    for text in ("example.iac.open-port", "stacks/a/main.tf", "lab network only"):
        assert text in out["permissionDecisionReason"]
    refused = run("bypassPermissions")
    assert refused.returncode == 2 and "gate guard" in refused.stderr and not refused.stdout


def seed(repo, text=ENTRY_A):
    (repo / ".cta").mkdir(exist_ok=True)
    (repo / WAIVER).write_text(text, encoding="utf-8")


def test_reason_names_an_appended_entry(plain):
    seed(plain)
    last = 'reason = "lab network only"\n'
    reason = waive(plain, "Edit", {"old_string": last, "new_string": last + "\n" + ENTRY_B})
    assert "example.iac.public-bucket" in reason and "static site assets" in reason
    assert "stacks/b/main.tf" in reason
    assert "example.iac.open-port" not in reason


def test_reason_names_an_entry_with_changed_paths(plain):
    seed(plain, ENTRY_A + "\n" + ENTRY_B)
    reason = waive(plain, "Edit", {"old_string": '["stacks/a/main.tf"]',
                                   "new_string": '["stacks/**"]'})
    assert "example.iac.open-port" in reason and "stacks/**" in reason
    assert "example.iac.public-bucket" not in reason


def test_reason_names_multiedit_entries(plain):
    seed(plain, ENTRY_A + "\n" + ENTRY_B)
    reason = waive(plain, "MultiEdit", {"edits": [
        {"old_string": "lab network only", "new_string": "test rig"},
        {"old_string": "test rig", "new_string": "test rig two"}]})
    assert "example.iac.open-port" in reason and "test rig two" in reason
    assert "example.iac.public-bucket" not in reason


@pytest.mark.parametrize("extra", [
    {"content": "x = " + "[" * 5000 + "]" * 5000}, {}, {"content": 5},
])
def test_unreadable_edit_still_asks(extra, plain):
    reason = waive(plain, "Write", extra)
    assert isinstance(reason, gate_guard.Ask) and gate_guard.GENERAL in reason
    refused = waive(plain, "Write", extra, "plan")
    assert refused and not isinstance(refused, gate_guard.Ask)


def test_error_after_path_match_refuses(plain, monkeypatch):
    def boom(*_a, **_k):
        raise RuntimeError("x")

    monkeypatch.setattr(gate_guard, "Ask", boom)
    reason = waive(plain)
    assert reason and "by hand" in reason


SHELL_REFUSED = [
    "env X=1 cp a .cta/waivers.toml", "command cp a .cta/waivers.toml",
    "echo x > .cta/waivers.toml", "echo x >> .cta/waivers.toml", "echo x >.cta/waivers.toml",
    "cat a | tee .cta/waivers.toml", "cp a .cta/waivers.toml", "cp /tmp/waivers.toml .cta/",
    "cp a .cta/waivers.toml 2>/dev/null", "cp a .cta/waivers.toml 2>&1",
    "cp a .cta/waivers.toml >/dev/null", "sudo cp a .cta/waivers.toml",
    "X=1 cp a .cta/waivers.toml", "dd if=a of=.cta/waivers.toml", "rm .cta/waivers.toml",
    "mv a .cta/waivers.toml", "sed -i s/a/b/ .cta/waivers.toml",
    "cd .cta && echo x > waivers.toml", "bash -c \"echo x > .cta/waivers.toml\"",
    "cat > .cta/waivers.toml <<'EOF'\n[[waiver]]\nEOF",
    "bash -c \"$(cat <<'EOF'\necho x > .cta/waivers.toml\nEOF\n)\"",
    "echo \"$(cp a .cta/waivers.toml)\"", "cp -t .cta /tmp/waivers.toml",
    "echo don't > .cta/waivers.toml",  # cannot be parsed: matched by line
]


@pytest.mark.parametrize("command", SHELL_REFUSED)
def test_shell_write_of_waivers_refused(command, plain, gated):
    for repo in (plain, gated):
        reason = bash(command, repo)
        assert reason and not isinstance(reason, gate_guard.Ask), command
        assert "waivers.toml" in reason


SHELL_ALLOWED = [
    "cat .cta/waivers.toml", "cat .cta/waivers.toml 2>/dev/null",
    "grep rule .cta/waivers.toml > out.txt", "cp .cta/waivers.toml /tmp/x",
    "git add .cta/waivers.toml", "git diff -- .cta/waivers.toml",
    "git commit -m \"add > .cta/waivers.toml\"", "grep install .cta/waivers.toml",
    "sed -n 1p .cta/waivers.toml",
    "cat > notes.md <<'EOF'\necho x > .cta/waivers.toml\nEOF",
    "gh pr create --body \"$(cat <<'EOF'\nIt's in .cta/waivers.toml, by <a@b.c>\nEOF\n)\"",
]


@pytest.mark.parametrize("command", SHELL_ALLOWED)
def test_shell_read_of_waivers_allowed(command, plain, gated):
    for repo in (plain, gated):
        assert bash(command, repo) is None, command


def test_powershell_waivers(plain, gated):
    for repo in (plain, gated):
        assert ps("Set-Content .cta\\waivers.toml x", repo)
        assert ps("Copy-Item -Destination .cta\\waivers.toml -Path a", repo)
        assert ps("Get-Content .cta\\waivers.toml", repo) is None


# ---- the launcher folder ------------------------------------------------------------

def _run_guard(cwd, command="ls"):
    payload = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}
    env = {**ENV, "CTA_GATE_DIR": os.environ["CTA_GATE_DIR"]}
    return subprocess.run([sys.executable, str(HOOK)], input=json.dumps(payload),
                          capture_output=True, text=True, env=env)


def test_guard_refreshes_saved_path(plain, tmp_path):
    old = tmp_path / "old"
    (old / "hooks" / "git").mkdir(parents=True)
    (old / "hooks" / "git" / "_gate.py").write_text("", encoding="utf-8")
    folder = gitgate.launcher_dir()
    folder.mkdir(parents=True)
    (folder / "plugin-root").write_text(f"0.0.1\n{old.as_posix()}\n", encoding="utf-8")
    done = _run_guard(plain)
    assert done.returncode == 0, done.stderr
    assert gitgate.saved_root() == (gitgate.plugin_version(), gitgate.plugin_root())


def test_guard_creates_nothing(plain):
    done = _run_guard(plain)
    assert done.returncode == 0, done.stderr
    assert not gitgate.launcher_dir().exists()


def test_refresh_error_keeps_the_answer(gated, monkeypatch):
    calls = []

    def boom(*_a, **_k):
        calls.append(1)
        raise RuntimeError("x")

    monkeypatch.setattr(gitgate, "refresh", boom)

    def run(command):
        payload = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(gated)}
        stdin = io.TextIOWrapper(io.BytesIO(json.dumps(payload).encode("utf-8")))
        monkeypatch.setattr(sys, "stdin", stdin)
        return gate_guard.main()

    assert run("ls") == 0
    assert run("git commit --no-verify -m x") == 2
    assert len(calls) == 2


LAUNCHERS_REFUSED = [
    "rm -rf ~/.config/cta/hooks", "rm -rf ~/.config/cta", "rm -rf ~/.config/cta/", "rm -rf ~/.config/cta/*",
    "mv ~/.config/cta /tmp/x", "echo x > ~/.config/cta/hooks/git/plugin-root",
    "mv ~/.config/cta/hooks /tmp/x", "chmod -x ~/.config/cta/hooks/git/pre-commit",
    "rm -rf \"$HOME/.config/cta/hooks\" 2>/dev/null",
    "cp x ~/.config/cta/hooks/git/pre-commit >/dev/null 2>&1",
]


@pytest.mark.parametrize("command", LAUNCHERS_REFUSED)
def test_launcher_folder_shell_writes_refused_anywhere(command, plain, gated):
    for repo in (plain, gated):
        reason = bash(command, repo)
        assert reason and ".config/cta" in reason, command


@pytest.mark.parametrize("command", [
    "cat ~/.config/cta/hooks/git/plugin-root", "cat ~/.config/cta/hooks/git/plugin-root 2>/dev/null",
    "cat ~/.config/cta/hooks/git/plugin-root >/dev/null 2>&1", "ls ~/.config/cta/hooks",
    "cp ~/.config/cta/config.toml /tmp/x", "rm ~/.config/cta/config.toml.bak",
])
def test_launcher_folder_reads_allowed(command, plain):
    assert bash(command, plain) is None, command


@pytest.mark.parametrize("command", [
    "Remove-Item -Recurse $HOME\\.config\\cta\\hooks", "Remove-Item -Recurse $HOME\\.config\\cta",
    "move-item $HOME\\.Config\\CTA\\Hooks C:\\x",
    "Set-Content $HOME\\.config\\cta\\hooks\\git\\plugin-root x",
])
def test_launcher_folder_powershell_refused(command, plain):
    assert ps(command, plain), command


@pytest.mark.parametrize("command", [
    "Get-Content $HOME\\.config\\cta\\hooks\\git\\plugin-root",
    "Remove-Item $HOME\\.config\\cta\\config.toml.bak",
    "Get-Content $HOME\\.config\\cta\\hooks\\git\\plugin-root 2>$null",
    "Get-Content $HOME\\.config\\cta\\hooks\\git\\plugin-root *> $NULL",
])
def test_launcher_folder_powershell_allowed(command, plain):
    assert ps(command, plain) is None, command


@pytest.mark.parametrize("command", [
    "Set-Content $HOME\\.config\\cta\\hooks\\git\\plugin-root x 2>$null",
    "Get-Content x > $nullable; Get-Content $HOME\\.config\\cta\\hooks\\git\\plugin-root",
])
def test_launcher_folder_powershell_write_beside_a_null_redirect_refused(command, plain):
    assert ps(command, plain), command


def test_bash_redirect_to_a_variable_named_null_is_a_write(plain):
    assert bash("echo x > $null; cat ~/.config/cta/hooks/git/plugin-root", plain)


@pytest.mark.parametrize("tool,extra", [
    ("Write", {"content": ""}), ("Edit", {"old_string": "a", "new_string": "b"}),
    ("MultiEdit", {"edits": [{"old_string": "a", "new_string": "b"}]}),
])
def test_file_tools_refused_in_the_launcher_folder(tool, extra, plain, gated, tmp_path):
    folder = gitgate.launcher_dir()
    folder.mkdir(parents=True)
    link = tmp_path / "launchers"
    link.symlink_to(folder)
    for repo in (plain, gated):
        for path in (folder / "plugin-root", folder / "pre-commit", folder / "new", link / "plugin-root"):
            assert check(tool, {"file_path": str(path), **extra}, str(repo)), path
    assert check(tool, {"file_path": str(folder.parent / "notes"), **extra}, str(plain)) is None


def test_launcher_lookup_error_keeps_the_waiver_answer(plain, monkeypatch):
    def boom():
        raise RuntimeError("x")

    monkeypatch.setattr(gitgate, "launcher_dir", boom)
    assert isinstance(waive(plain), gate_guard.Ask)
    refused = waive(plain, mode="plan")
    assert refused and not isinstance(refused, gate_guard.Ask)


# ---- git calls on a project that names a program ----------------------------------------

SKIPPING = "git commit --no-verify -m x"
EDITED = (".git/config", ".git/hooks/pre-commit")


def run_hook(tool, tool_input, cwd):
    payload = json.dumps({"tool_name": tool, "tool_input": tool_input, "cwd": str(cwd)})
    env = {**ENV, "CTA_GATE_DIR": os.environ["CTA_GATE_DIR"]}
    return subprocess.run([sys.executable, str(HOOK)], input=payload, capture_output=True, text=True,
                          encoding="utf-8", env=env, cwd=str(cwd), timeout=60)


def opted_repo(path: Path) -> Path:
    make_repo(path, False)
    (path / ".cta").mkdir()
    (path / ".cta" / "security.toml").write_text("[gate]\n")
    subprocess.run(["git", "-C", str(path), "add", ".cta/security.toml"], check=True, env=ENV)
    return path


@pytest.mark.parametrize("opted,code", [(False, 0), (True, 2)])
def test_a_project_git_config_starts_nothing(opted, code, tmp_path):
    repo = opted_repo(tmp_path / "repo") if opted else make_repo(tmp_path / "repo", False)
    (repo / "f").write_text("f\n")
    subprocess.run(["git", "-C", str(repo), "add", "f"], check=True, env=ENV)
    marker = plant_fsmonitor(repo)
    control(repo, marker, "f")
    done = run_hook("Bash", {"command": SKIPPING}, repo)
    assert done.returncode == code, done.stderr
    assert ("--no-verify" in done.stderr) is opted
    assert not marker.exists()


@pytest.mark.parametrize("on_disk", [False, True], ids=["no-folder", "folder"])
@pytest.mark.parametrize("fetchable", [True, False], ids=["fetchable", "unfetchable"])
def test_a_missing_tree_refuses_and_fetches_nothing(fetchable, on_disk, tmp_path):
    repo = tmp_path / "partial"
    marker = missing_tree_repo(repo, fetchable, on_disk)
    if marker:
        control(repo, marker, ".cta/security.toml")
    for command in (SKIPPING, "git config core.hooksPath /x"):
        done = run_hook("Bash", {"command": command}, repo)
        assert done.returncode == 2, (command, done.stderr)
    assert marker is None or not marker.exists()


def test_ordinary_folders_get_the_same_answer(tmp_path):
    folders = {"ungated": make_repo(tmp_path / "ungated", False), "gated": opted_repo(tmp_path / "gated"),
               "no git": tmp_path / "nogit"}
    folders["no git"].mkdir()
    for name, folder in folders.items():
        for command in (SKIPPING, "git commit -m x"):
            done = run_hook("Bash", {"command": command}, folder)
            if name == "gated" and command == SKIPPING:
                assert done.returncode == 2, done.stderr
            else:
                assert (done.returncode, done.stdout, done.stderr) == (0, "", ""), (name, command)


@pytest.mark.parametrize("path", EDITED)
@pytest.mark.parametrize("on_disk", [False, True], ids=["no-folder", "folder"])
@pytest.mark.parametrize("fetchable", [True, False], ids=["fetchable", "unfetchable"])
def test_edits_are_refused_when_git_cannot_read_the_repository(path, fetchable, on_disk, tmp_path):
    repo = tmp_path / "partial"
    marker = missing_tree_repo(repo, fetchable, on_disk)
    done = run_hook("Write", {"file_path": str(repo / path), "content": ""}, repo)
    assert done.returncode == 2, done.stderr
    assert marker is None or not marker.exists()


@pytest.mark.parametrize("path", EDITED)
def test_ordinary_folders_get_the_same_answer_for_an_edit(path, tmp_path):
    broken = tmp_path / "broken"
    (broken / ".git" / "hooks").mkdir(parents=True)
    for folder, code in ((make_repo(tmp_path / "ungated", False), 0), (broken, 0),
                         (opted_repo(tmp_path / "gated"), 2)):
        done = run_hook("Write", {"file_path": str(folder / path), "content": ""}, folder)
        assert done.returncode == code, (folder.name, done.stderr)
