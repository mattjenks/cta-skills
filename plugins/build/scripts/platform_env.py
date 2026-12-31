# /// script
# requires-python = ">=3.12"
# ///
"""Platform facts for the build plugin: system, package managers, install folders, tool lookup.

Stdlib only. Everything here is detected, never configured. Install folders are appended to PATH
(never prepended), so the existing PATH always wins. Tool lookup never resolves from the current
directory, an empty PATH entry or `.`.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

RELEASES = {
    "gitleaks": "https://github.com/gitleaks/gitleaks/releases",
    "osv-scanner": "https://github.com/google/osv-scanner/releases",
}

_MANAGERS = {
    "macos": ["brew"],
    "windows": ["winget", "scoop", "choco"],
    "linux": ["brew", "apt", "dnf", "pacman"],
}

_UV_SH = "curl -LsSf https://astral.sh/uv/install.sh | sh"
_UV_PS = 'powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"'

# tool -> {"<systems>/<manager>": command}. Systems are joined with "|"; "*" stands for any system
# or any manager; the manager "none" is the column used when no listed manager covers the tool.
_TABLE: dict[str, dict[str, str]] = {
    "semgrep": {
        "macos/brew": "brew install semgrep",
        "*/*": "uv tool install semgrep",
    },
    "gitleaks": {
        "macos|linux/brew": "brew install gitleaks",
        "windows/winget": "winget install --id Gitleaks.Gitleaks -e",
        "windows/choco": "choco install gitleaks",
        "linux/pacman": "sudo pacman -S gitleaks",
        "*/none": f"download gitleaks: {RELEASES['gitleaks']}",
    },
    "osv-scanner": {
        "macos|linux/brew": "brew install osv-scanner",
        "windows/winget": "winget install --id Google.OSVScanner -e",
        "windows/scoop": "scoop install osv-scanner",
        "linux/pacman": "sudo pacman -S osv-scanner",
        "*/none": f"download osv-scanner: {RELEASES['osv-scanner']}",
    },
    "pip-audit": {"*/*": "uv tool install pip-audit"},
    "gh": {
        "macos|linux/brew": "brew install gh",
        "windows/winget": "winget install --id GitHub.cli -e",
        "windows/scoop": "scoop install gh",
        "windows/choco": "choco install gh",
        "linux/apt": "sudo apt install gh",
        "linux/dnf": "sudo dnf install gh",
        "linux/pacman": "sudo pacman -S github-cli",
        "*/none": "download gh: https://cli.github.com",
    },
    "git": {
        "macos|linux/brew": "brew install git",
        "windows/winget": "winget install --id Git.Git -e",
        "windows/scoop": "scoop install git",
        "windows/choco": "choco install git",
        "linux/apt": "sudo apt install git",
        "linux/dnf": "sudo dnf install git",
        "linux/pacman": "sudo pacman -S git",
        "*/none": "download git: https://git-scm.com/downloads",
    },
    "npm": {"*/*": "install Node.js (npm)"},
    "uv": {"macos|linux/*": _UV_SH, "windows/*": _UV_PS},
}


def _expand(rows: dict[str, str]) -> dict[tuple[str, str], str]:
    out: dict[tuple[str, str], str] = {}
    for key, command in rows.items():
        systems, manager = key.rsplit("/", 1)
        for name in systems.split("|"):
            out[(name, manager)] = command
    return out


_EXPANDED = {tool: _expand(rows) for tool, rows in _TABLE.items()}


def system() -> str:
    if sys.platform == "darwin":
        return "macos"
    if sys.platform in ("win32", "cygwin"):
        return "windows"
    return "linux"


def which(name: str, env: dict | None = None, allow_batch: bool = False) -> str | None:
    """Absolute path of `name` found only in the absolute PATH folders, never the cwd."""
    path = augment_path(env)["PATH"]
    dirs = [d for d in path.split(os.pathsep) if d and os.path.isabs(d)]
    if not dirs:
        return None
    if system() != "windows":
        return shutil.which(name, path=os.pathsep.join(dirs))
    suffixes = (".exe", ".com") + ((".bat", ".cmd") if allow_batch else ())
    saved = {k: os.environ.get(k) for k in ("NoDefaultCurrentDirectoryInExePath", "PATHEXT")}
    os.environ["NoDefaultCurrentDirectoryInExePath"] = "1"
    os.environ["PATHEXT"] = ";".join(s.upper() for s in suffixes)
    try:
        found = shutil.which(name, path=os.pathsep.join(dirs))
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
    if not found:
        return None
    allowed = {os.path.normcase(os.path.normpath(d)) for d in dirs}
    parent = os.path.normcase(os.path.normpath(os.path.dirname(found)))
    if parent not in allowed or not found.lower().endswith(suffixes):
        return None
    return os.path.abspath(found)


_which = which


def package_managers(which=None) -> list[str]:
    finder = which if which is not None else _which
    return [m for m in _MANAGERS[system()] if finder(m)]


def install_dirs() -> list[Path]:
    if system() == "windows":
        entries = [
            ("USERPROFILE", (".local", "bin")),
            ("LOCALAPPDATA", ("Microsoft", "WinGet", "Links")),
            ("USERPROFILE", ("scoop", "shims")),
            ("ProgramData", ("chocolatey", "bin")),
        ]
        dirs = []
        for var, parts in entries:
            base = os.environ.get(var)
            if base:
                dirs.append(Path(base, *parts))
        return dirs
    home = Path.home()
    return [
        home / ".local" / "bin",
        home / ".cargo" / "bin",
        Path("/opt/homebrew/bin"),
        Path("/usr/local/bin"),
        Path("/home/linuxbrew/.linuxbrew/bin"),
    ]


def augment_path(env: dict | None = None) -> dict:
    """Copy of env with existing install folders appended to PATH; empty and `.` entries dropped."""
    out = dict(os.environ if env is None else env)
    entries = [e for e in out.get("PATH", "").split(os.pathsep) if e and e != "."]
    seen = {os.path.normcase(os.path.normpath(e)) for e in entries}
    for directory in install_dirs():
        text = str(directory)
        key = os.path.normcase(os.path.normpath(text))
        if key not in seen and directory.is_dir():
            entries.append(text)
            seen.add(key)
    out["PATH"] = os.pathsep.join(entries)
    return out


def git_sh() -> str | None:
    """Git for Windows' own sh.exe (Windows only), else any sh on PATH."""
    if system() != "windows":
        return None
    git = which("git") or "git"
    try:
        done = subprocess.run(
            [git, "--exec-path"], capture_output=True, text=True, encoding="utf-8", check=False
        )
        text = done.stdout.strip()
    except OSError:
        text = ""
    if text:
        try:
            candidate = Path(text).parents[2] / "usr" / "bin" / "sh.exe"
        except IndexError:
            candidate = None
        if candidate is not None and candidate.is_file():
            return str(candidate)
    return which("sh")


def install_command(tool: str, managers: list[str] | None = None) -> str:
    rows = _EXPANDED[tool]
    name = system()
    for manager in package_managers() if managers is None else managers:
        for key in ((name, manager), (name, "*"), ("*", manager)):
            if key in rows:
                return rows[key]
    for key in ((name, "none"), ("*", "none"), (name, "*"), ("*", "*")):
        if key in rows:
            return rows[key]
    raise KeyError(tool)


def install_hint(tools: list[str], managers: list[str] | None = None) -> str:
    managers = package_managers() if managers is None else managers
    parts: list[str] = []
    brew_at: int | None = None
    brew_names: list[str] = []
    for tool in tools:
        command = install_command(tool, managers)
        prefix = "brew install "
        if command.startswith(prefix) and " " not in command[len(prefix):]:
            if brew_at is None:
                brew_at = len(parts)
                parts.append("")
            brew_names.append(command[len(prefix):])
        else:
            parts.append(command)
    if brew_at is not None:
        parts[brew_at] = prefix + " ".join(brew_names)
    return "; ".join(parts)


def _leave_own_python_off_path() -> None:
    """Take the virtual environment this process runs in off PATH.

    `uv tool run` puts that environment first on PATH. The repo's own hook must find the `python` its owner has.
    This changes PATH in place: on Windows a copied environment would give the hook upper-case names."""
    if sys.prefix == sys.base_prefix:
        return
    own = os.path.join(sys.prefix, "Scripts" if system() == "windows" else "bin")
    key = os.path.normcase(os.path.realpath(own))
    os.environ["PATH"] = os.pathsep.join(e for e in os.environ.get("PATH", "").split(os.pathsep)
                                         if not e or os.path.normcase(os.path.realpath(e)) != key)


def run_hook(path: Path, args: list[str]) -> int:
    """Run the repo's own hook. It changes this process's PATH, so call it last."""
    _leave_own_python_off_path()
    if system() == "windows":
        sh = git_sh()
        if not sh:
            raise FileNotFoundError("sh")
        return subprocess.run([sh, str(path), *args]).returncode
    return subprocess.run([str(path), *args]).returncode


if system() == "windows":
    os.environ.setdefault("NoDefaultCurrentDirectoryInExePath", "1")
