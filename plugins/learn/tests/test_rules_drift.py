import os
import subprocess
from datetime import date, timedelta
from pathlib import Path

import learn_config
import rules_drift
from rules_drift import ScopeFile


def init_repo(path: Path, origin: str | None = None) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(path)], check=True)
    if origin:
        subprocess.run(["git", "-C", str(path), "remote", "add", "origin", origin], check=True)
    return path


def write(path: Path, text: str = "x\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def commit_on(repo: Path, when: date) -> None:
    stamp = f"{when.isoformat()}T12:00:00+0000"
    env = {**os.environ, "GIT_COMMITTER_DATE": stamp, "GIT_AUTHOR_DATE": stamp}
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, env=env)
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com",
                    "commit", "-q", "--allow-empty", "-m", "c"], check=True, env=env)


def make_cfg(kb=None, repos=(), **kw):
    return learn_config.LearnConfig(kb=kb, repos=tuple(repos), **kw)


def rel(files, root):
    return [f.path.relative_to(root).as_posix() for f in files]


def test_scope_files_lists_rules_and_skills(tmp_path):
    repo = init_repo(tmp_path / "r")
    for p in ("CLAUDE.md", "AGENTS.md", ".claude/rules/a.md", "skills/x/SKILL.md",
              "skills/x/references/r.md", "plugins/p/skills/y/SKILL.md"):
        write(repo / p)
    files, notes = rules_drift.scope_files(make_cfg(repos=[repo]))
    assert rel(files, repo) == [".claude/rules/a.md", "AGENTS.md", "CLAUDE.md",
                                "plugins/p/skills/y/SKILL.md", "skills/x/SKILL.md",
                                "skills/x/references/r.md"]
    assert [f.group for f in files] == ["rules"] * 3 + ["skill"] * 3
    assert all(f.root == repo and f.size > 0 for f in files)
    assert notes == []


def test_scope_files_includes_kb_claude_and_preferences(tmp_path):
    kb = init_repo(tmp_path / "kb")
    write(kb / "CLAUDE.md")
    write(kb / "PREFERENCES.md")
    write(kb / "other.md")
    files, _ = rules_drift.scope_files(make_cfg(kb=kb))
    assert [f.group for f in files] == ["kb", "kb"]
    assert [f.key for f in files] == ["kb:CLAUDE.md", "kb:PREFERENCES.md"]


def test_scope_files_skips_excluded_owner_repo(tmp_path):
    repo = init_repo(tmp_path / "r", "git@github.com:Corp/x.git")
    write(repo / "CLAUDE.md")
    files, _ = rules_drift.scope_files(make_cfg(repos=[repo], exclude_owners=("Corp",)))
    assert files == []


def test_scope_files_skips_symlinks(tmp_path):
    outside = tmp_path / "outside"
    write(outside / "target.md")
    write(outside / "rules" / "b.md")
    repo = init_repo(tmp_path / "r")
    (repo / "CLAUDE.md").symlink_to(outside / "target.md")
    (repo / ".claude").mkdir()
    (repo / ".claude" / "rules").symlink_to(outside / "rules")
    files, _ = rules_drift.scope_files(make_cfg(repos=[repo]))
    assert files == []


def test_scope_files_tolerates_missing_and_non_git_repo(tmp_path):
    plain = tmp_path / "plain"
    write(plain / "CLAUDE.md")
    files, notes = rules_drift.scope_files(make_cfg(repos=[tmp_path / "missing", plain]))
    assert [f.key for f in files] == ["local:plain:CLAUDE.md"]
    assert notes == []
    assert rules_drift.scope_files(make_cfg(kb=tmp_path / "nokb")) == ([], [])


def test_scope_files_skips_oversize_file_with_note(tmp_path):
    repo = init_repo(tmp_path / "r")
    write(repo / "CLAUDE.md", "a" * (rules_drift.MAX_FILE + 1))
    write(repo / "AGENTS.md", "a" * rules_drift.MAX_FILE)
    files, notes = rules_drift.scope_files(make_cfg(repos=[repo]))
    assert rel(files, repo) == ["AGENTS.md"]
    assert notes == ["CLAUDE.md is over 256 KB; skipped"]


def test_scope_files_sanitizes_notes_and_keys(tmp_path):
    repo = init_repo(tmp_path / "r")
    write(repo / "skills" / "bad\nname\x07" / "SKILL.md")
    write(repo / "skills" / "big\nname\x07" / "SKILL.md", "a" * (rules_drift.MAX_FILE + 1))
    files, notes = rules_drift.scope_files(make_cfg(repos=[repo]))
    assert len(files) == 1 and len(notes) == 1
    text = files[0].key + notes[0]
    assert not any(ord(c) < 32 or 127 <= ord(c) <= 159 for c in text)


def test_scope_files_dedupes_kb_listed_as_repo(tmp_path):
    kb = init_repo(tmp_path / "kb")
    write(kb / "CLAUDE.md")
    files, notes = rules_drift.scope_files(make_cfg(kb=kb, repos=[kb]))
    assert [f.key for f in files] == ["kb:CLAUDE.md"]
    assert notes == []


def test_keys_stable_across_folder_move(tmp_path):
    repo = init_repo(tmp_path / "one", "git@github.com:owner/name.git")
    write(repo / "CLAUDE.md")
    first, _ = rules_drift.scope_files(make_cfg(repos=[repo]))
    moved = tmp_path / "two"
    repo.rename(moved)
    second, _ = rules_drift.scope_files(make_cfg(repos=[moved]))
    assert [f.key for f in first] == [f.key for f in second] == ["repo:owner/name:CLAUDE.md"]


def test_keys_never_collide(tmp_path):
    kb = init_repo(tmp_path / "kbroot")
    write(kb / "CLAUDE.md")
    named_kb = init_repo(tmp_path / "x" / "kb")
    write(named_kb / "CLAUDE.md")
    a = init_repo(tmp_path / "a" / "proj")
    b = init_repo(tmp_path / "b" / "proj")
    write(a / "CLAUDE.md")
    write(b / "CLAUDE.md")
    files, notes = rules_drift.scope_files(make_cfg(kb=kb, repos=[named_kb, a, b]))
    keys = [f.key for f in files]
    assert len(keys) == len(set(keys)) == 3
    assert notes == ["two repos share the identity local:proj; the second is skipped"]


def test_keys_include_relative_path(tmp_path):
    repo = init_repo(tmp_path / "r")
    write(repo / "skills/x/SKILL.md")
    write(repo / "skills/y/SKILL.md")
    files, _ = rules_drift.scope_files(make_cfg(repos=[repo]))
    assert [f.key for f in files] == ["local:r:skills/x/SKILL.md", "local:r:skills/y/SKILL.md"]


def sf(tmp_path, name, root=None):
    root = root or tmp_path
    return ScopeFile(root / name, "rules", 1, root, f"local:r:{name}")


TODAY = date(2026, 6, 30)


def test_select_never_checked_is_due(tmp_path):
    repo = init_repo(tmp_path / "r")
    commit_on(repo, TODAY - timedelta(days=30))
    files = [sf(tmp_path, "a.md", repo)]
    due, over = rules_drift.select(files, {}, TODAY)
    assert due == files and over == []


def test_select_skips_unchanged_checked_repo(tmp_path):
    repo = init_repo(tmp_path / "r")
    commit_on(repo, TODAY - timedelta(days=30))
    files = [sf(tmp_path, "a.md", repo)]
    due, over = rules_drift.select(files, {files[0].key: "2026-06-01"}, TODAY)
    assert due == [] and over == []


def test_select_includes_recently_changed_repo(tmp_path):
    repo = init_repo(tmp_path / "r")
    commit_on(repo, TODAY - timedelta(days=2))
    files = [sf(tmp_path, "a.md", repo), sf(tmp_path, "b.md", repo)]
    checked = {f.key: "2026-06-01" for f in files}
    due, _ = rules_drift.select(files, checked, TODAY)
    assert due == files


def test_select_all_ignores_window(tmp_path):
    repo = init_repo(tmp_path / "r")
    commit_on(repo, TODAY - timedelta(days=30))
    files = [sf(tmp_path, "a.md", repo)]
    due, _ = rules_drift.select(files, {files[0].key: "2026-06-01"}, TODAY, all_files=True)
    assert due == files


def test_select_caps_at_40_stalest_first(tmp_path):
    files = [sf(tmp_path, f"f{i:02}.md") for i in range(45)]
    checked = {f.key: (date(2026, 1, 1) + timedelta(days=i)).isoformat() for i, f in enumerate(files)}
    due, over = rules_drift.select(list(reversed(files)), checked, TODAY, all_files=True)
    assert [f.key for f in due] == [f.key for f in files[:40]]
    assert over == [f.key for f in files[40:]]


def test_select_is_deterministic(tmp_path):
    files = [sf(tmp_path, n) for n in ("c.md", "a.md", "b.md")]
    one, _ = rules_drift.select(files, {}, TODAY)
    two, _ = rules_drift.select(list(reversed(files)), {}, TODAY)
    assert one == two
    assert [f.key for f in one] == sorted(f.key for f in files)


def test_changed_since_false_for_non_git(tmp_path):
    assert rules_drift.changed_since(tmp_path, TODAY) is False
