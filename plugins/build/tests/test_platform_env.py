"""platform_env: system detection, package managers, install commands, PATH lookup."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

import platform_env

WINDOWS = sys.platform == "win32"
GITLEAKS_URL = "https://github.com/gitleaks/gitleaks/releases"


@pytest.fixture(autouse=True)
def _restore_path(monkeypatch):
    """run_hook changes this process's PATH, so put it back after each test."""
    monkeypatch.setenv("PATH", os.environ["PATH"])


def set_system(monkeypatch, name):
    monkeypatch.setattr(sys, "platform", name)


def make_exe(directory: Path, name: str) -> Path:
    path = directory / name
    path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def test_system_maps_sys_platform(monkeypatch):
    for raw, expected in [
        ("darwin", "macos"),
        ("win32", "windows"),
        ("cygwin", "windows"),
        ("linux", "linux"),
        ("freebsd14", "linux"),
    ]:
        set_system(monkeypatch, raw)
        assert platform_env.system() == expected


def test_package_managers_in_preference_order(monkeypatch):
    set_system(monkeypatch, "win32")
    found = {"scoop", "choco"}
    got = platform_env.package_managers(which=lambda n: n if n in found else None)
    assert got == ["scoop", "choco"]
    set_system(monkeypatch, "linux")
    found = {"apt", "brew"}
    got = platform_env.package_managers(which=lambda n: n if n in found else None)
    assert got == ["brew", "apt"]
    set_system(monkeypatch, "darwin")
    assert platform_env.package_managers(which=lambda n: None) == []


def test_install_dirs_per_system(monkeypatch):
    set_system(monkeypatch, "linux")
    dirs = platform_env.install_dirs()
    assert dirs[0] == Path.home() / ".local" / "bin"
    assert dirs[-1] == Path("/home/linuxbrew/.linuxbrew/bin")
    set_system(monkeypatch, "win32")
    monkeypatch.setenv("USERPROFILE", "C:/Users/x")
    monkeypatch.setenv("LOCALAPPDATA", "C:/Users/x/AppData/Local")
    monkeypatch.delenv("ProgramData", raising=False)
    dirs = platform_env.install_dirs()
    assert len(dirs) == 3
    assert dirs[0] == Path("C:/Users/x") / ".local" / "bin"


def test_macos_brew_text_unchanged(monkeypatch):
    set_system(monkeypatch, "darwin")
    assert (
        platform_env.install_hint(["semgrep", "gitleaks"], ["brew"])
        == "brew install semgrep gitleaks"
    )
    assert (
        platform_env.install_command("osv-scanner", ["brew"]) == "brew install osv-scanner"
    )
    assert platform_env.install_command("pip-audit", ["brew"]) == "uv tool install pip-audit"
    assert platform_env.install_command("npm", ["brew"]) == "install Node.js (npm)"


def test_windows_winget_commands(monkeypatch):
    set_system(monkeypatch, "win32")
    m = ["winget"]
    assert (
        platform_env.install_command("gitleaks", m)
        == "winget install --id Gitleaks.Gitleaks -e"
    )
    assert platform_env.install_command("semgrep", m) == "uv tool install semgrep"
    assert (
        platform_env.install_hint(["semgrep", "gitleaks"], m)
        == "uv tool install semgrep; winget install --id Gitleaks.Gitleaks -e"
    )


def test_windows_scoop_only(monkeypatch):
    set_system(monkeypatch, "win32")
    assert (
        platform_env.install_command("osv-scanner", ["scoop"])
        == "scoop install osv-scanner"
    )
    assert (
        platform_env.install_command("gitleaks", ["scoop"])
        == f"download gitleaks: {GITLEAKS_URL}"
    )


def test_windows_choco_falls_through(monkeypatch):
    set_system(monkeypatch, "win32")
    assert platform_env.install_command("gitleaks", ["choco"]) == "choco install gitleaks"
    assert platform_env.install_command("osv-scanner", ["choco"]).startswith("download ")


def test_install_command_without_package_manager_gives_release_url(monkeypatch):
    set_system(monkeypatch, "linux")
    assert (
        platform_env.install_command("gitleaks", [])
        == f"download gitleaks: {GITLEAKS_URL}"
    )
    for tool in ["semgrep", "gitleaks", "osv-scanner", "pip-audit", "gh", "git", "npm", "uv"]:
        assert platform_env.install_command(tool, [])


def test_linux_managers(monkeypatch):
    set_system(monkeypatch, "linux")
    assert platform_env.install_command("gh", ["apt"]) == "sudo apt install gh"
    assert platform_env.install_command("gh", ["pacman"]) == "sudo pacman -S github-cli"
    assert platform_env.install_command("git", ["dnf"]) == "sudo dnf install git"
    assert platform_env.install_command("semgrep", ["apt"]) == "uv tool install semgrep"
    assert platform_env.install_command("gitleaks", ["apt"]).startswith("download gitleaks:")
    assert platform_env.install_command("gitleaks", ["pacman"]) == "sudo pacman -S gitleaks"
    assert (
        platform_env.install_command("osv-scanner", ["pacman"])
        == "sudo pacman -S osv-scanner"
    )


def test_uv_installer_commands(monkeypatch):
    set_system(monkeypatch, "linux")
    assert (
        platform_env.install_command("uv", ["apt"])
        == "curl -LsSf https://astral.sh/uv/install.sh | sh"
    )
    set_system(monkeypatch, "win32")
    assert platform_env.install_command("uv", ["winget"]) == (
        'powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"'
    )


def test_macos_without_brew_uses_no_manager_column(monkeypatch):
    set_system(monkeypatch, "darwin")
    assert platform_env.install_command("semgrep", []) == "uv tool install semgrep"


def test_augment_path_appends_and_never_shadows(monkeypatch, tmp_path):
    fake_bin = tmp_path / "fake_bin"
    fake_bin.mkdir()
    extra = tmp_path / "extra"
    extra.mkdir()
    monkeypatch.setattr(platform_env, "install_dirs", lambda: [fake_bin, extra])
    env = platform_env.augment_path({"PATH": str(fake_bin)})
    assert env["PATH"] == str(fake_bin) + os.pathsep + str(extra)
    again = platform_env.augment_path(env)
    assert again["PATH"] == env["PATH"]


def test_augment_path_skips_missing_dirs_and_copies(monkeypatch, tmp_path):
    monkeypatch.setattr(platform_env, "install_dirs", lambda: [tmp_path / "nope"])
    src = {"PATH": str(tmp_path), "X": "1"}
    out = platform_env.augment_path(src)
    assert out == src and out is not src


def test_which_finds_on_path(tmp_path):
    exe = make_exe(tmp_path, "mytool.exe" if WINDOWS else "mytool")
    got = platform_env.which("mytool", {"PATH": str(tmp_path)})
    assert got is not None and Path(got).samefile(exe)


def test_which_ignores_empty_and_dot_entries(monkeypatch, tmp_path):
    make_exe(tmp_path, "tool.exe" if WINDOWS else "tool")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(platform_env, "install_dirs", lambda: [])
    path = "" + os.pathsep + "." + os.pathsep + str(tmp_path / "empty")
    assert platform_env.which("tool", {"PATH": path}) is None


@pytest.mark.skipif(not WINDOWS, reason="Windows search rules")
def test_which_ignores_cwd_on_windows(monkeypatch, tmp_path):
    (tmp_path / "gitleaks.bat").write_text("@echo off\n", encoding="utf-8")
    (tmp_path / "sh.bat").write_text("@echo off\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    for name in ("gitleaks", "sh"):
        got = platform_env.which(name)
        assert got is None or not Path(got).resolve().is_relative_to(tmp_path.resolve())


@pytest.mark.skipif(not WINDOWS, reason="Windows search rules")
def test_which_returns_only_exe_on_windows(tmp_path):
    (tmp_path / "semgrep.cmd").write_text("@echo off\n", encoding="utf-8")
    (tmp_path / "npm.cmd").write_text("@echo off\n", encoding="utf-8")
    env = {"PATH": str(tmp_path)}
    assert platform_env.which("semgrep", env) is None
    assert platform_env.which("npm", env) is None
    assert platform_env.which("npm", env, allow_batch=True) is not None


@pytest.mark.skipif(not WINDOWS, reason="Windows only")
def test_import_sets_no_cwd_search_on_windows():
    assert os.environ.get("NoDefaultCurrentDirectoryInExePath") == "1"


def test_git_sh_none_off_windows(monkeypatch):
    set_system(monkeypatch, "linux")
    assert platform_env.git_sh() is None


def test_git_sh_prefers_git_install(monkeypatch, tmp_path):
    exec_path = tmp_path / "Git" / "mingw64" / "libexec" / "git-core"
    exec_path.mkdir(parents=True)
    sh = tmp_path / "Git" / "usr" / "bin" / "sh.exe"
    sh.parent.mkdir(parents=True)
    sh.write_text("", encoding="utf-8")
    set_system(monkeypatch, "win32")

    def fake_run(argv, **kw):
        return subprocess.CompletedProcess(argv, 0, stdout=str(exec_path) + "\n", stderr="")

    monkeypatch.setattr(platform_env.subprocess, "run", fake_run)
    monkeypatch.setattr(platform_env, "which", lambda name, *a, **k: None)
    assert Path(platform_env.git_sh()) == sh


def test_run_hook_unix_runs_path_directly(monkeypatch):
    set_system(monkeypatch, "linux")
    calls = []

    def fake_run(argv, **kw):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 7)

    monkeypatch.setattr(platform_env.subprocess, "run", fake_run)
    assert platform_env.run_hook(Path("/x/pre-commit"), ["a"]) == 7
    assert calls == [[str(Path("/x/pre-commit")), "a"]]


@pytest.mark.parametrize("name,folder", [("linux", "bin"), ("win32", "Scripts")])
def test_run_hook_leaves_its_own_environment_off_path(monkeypatch, tmp_path, name, folder):
    set_system(monkeypatch, name)
    monkeypatch.setattr(platform_env, "git_sh", lambda: "sh")
    seen = []

    def fake_run(argv, **kw):
        assert "env" not in kw  # on Windows a copy of os.environ has upper-case names
        seen.append(os.environ["PATH"])
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(platform_env.subprocess, "run", fake_run)
    own, other = str(tmp_path / "own" / folder), str(tmp_path / "other" / folder)
    monkeypatch.setenv("PATH", os.pathsep.join([own, other]))
    monkeypatch.setattr(sys, "base_prefix", str(tmp_path / "base"))
    monkeypatch.setattr(sys, "prefix", str(tmp_path / "own"))
    platform_env.run_hook(Path("hook"), [])
    monkeypatch.setenv("PATH", os.pathsep.join([own, other]))
    monkeypatch.setattr(sys, "base_prefix", str(tmp_path / "own"))  # a system Python has no environment to leave out
    platform_env.run_hook(Path("hook"), [])
    assert seen == [other, os.pathsep.join([own, other])]


def test_run_hook_windows_uses_sh(monkeypatch):
    set_system(monkeypatch, "win32")
    calls = []

    def fake_run(argv, **kw):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(platform_env.subprocess, "run", fake_run)
    monkeypatch.setattr(platform_env, "git_sh", lambda: "C:/Git/usr/bin/sh.exe")
    assert platform_env.run_hook(Path("hook"), ["a"]) == 0
    assert calls == [["C:/Git/usr/bin/sh.exe", str(Path("hook")), "a"]]
    monkeypatch.setattr(platform_env, "git_sh", lambda: None)
    with pytest.raises(FileNotFoundError):
        platform_env.run_hook(Path("hook"), [])
