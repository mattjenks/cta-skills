# /// script
# requires-python = ">=3.12"
# ///
"""Setup check for the build plugin: which tools are present, what to install, long-paths on Windows.

Stdlib only. Prints one JSON report and exits 0 when no always-required tool is missing, 1 otherwise.
It only reports; the /build:doctor skill decides what to run, and only from each tool's `install` field.
"""

import json
import subprocess
import sys

import platform_env

TOOLS = (
    ("git", "always"),
    ("semgrep", "always"),
    ("gitleaks", "always"),
    ("gh", "pr"),
    ("osv-scanner", "manifests"),
    ("pip-audit", "manifests"),
)


def _git_config() -> str:
    git = platform_env.which("git")
    if not git:
        return ""
    try:
        done = subprocess.run(
            [git, "config", "--global", "--get", "core.longpaths"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
        )
    except OSError:
        return ""
    return done.stdout


def report(which=None, git_config=None) -> dict:
    finder = which if which is not None else platform_env.which
    managers = platform_env.package_managers(finder)
    tools = []
    for name, required in TOOLS:
        path = finder(name)
        tools.append({
            "name": name,
            "found": bool(path),
            "path": path or None,
            "required": required,
            "install": platform_env.install_command(name, managers),
        })
    longpaths = None
    if platform_env.system() == "windows":
        read = git_config if git_config is not None else _git_config
        longpaths = read().strip() == "true"
    return {
        "system": platform_env.system(),
        "package_managers": managers,
        "tools": tools,
        "longpaths": longpaths,
        "missing_required": [t["name"] for t in tools if not t["found"] and t["required"] == "always"],
    }


def main(argv=None, which=None, git_config=None) -> int:
    rep = report(which=which, git_config=git_config)
    print(json.dumps(rep))
    return 1 if rep["missing_required"] else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
