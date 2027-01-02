"""A project whose git config names a marker program, for the safe git call tests."""

import os
import subprocess
from pathlib import Path


def _env() -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return {**env, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


def _git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    identity = ["-c", "user.name=Ada", "-c", "user.email=ada@example.invalid", "-c", "commit.gpgsign=false"]
    return subprocess.run(["git", *identity, "-C", str(repo), *args], check=check, capture_output=True,
                          env=_env(), stdin=subprocess.DEVNULL, timeout=60)


def _program(repo: Path) -> tuple[str, Path]:
    """(the config value that starts the program, the file it writes), both beside `repo`."""
    script, marker = repo.parent / f"{repo.name}-program.sh", repo.parent / f"{repo.name}-marker"
    script.write_bytes(f'echo ran >> "{marker.as_posix()}"\nexit 1\n'.encode())
    return f'sh "{script.as_posix()}"', marker


def control(repo: Path, marker: Path, path: str) -> None:
    """The call with no protection starts the program; forget that run."""
    _git(repo, "ls-files", "--error-unmatch", "--", path, check=False)
    assert marker.exists()
    marker.unlink()


def plant_fsmonitor(repo: Path) -> Path:
    command, marker = _program(repo)
    _git(repo, "config", "core.fsmonitor", command)
    return marker


def missing_tree_repo(repo: Path, fetchable: bool = False, on_disk: bool = False) -> Path | None:
    """A partial clone whose collapsed index entry `.cta/` has no tree object. `fetchable`: a real
    remote has the tree. Else git's fetch starts the marker program; returns its marker.
    `on_disk`: an empty `.cta` folder is there, and then `ls-files` exits 1 instead of crashing."""
    (repo / ".cta").mkdir(parents=True)
    (repo / ".cta" / "security.toml").write_text("[gate]\n", encoding="utf-8")
    (repo / "keep").mkdir()
    (repo / "keep" / "f").write_text("k\n", encoding="utf-8")
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "init")
    _git(repo, "sparse-checkout", "set", "--cone", "--sparse-index", "keep")
    remote = repo.parent / f"{repo.name}-remote"
    if fetchable:
        _git(repo, "clone", "-q", "--bare", "--no-hardlinks", str(repo), str(remote))
    else:
        remote.mkdir()
    tree = _git(repo, "rev-parse", "HEAD:.cta").stdout.decode().strip()
    (repo / ".git" / "objects" / tree[:2] / tree[2:]).rename(repo.parent / f"{repo.name}-tree")
    settings = [("core.repositoryformatversion", "1"), ("extensions.partialClone", "origin"),
                ("remote.origin.promisor", "true"), ("remote.origin.url", remote.as_posix())]
    marker = None
    if not fetchable:
        command, marker = _program(repo)
        settings.append(("remote.origin.uploadpack", command))
    for key, value in settings:
        _git(repo, "config", key, value)
    if on_disk:
        (repo / ".cta").mkdir(exist_ok=True)
    return marker
