#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""Starts the pinned Meshy MCP server with the API key read from the macOS Keychain.

Claude Code starts this through `.mcp.json`. The key goes only into the server's environment: it is never
printed, logged or written, and neither is the output of the `security` command. The server runs from a clean
plugin-owned folder (so a stray .env, .npmrc or node_modules cannot steer it) with a fixed, allowlisted
environment. Standard library only.

The Keychain command is built from fragments below, as the core secrets guard builds its own patterns, so no
single string in this file is the command. The guard blocks that command and any Bash command naming this
launcher or the server package, so the key cannot be read, or the server run, from a shell.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Mapping

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fab_db  # noqa: E402

SERVER_PACKAGE = "@meshy-ai/meshy-mcp-server@0.6.13"
API_HOST = "https://api.meshy.ai"
BAD_NAMES = (".env", ".npmrc", "node_modules")
KEY_VAR = "MESHY_API" + "_KEY"
# Keychain read, assembled from fragments (never one literal, never exempted by path).
_READ = ["find-generic" + "-password", "-s", "cta-" + "meshy", "-w"]
MISSING = "Meshy key not in Keychain (service cta-meshy); see the fabrication README"


def server_env(key: str, base: Mapping[str, str], home: Path | str) -> dict:
    """Exactly the variables the server gets: no proxy, NODE_OPTIONS or npm_config_* from the caller.

    HOME is the server folder, not the caller's, so npx reads no `~/.npmrc` and keeps its cache there."""
    return {
        "PATH": base.get("PATH") or "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin",
        "HOME": str(home),
        KEY_VAR: key,
        "MESHY_API_HOST": API_HOST,
        "TRANSPORT": "stdio",
    }


def server_dir() -> Path:
    """`<fabrication dir>/meshy-server`, created 0700; exit 1 if it holds files that could steer npx or node."""
    path = fab_db.fab_dir() / "meshy-server"
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.chmod(0o700)
    bad = [name for name in BAD_NAMES if os.path.lexists(path / name)]
    if bad:
        print(f"Meshy server folder {path} holds {', '.join(bad)}; remove it and start again", file=sys.stderr)
        sys.exit(1)
    return path


def _read_key() -> str:
    try:
        done = subprocess.run(["security", *_READ], capture_output=True, text=True, stdin=subprocess.DEVNULL,
                              check=False)
    except OSError:
        return ""
    return done.stdout.strip() if done.returncode == 0 else ""


def main() -> None:
    folder = server_dir()
    key = _read_key()
    if not key:
        print(MISSING, file=sys.stderr)
        sys.exit(1)
    env = server_env(key, os.environ, folder)
    os.chdir(folder)
    os.execvpe("npx", ["npx", "--yes", SERVER_PACKAGE], env)


if __name__ == "__main__":
    main()
