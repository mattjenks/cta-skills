---
name: doctor
description: Checks that this machine has what the build skills need (uv, git, semgrep, gitleaks, gh, osv-scanner, pip-audit) and offers to install what is missing. Use when asked to "doctor", "check my setup", "what do I need to install" or "is my machine ready"; /build:loop runs it first with --quiet.
argument-hint: "[--quiet]"
---

# Doctor

Checks the setup and, only after one yes, installs what is missing from a fixed list of commands. It reports
facts from `scripts/doctor.py`; it never guesses a package name and never fetches anything.

## 1. uv

Run `uv --version`. If it fails, show the uv installer for this system, say it is shown for the owner to run,
never run by doctor, and **stop**:

- macOS and Linux (`install.sh`): `curl -LsSf https://astral.sh/uv/install.sh | sh`
- Windows (`install.ps1`): `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`

## 2. Check

Run `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/doctor.py"`. It prints one JSON report: `system`,
`package_managers`, `tools` (each with `name`, `found`, `path`, `required`, `install`), `longpaths` and
`missing_required`. `required` is `always` (git, semgrep, gitleaks), `pr` (gh) or `manifests` (osv-scanner,
pip-audit).

## 3. Report

- **Quiet mode** (argument `--quiet`, used by `/build:loop`): print nothing at all when nothing is
  missing. When something is missing, go on to the table below.
- Nothing missing and not quiet (every tool found, and on Windows `longpaths` true): print `doctor: all set`.
- Otherwise print a table of the missing tools: tool, why it is needed, command. Why: `always` tools gate every
  commit and build; `pr` is needed to open the pull request; `manifests` tools scan dependency manifests. The
  command is the tool's `install` field, verbatim.
- Then ask **one question**: install the missing tools that doctor may run? Wait for the answer.
- On a yes, run each allowed command one at a time, then re-run `doctor.py` and print the new result. On a no,
  stop; if `missing_required` is not empty, say the build cannot continue until they are installed.

## 4. What doctor runs

Doctor runs only commands that start with `brew install`, `winget install`, `scoop install` or
`uv tool install`, taken verbatim from `doctor.py`'s `install` field and only after the yes.

Everything else is shown for the owner to run and never run by doctor: any command with `sudo`, `apt`, `dnf`,
`pacman` or `choco`, the uv installer, and every `download <tool>: <url>` line. Doctor never fetches a URL or a
release binary, and never runs `npm`; `install Node.js (npm)` is advice, not a command.

## 5. Windows long paths

On Windows with `longpaths` false, offer `git config --global core.longpaths true` with one line of reason:
build folders can pass Windows' 260-character path limit. Run it only on a yes. Off Windows `longpaths` is null;
say nothing about it.
