import io
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest

import audit_common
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


def commit(repo: Path, *names: str) -> None:
    git(repo, "add", *names)
    git(repo, "commit", "-q", "-m", "c")


def cfg_for(kb, **kw):
    return learn_config.LearnConfig(kb=kb, **kw)


def test_fingerprint_prefix_and_hash():
    a = audit_common.fingerprint("drift", "a/b.md", " Uses  V1!! ")
    assert a == audit_common.fingerprint("drift", "a/b.md", "uses v1")
    assert a.startswith("drift|a/b.md|")
    assert a != audit_common.fingerprint("fact", "a/b.md", "uses v1")


def test_fingerprint_kind_segment():
    p = audit_common.fingerprint("drift", "a/b.md", "rule", kind="path")
    c = audit_common.fingerprint("drift", "a/b.md", "rule", kind="command")
    assert p != c
    assert p.startswith("drift|a/b.md|path|") and c.startswith("drift|a/b.md|command|")
    with pytest.raises(ValueError):
        audit_common.fingerprint("drift", "a/b.md", "rule", kind="Path1")


def test_safe_rejects_symlink_and_escape(tmp_path):
    root = tmp_path / "kb"
    ok = write(root / "a.md")
    outside = write(tmp_path / "out.md")
    link = root / "link.md"
    link.symlink_to(outside)
    assert audit_common.safe(ok, root)
    assert not audit_common.safe(link, root)
    assert not audit_common.safe(outside, root)
    assert not audit_common.safe(root / "missing.md", root)


def test_under_refuses_sibling_prefix(tmp_path):
    write(tmp_path / "kb" / "a.md")
    write(tmp_path / "kb-other" / "x.md")
    assert audit_common.under(tmp_path / "kb" / "a.md", tmp_path / "kb")
    assert not audit_common.under(tmp_path / "kb-other" / "x.md", tmp_path / "kb")


def test_line_text_reads_the_line(tmp_path):
    f = write(tmp_path / "a.md", "one\n  two  \nthree\n")
    assert audit_common.line_text(f, 2) == "two"


def test_line_text_refuses_out_of_range_and_blank(tmp_path):
    f = write(tmp_path / "a.md", "one\n\nthree\n")
    for n in (2, 4):
        with pytest.raises(ValueError, match="claim line is out of range or empty"):
            audit_common.line_text(f, n)
    with pytest.raises(ValueError, match="scope file cannot be read"):
        audit_common.line_text(tmp_path / "nope.md", 1)


def test_evidence_text_allows_blank_line(tmp_path):
    f = write(tmp_path / "a.md", "one\n\nthree\n")
    assert audit_common.evidence_text(f, 2) == ""
    assert audit_common.evidence_text(f, 3) == "three"
    with pytest.raises(ValueError, match="claim line is out of range or empty"):
        audit_common.evidence_text(f, 4)


def test_tracked_and_in_dotgit(tmp_path):
    repo = init_repo(tmp_path / "repo")
    tracked = write(repo / "a.md")
    untracked = write(repo / "b.md")
    commit(repo, "a.md")
    assert audit_common.tracked(tracked)
    assert not audit_common.tracked(untracked)
    assert not audit_common.tracked(write(tmp_path / "plain" / "c.md"))
    assert audit_common.in_dotgit(repo / ".git" / "config")
    assert not audit_common.in_dotgit(tracked)


def test_validate_evidence_confine_refuses_outside_root(tmp_path):
    root = tmp_path / "kb"
    inside = write(root / "a.md")
    sibling = write(tmp_path / "kb-other" / "x.md")
    cfg = cfg_for(root)
    got, path = audit_common.validate_evidence(
        {"file": str(inside), "line": 1, "date": "2026-01-02"}, cfg, set(),
        relative_to=None, confine=(root,))
    assert path == inside.resolve() and got["file"] == "a.md"
    for bad in (sibling, write(tmp_path / "elsewhere.md")):
        with pytest.raises(ValueError):
            audit_common.validate_evidence(
                {"file": str(bad), "line": 1, "date": "2026-01-02"}, cfg, {bad.resolve()},
                relative_to=None, confine=(root,))


def test_validate_evidence_require_tracked_refuses_untracked_and_dotgit(tmp_path):
    repo = init_repo(tmp_path / "repo")
    write(repo / "a.md")
    write(repo / "b.md")
    commit(repo, "a.md")
    cfg = cfg_for(repo)

    def run(path):
        return audit_common.validate_evidence(
            {"file": str(path), "line": 1, "date": "2026-01-02"}, cfg, set(),
            relative_to=None, confine=(repo,), require_tracked=True)

    assert run(repo / "a.md")[0]["file"] == "a.md"
    with pytest.raises(ValueError, match="evidence is not tracked"):
        run(repo / "b.md")
    with pytest.raises(ValueError, match="evidence is inside .git"):
        run(repo / ".git" / "HEAD")


def test_validate_evidence_kb_arguments_resolve_against_kb_and_need_date(tmp_path):
    kb = tmp_path / "kb"
    write(kb / "notes" / "a.md")
    cfg = cfg_for(kb)
    got, path = audit_common.validate_evidence(
        {"file": "notes/a.md", "line": 1, "date": "2026-01-02"}, cfg, set(),
        relative_to=cfg.kb, need_date=True)
    assert path == (kb / "notes" / "a.md").resolve() and got["date"] == "2026-01-02"
    with pytest.raises(ValueError):
        audit_common.validate_evidence({"file": "notes/a.md", "line": 1}, cfg, set(),
                                       relative_to=cfg.kb, need_date=True)


def test_validate_evidence_none_and_shape(tmp_path):
    cfg = cfg_for(tmp_path)
    assert audit_common.validate_evidence(None, cfg, set(), relative_to=None) == (None, None)
    with pytest.raises(ValueError):
        audit_common.validate_evidence({"line": 1}, cfg, set(), relative_to=None)


def test_validate_evidence_refuses_symlink(tmp_path):
    kb = tmp_path / "kb"
    real = write(kb / "real.md")
    link = kb / "link.md"
    link.symlink_to(real)
    with pytest.raises(ValueError):
        audit_common.validate_evidence({"file": str(link), "line": 1, "date": "2026-01-02"},
                                       cfg_for(kb), set(), relative_to=kb)


def test_validate_evidence_rejects_free_text_date(tmp_path):
    kb = tmp_path / "kb"
    write(kb / "a.md")
    for day in ("last week", "2026-13-45"):
        with pytest.raises(ValueError):
            audit_common.validate_evidence({"file": "a.md", "line": 1, "date": day},
                                           cfg_for(kb), set(), relative_to=kb, need_date=False)


def test_validate_evidence_date_optional_when_not_needed(tmp_path):
    kb = tmp_path / "kb"
    f = write(kb / "a.md")
    os.utime(f, (1_700_000_000, 1_700_000_000))
    got, _ = audit_common.validate_evidence({"file": "a.md", "line": 1}, cfg_for(kb), set(),
                                            relative_to=kb, need_date=False)
    assert got["date"] == datetime.fromtimestamp(1_700_000_000, timezone.utc).date().isoformat()


def test_validate_evidence_blame_overrides_model_date(tmp_path):
    repo = init_repo(tmp_path / "repo")
    write(repo / "a.md")
    commit(repo, "a.md")
    stamp = datetime.now(timezone.utc).date().isoformat()
    got, _ = audit_common.validate_evidence({"file": "a.md", "line": 1, "date": "2001-01-01"},
                                            cfg_for(repo), set(), relative_to=repo)
    assert got["date"] == stamp
    with pytest.raises(ValueError):
        audit_common.validate_evidence({"file": "a.md", "line": 9, "date": "2001-01-01"},
                                       cfg_for(repo), set(), relative_to=repo)


def test_validate_evidence_relative_to_base(tmp_path):
    base = tmp_path / "base"
    write(base / "sub" / "a.md")
    got, path = audit_common.validate_evidence(
        {"file": "sub/a.md", "line": 1, "date": "2026-01-02"}, cfg_for(None), set(),
        relative_to=base, confine=(base,))
    assert path == (base / "sub" / "a.md").resolve() and got["file"] == "sub/a.md"


def test_load_input_reads_file_and_stdin(tmp_path, monkeypatch):
    f = write(tmp_path / "in.json", '{"a": 1}')
    assert audit_common.load_input(str(f)) == {"a": 1}
    monkeypatch.setattr("sys.stdin", io.StringIO("[1, 2]"))
    assert audit_common.load_input(None) == [1, 2]


def test_load_input_refuses_oversize_and_bad_json(tmp_path, monkeypatch):
    big = write(tmp_path / "big.json", " " * (audit_common.MAX_INPUT + 1))
    with pytest.raises(ValueError):
        audit_common.load_input(str(big))
    with pytest.raises(ValueError):
        audit_common.load_input(str(write(tmp_path / "bad.json", "{nope")))
    with pytest.raises(ValueError, match="input cannot be read"):
        audit_common.load_input(str(tmp_path / "missing.json"))
    monkeypatch.setattr("sys.stdin", io.StringIO("{nope"))
    with pytest.raises(ValueError):
        audit_common.load_input(None)


def test_write_atomic_leaves_no_temp_file(tmp_path):
    target = tmp_path / "out" / "x.json"
    audit_common.write_atomic(target, "hi")
    assert target.read_text() == "hi"
    assert [p.name for p in target.parent.iterdir()] == ["x.json"]


def test_fence_outgrows_backticks():
    assert audit_common.fence(["a"]) == "```\na\n```"
    assert audit_common.fence(["a ```` b"]).startswith("`````\n")


def test_validate_evidence_refuses_nested_ignored_repo(tmp_path):
    outer = init_repo(tmp_path / "outer")
    write(outer / ".gitignore", "nested/\n")
    write(outer / "a.md")
    commit(outer, ".gitignore", "a.md")
    nested = init_repo(outer / "nested")
    write(nested / "priv.txt")
    commit(nested, "priv.txt")
    with pytest.raises(ValueError, match="evidence is not tracked"):
        audit_common.validate_evidence(
            {"file": str(nested / "priv.txt"), "line": 1, "date": "2026-01-02"}, cfg_for(outer), set(),
            relative_to=None, confine=(outer,), require_tracked=True)
