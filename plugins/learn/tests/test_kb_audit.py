import json
import subprocess
from pathlib import Path

import kb_audit
import learn_config


def git(repo, *args):
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com",
                    *args], check=True, capture_output=True)


def init_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(path)], check=True)
    return path


def write(path: Path, text: str = "x\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def make_cfg(kb, **kw):
    return learn_config.LearnConfig(kb=kb, **kw)


def test_encode_project():
    assert kb_audit.encode_project(Path("/a/b.c/d")) == "-a-b-c-d"


def test_scope_orders_groups(tmp_path):
    kb = tmp_path / "kb"
    persona = write(tmp_path / "persona.md")
    ctx = write(tmp_path / "ctx.md")
    write(kb / "CLAUDE.md")
    write(kb / "MEMORY.md")
    write(kb / "priorities" / "a.md")
    root = tmp_path / "projects"
    write(root / kb_audit.encode_project(kb) / "memory" / "m.md")
    cfg = make_cfg(kb, persona=persona, context=(ctx,))
    got = kb_audit.scope(cfg, root)
    assert [f.group for f in got] == ["always", "always", "always", "kb", "kb", "auto"]
    assert got[0].path == persona and got[3].path == kb / "MEMORY.md"
    assert got[0].size == 2


def test_scope_deduplicates_and_skips_missing(tmp_path):
    kb = tmp_path / "kb"
    write(kb / "CLAUDE.md")
    cfg = make_cfg(kb, persona=kb / "CLAUDE.md", context=(tmp_path / "gone.md",))
    got = kb_audit.scope(cfg, tmp_path / "projects")
    assert [f.path for f in got] == [kb / "CLAUDE.md"]


def test_scope_skips_decisions_and_inbox(tmp_path):
    kb = tmp_path / "kb"
    write(kb / "MEMORY.md")
    write(kb / "DECISIONS.md")
    write(kb / "inbox.md")
    cfg = make_cfg(kb, kb_audit_files=("*.md",))
    names = [f.path.name for f in kb_audit.scope(cfg, tmp_path / "p")]
    assert names == ["MEMORY.md"]


def test_scope_skips_excluded_owner_memory(tmp_path):
    kb = tmp_path / "kb"
    kb.mkdir()
    repo = init_repo(tmp_path / "work")
    git(repo, "remote", "add", "origin", "git@github.com:Corp/x.git")
    root = tmp_path / "projects"
    write(root / kb_audit.encode_project(repo) / "memory" / "m.md")
    cfg = make_cfg(kb, repos=(repo,), exclude_owners=("Corp",))
    assert kb_audit.scope(cfg, root) == []


def test_scope_ignores_unmapped_memory_folder(tmp_path):
    kb = tmp_path / "kb"
    kb.mkdir()
    root = tmp_path / "projects"
    write(root / "-some-other-path" / "memory" / "m.md")
    assert kb_audit.scope(make_cfg(kb), root) == []


def test_scope_skips_symlinked_memory(tmp_path):
    kb = tmp_path / "kb"
    kb.mkdir()
    repo = init_repo(tmp_path / "repo")
    outside = write(tmp_path / "outside.md")
    root = tmp_path / "projects"
    mem = root / kb_audit.encode_project(kb) / "memory"
    mem.mkdir(parents=True)
    (mem / "notes.md").symlink_to(outside)
    real = write(tmp_path / "real" / "m.md")
    link_dir = root / kb_audit.encode_project(repo)
    link_dir.mkdir(parents=True)
    (link_dir / "memory").symlink_to(real.parent)
    cfg = make_cfg(kb, repos=(repo,))
    assert kb_audit.scope(cfg, root) == []


def test_scope_skips_symlinked_kb_file(tmp_path):
    kb = tmp_path / "kb"
    kb.mkdir()
    outside = write(tmp_path / "outside.md")
    (kb / "MEMORY.md").symlink_to(outside)
    assert kb_audit.scope(make_cfg(kb), tmp_path / "p") == []


def test_blame_dates_untracked_empty(tmp_path):
    repo = init_repo(tmp_path / "r")
    f = write(repo / "a.md")
    assert kb_audit.blame_dates(f) == {}


def test_blame_dates_tracked(tmp_path):
    repo = init_repo(tmp_path / "r")
    f = write(repo / "a.md", "one\ntwo\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "c")
    dates = kb_audit.blame_dates(f)
    assert set(dates) == {1, 2} and dates[1][:2] == "20"


def test_branch_changed_lists_unmerged_file(tmp_path):
    repo = init_repo(tmp_path / "r")
    write(repo / "areas" / "x.md", "a\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "base")
    git(repo, "checkout", "-q", "-b", "side")
    write(repo / "areas" / "x.md", "b\n")
    git(repo, "commit", "-q", "-am", "edit")
    git(repo, "checkout", "-q", "main")
    assert kb_audit.branch_changed(repo) == {"areas/x.md"}


def test_cli_scope_prints_json(tmp_path, capsys, monkeypatch):
    kb = init_repo(tmp_path / "kb")
    write(kb / "MEMORY.md")
    cfg = make_cfg(kb)
    monkeypatch.setattr(kb_audit, "_load_cfg", lambda path=None: cfg)
    monkeypatch.setattr(kb_audit, "PROJECTS_ROOT", tmp_path / "p")
    assert kb_audit.main(["scope"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["files"][0]["group"] == "kb" and out["files"][0]["dates"] == {}
    assert out["branch_changed"] == []


def test_scope_skips_inroot_symlinked_kb_file(tmp_path):
    kb = tmp_path / "kb"
    write(kb / "other.md")
    (kb / "MEMORY.md").symlink_to(kb / "other.md")
    names = [f.path.name for f in kb_audit.scope(make_cfg(kb), tmp_path / "p")]
    assert names == []


def test_scope_skips_inroot_symlinked_memory_file(tmp_path):
    kb = tmp_path / "kb"
    kb.mkdir()
    root = tmp_path / "projects"
    mem = root / kb_audit.encode_project(kb) / "memory"
    write(mem / "b.md")
    (mem / "a.md").symlink_to(mem / "b.md")
    names = [f.path.name for f in kb_audit.scope(make_cfg(kb), root)]
    assert names == ["b.md"]


def test_scope_skips_symlinked_kb_claude_md(tmp_path):
    kb = tmp_path / "kb"
    kb.mkdir()
    outside = write(tmp_path / "outside.md")
    (kb / "CLAUDE.md").symlink_to(outside)
    assert kb_audit.scope(make_cfg(kb), tmp_path / "p") == []
