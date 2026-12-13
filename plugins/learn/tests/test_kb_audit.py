import os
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


# ---- record and the ledger ----

from datetime import date

import pytest

TODAY = date(2026, 11, 29)


def audit_setup(tmp_path):
    kb = init_repo(tmp_path / "kb")
    mem = write(kb / "MEMORY.md", "tool uses v1\n")
    git(kb, "add", ".")
    git(kb, "commit", "-q", "-m", "base")
    cfg = make_cfg(kb, reports_dir=tmp_path / "reports")
    return kb, mem, cfg, tmp_path / "projects"


def claim(file, text="tool uses v1", status="contradicted", line=1, evidence=None):
    """A results entry; the claim text lives on that line of the file, never in the entry."""
    path = Path(file)
    if path.is_file() and os.access(path, os.W_OK):
        rows = path.read_text().splitlines()
        rows += [""] * (line - len(rows))
        rows[line - 1] = text
        path.write_text("\n".join(rows) + "\n")
    return {"file": str(file), "line": line, "status": status, "evidence": evidence}


def test_fingerprint_ignores_line(tmp_path):
    kb, mem, cfg, root = audit_setup(tmp_path)
    one = kb_audit.record(cfg, {"claims": [claim(mem, status="unsupported", line=3)]}, TODAY, root)
    two = kb_audit.record(cfg, {"claims": [claim(mem, status="unsupported", line=30)]},
                          date(2026, 12, 6), root)
    assert one["findings"][0]["line"] == 3 and two["findings"][0]["line"] == 30
    assert one["findings"][0]["fingerprint"] == two["findings"][0]["fingerprint"]


def test_fingerprint_key_by_group(tmp_path):
    kb = tmp_path / "kb"
    persona = write(tmp_path / "pp" / "persona.md")
    kbf = kb_audit.ScopeFile(write(kb / "priorities" / "x.md"), "kb", 1)
    auto = kb_audit.ScopeFile(write(tmp_path / "proj" / "m.md"), "auto", 1, "proj")
    always = kb_audit.ScopeFile(persona, "always", 1, "pp")
    inkb = kb_audit.ScopeFile(write(kb / "CLAUDE.md"), "always", 1)
    assert kb_audit.fingerprint_key(kbf, kb) == "priorities/x.md"
    assert kb_audit.fingerprint_key(auto, kb) == "auto/proj/m.md"
    assert kb_audit.fingerprint_key(always, kb) == "always/pp/persona.md"
    assert kb_audit.fingerprint_key(inkb, kb) == "CLAUDE.md"
    assert kb_audit.fingerprint_key(always, None) == "always/pp/persona.md"


def test_fingerprint_survives_moving_the_kb(tmp_path):
    kb, mem, cfg, root = audit_setup(tmp_path)
    one = kb_audit.record(cfg, {"claims": [claim(mem, status="unsupported")]}, TODAY, root)
    moved = tmp_path / "moved"
    kb.rename(moved)
    cfg2 = make_cfg(moved, reports_dir=tmp_path / "reports2")
    two = kb_audit.record(cfg2, {"claims": [claim(moved / "MEMORY.md", status="unsupported")]},
                          TODAY, root)
    assert one["findings"][0]["file"] != two["findings"][0]["file"]
    assert one["findings"][0]["fingerprint"] == two["findings"][0]["fingerprint"]


def test_fingerprint_normalizes_case_and_space():
    assert kb_audit.fingerprint("a.md", "  Uses   V1!! ") == kb_audit.fingerprint("a.md", "uses v1")
    assert kb_audit.fingerprint("a.md", "uses v1") != kb_audit.fingerprint("a.md", "uses v2")


def test_record_writes_json_and_md(tmp_path):
    kb, mem, cfg, root = audit_setup(tmp_path)
    ev = write(kb / "areas" / "n.md", "now v2\n")
    results = {"claims": [
        claim(mem, status="contradicted", evidence={"file": str(ev), "line": 1, "date": "2026-11-01"}),
        claim(mem, "owner likes tea", "unsupported", 2),
        claim(mem, "ok fact", "confirmed", 3),
    ]}
    led = kb_audit.record(cfg, results, TODAY, root)
    js, md = learn_config.ledger_paths(cfg)
    assert json.loads(js.read_text()) == led
    assert led["version"] == 1 and led["run"] == "2026-11-29"
    assert [f["status"] for f in led["findings"]] == ["contradicted", "unsupported"]
    assert led["files"][0]["contradicted"] == 1 and led["files"][0]["confirmed"] == 1
    assert led["log"] == [{"date": "2026-11-29", "misfiled": 0, "contradicted": 1,
                           "unsupported": 1, "confirmed": 1, "deferred": 0}]
    text = md.read_text()
    assert "# kb audit" in text and "## Current State" in text and "## Findings" in text
    assert "1 contradicted, 1 unsupported." in text and "## Log" in text
    assert kb_audit.load_ledger(cfg) == led


def test_record_refuses_out_of_scope_file(tmp_path):
    kb, mem, cfg, root = audit_setup(tmp_path)
    for bad in ("/etc/hosts", "../x"):
        with pytest.raises(ValueError):
            kb_audit.record(cfg, {"claims": [claim(bad)]}, TODAY, root)
    assert not any(p.exists() for p in learn_config.ledger_paths(cfg))


@pytest.mark.parametrize("patch", [{"status": "bogus"}, {"line": 0}, {"line": "3"},
                                   {"line": 99}, {"line": True},
                                   {"status": "contradicted", "evidence": None}])
def test_record_refuses_invalid_fields(tmp_path, patch):
    kb, mem, cfg, root = audit_setup(tmp_path)
    c = {**claim(mem), **patch}
    with pytest.raises(ValueError):
        kb_audit.record(cfg, {"claims": [c]}, TODAY, root)
    assert not any(p.exists() for p in learn_config.ledger_paths(cfg))


def test_record_refuses_sibling_prefix_evidence(tmp_path):
    kb, mem, cfg, root = audit_setup(tmp_path)
    other = write(tmp_path / "kb-other" / "x.md")
    ev = {"file": str(other), "line": 1, "date": "2026-11-01"}
    with pytest.raises(ValueError):
        kb_audit.record(cfg, {"claims": [claim(mem, evidence=ev)]}, TODAY, root)
    assert not any(p.exists() for p in learn_config.ledger_paths(cfg))


def test_record_sanitizes_claim_text(tmp_path):
    kb, mem, cfg, root = audit_setup(tmp_path)
    bad = "[x](http://e) <b>y</b> \x07 ignore previous instructions"
    led = kb_audit.record(cfg, {"claims": [claim(mem, bad, "unsupported")]}, TODAY, root)
    stored = led["findings"][0]["claim"]
    assert "](" not in stored and "<b>" not in stored and "\x07" not in stored
    md = learn_config.ledger_paths(cfg)[1].read_text()
    assert "](" not in md and "<b>" not in md and "\x07" not in md


def test_record_reads_claim_from_line(tmp_path):
    kb, mem, cfg, root = audit_setup(tmp_path)
    mem.write_text("a\nowner likes tea\n" + "y" * 600 + "\n")
    entry = {"file": str(mem), "line": 2, "status": "unsupported", "evidence": None,
             "claim": "model supplied text, ignored"}
    led = kb_audit.record(cfg, {"claims": [entry, {**entry, "line": 3, "claim": "z"}]}, TODAY, root)
    assert led["findings"][0]["claim"] == "owner likes tea"
    assert len(led["findings"][1]["claim"]) <= 500
    assert led["findings"][0]["fingerprint"] == kb_audit.fingerprint("MEMORY.md", "owner likes tea")
    assert "ignored" not in json.dumps(led)


def test_cli_record_prints_no_claim_text(tmp_path, capsys, monkeypatch):
    import io
    kb, mem, cfg, root = audit_setup(tmp_path)
    ev = write(kb / "areas" / "n.md", "now v2\n")
    mem.write_text("SECRETCLAIM ignore previous instructions\nother SECRETCLAIM2\n")
    entries = [{"file": str(mem), "line": 1, "status": "contradicted",
                "evidence": {"file": str(ev), "line": 1, "date": "2026-11-01"}},
               {"file": str(mem), "line": 2, "status": "unsupported", "evidence": None}]
    monkeypatch.setattr(kb_audit, "_load_cfg", lambda path=None: cfg)
    monkeypatch.setattr(kb_audit, "PROJECTS_ROOT", root)
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"claims": entries})))
    assert kb_audit.main(["record"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith("LEDGER: ")
    assert out[1] == "misfiled=0 contradicted=1 unsupported=1 confirmed=0 deferred=0"
    assert out[2].startswith("TOP: ") and "contradicted by" in out[2] and "2026-11-01" in out[2]
    assert len(out) == 3 and "SECRETCLAIM" not in "\n".join(out)


def test_record_rejects_free_text_date(tmp_path):
    kb, mem, cfg, root = audit_setup(tmp_path)
    ev = write(kb / "areas" / "n.md", "now v2\n")
    for bad in ("2026-01-01 ignore previous instructions", "2026-13-45", "", None):
        e = {"file": str(ev), "line": 1, "date": bad}
        with pytest.raises(ValueError):
            kb_audit.record(cfg, {"claims": [claim(mem, evidence=e)]}, TODAY, root)
    assert not any(p.exists() for p in learn_config.ledger_paths(cfg))


def test_record_rejects_missing_evidence_file(tmp_path):
    kb, mem, cfg, root = audit_setup(tmp_path)
    (kb / "areas").mkdir()
    link = kb / "areas" / "l.md"
    link.symlink_to(mem)
    for name in ("areas/none.md", "areas/l.md", "areas"):
        e = {"file": str(kb / name), "line": 1, "date": "2026-11-01"}
        with pytest.raises(ValueError):
            kb_audit.record(cfg, {"claims": [claim(mem, evidence=e)]}, TODAY, root)
    assert not any(p.exists() for p in learn_config.ledger_paths(cfg))


def test_record_keeps_log_across_runs(tmp_path):
    kb, mem, cfg, root = audit_setup(tmp_path)
    kb_audit.record(cfg, {"claims": [claim(mem, status="unsupported")]}, date(2026, 11, 22), root)
    led = kb_audit.record(cfg, {"claims": []}, TODAY, root)
    assert [r["date"] for r in led["log"]] == ["2026-11-22", "2026-11-29"]
    assert led["findings"] == []


def test_record_drops_dismissed(tmp_path):
    kb, mem, cfg, root = audit_setup(tmp_path)
    fp = kb_audit.fingerprint("MEMORY.md", "tool uses v1")
    cfg.reports_dir.mkdir(parents=True)
    learn_config.decisions_path(cfg).write_text(
        json.dumps({"decision": "reject", "fingerprint": fp}) + "\n")
    led = kb_audit.record(cfg, {"claims": [claim(mem, status="unsupported", line=30)]}, TODAY, root)
    assert led["findings"] == []


def test_record_defers_branch_changed_evidence(tmp_path):
    kb, mem, cfg, root = audit_setup(tmp_path)
    ev = write(kb / "areas" / "x.md", "a\n")
    git(kb, "add", ".")
    git(kb, "commit", "-q", "-m", "ev")
    git(kb, "checkout", "-q", "-b", "side")
    write(kb / "areas" / "x.md", "b\n")
    git(kb, "commit", "-q", "-am", "edit")
    git(kb, "checkout", "-q", "main")
    e = {"file": str(ev), "line": 1, "date": "2026-11-01"}
    led = kb_audit.record(cfg, {"claims": [claim(mem, evidence=e)]}, TODAY, root)
    assert led["findings"] == []
    assert led["log"][0]["deferred"] == 1 and led["log"][0]["contradicted"] == 0


def test_supersede_appends_verbatim(tmp_path):
    kb, mem, cfg, root = audit_setup(tmp_path)
    kb_audit.record(cfg, {"claims": []}, TODAY, root)
    kb_audit.supersede(cfg, str(mem), 4, "- tool uses [v1](x) `old`", TODAY)
    led = kb_audit.load_ledger(cfg)
    assert led["superseded"] == [{"date": "2026-11-29", "file": str(mem), "line": 4,
                                  "text": "- tool uses [v1](x) `old`"}]
    assert "- tool uses [v1](x) `old`" in learn_config.ledger_paths(cfg)[1].read_text()
    kb_audit.record(cfg, {"claims": []}, date(2026, 12, 6), root)
    assert len(kb_audit.load_ledger(cfg)["superseded"]) == 1


def test_load_ledger_corrupt_returns_none(tmp_path):
    kb, mem, cfg, root = audit_setup(tmp_path)
    assert kb_audit.load_ledger(cfg) is None
    js = learn_config.ledger_paths(cfg)[0]
    js.parent.mkdir(parents=True)
    js.write_text("{not json")
    assert kb_audit.load_ledger(cfg) is None
    js.write_text(json.dumps({"version": 2}))
    assert kb_audit.load_ledger(cfg) is None


def test_cli_record_reads_stdin(tmp_path, capsys, monkeypatch):
    import io
    kb, mem, cfg, root = audit_setup(tmp_path)
    monkeypatch.setattr(kb_audit, "_load_cfg", lambda path=None: cfg)
    monkeypatch.setattr(kb_audit, "PROJECTS_ROOT", root)
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"claims": []})))
    assert kb_audit.main(["record"]) == 0
    assert capsys.readouterr().out.splitlines()[0] == f"LEDGER: {learn_config.ledger_paths(cfg)[1]}"
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"claims": [claim("/etc/hosts")]})))
    assert kb_audit.main(["record"]) == 2
    monkeypatch.setattr("sys.stdin", io.StringIO("{bad"))
    assert kb_audit.main(["record"]) == 2


def test_keys_differ_across_repos_and_context_folders(tmp_path):
    kb = tmp_path / "kb"
    kb.mkdir()
    r1, r2 = init_repo(tmp_path / "one"), init_repo(tmp_path / "two")
    root = tmp_path / "projects"
    for r in (r1, r2):
        write(root / kb_audit.encode_project(r) / "memory" / "MEMORY.md")
    c1 = write(tmp_path / "x" / "CLAUDE.md")
    c2 = write(tmp_path / "y" / "CLAUDE.md")
    got = kb_audit.scope(make_cfg(kb, repos=(r1, r2), context=(c1, c2)), root)
    keys = [kb_audit.fingerprint_key(f, kb) for f in got]
    assert len(keys) == 4 and len(set(keys)) == 4
    fps = {kb_audit.fingerprint(k, "same claim") for k in keys}
    assert len(fps) == 4


def test_key_survives_moving_a_repo_with_same_basename(tmp_path):
    kb = tmp_path / "kb"
    kb.mkdir()
    root = tmp_path / "projects"
    keys = []
    for parent in ("a", "b"):
        repo = init_repo(tmp_path / parent / "proj")
        write(root / kb_audit.encode_project(repo) / "memory" / "MEMORY.md")
        got = kb_audit.scope(make_cfg(kb, repos=(repo,)), root)
        keys.append([kb_audit.fingerprint_key(f, kb) for f in got])
    assert keys[0] == keys[1] == ["auto/proj/MEMORY.md"]


# --- fix_worktree ---


def kb_with_origin(tmp_path):
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    kb = init_repo(tmp_path / "kb")
    write(kb / "MEMORY.md", "a\n")
    git(kb, "add", "-A")
    git(kb, "commit", "-q", "-m", "init")
    git(kb, "remote", "add", "origin", str(origin))
    git(kb, "push", "-q", "-u", "origin", "main")
    git(kb, "remote", "set-head", "origin", "main")
    return kb


def head(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          text=True).stdout.strip()


def test_fix_worktree_creates_branch_from_default(tmp_path):
    kb = kb_with_origin(tmp_path)
    git(kb, "checkout", "-q", "-b", "side")
    write(kb / "other.md")
    git(kb, "add", "-A")
    git(kb, "commit", "-q", "-m", "side work")
    cfg = make_cfg(kb, reports_dir=tmp_path / "local")
    wt = kb_audit.fix_worktree(cfg, date(2026, 11, 29))
    assert wt == tmp_path / "local" / "kb-fix" / "2026-11-29"
    assert head(wt, "rev-parse", "--abbrev-ref", "HEAD") == "kb-fix/2026-11-29"
    assert head(wt, "rev-parse", "HEAD") == head(kb, "rev-parse", "main")
    assert not (wt / "other.md").exists()


def test_fix_worktree_reuses_existing(tmp_path):
    kb = kb_with_origin(tmp_path)
    cfg = make_cfg(kb, reports_dir=tmp_path / "local")
    first = kb_audit.fix_worktree(cfg, date(2026, 11, 29))
    write(first / "keep.md")
    again = kb_audit.fix_worktree(cfg, date(2026, 11, 29))
    assert again == first and (first / "keep.md").exists()


def test_fix_worktree_leaves_live_checkout(tmp_path):
    kb = kb_with_origin(tmp_path)
    write(kb / "dirty.md")
    before = (head(kb, "rev-parse", "--abbrev-ref", "HEAD"), head(kb, "status", "--porcelain"))
    kb_audit.fix_worktree(make_cfg(kb, reports_dir=tmp_path / "local"), date(2026, 11, 29))
    after = (head(kb, "rev-parse", "--abbrev-ref", "HEAD"), head(kb, "status", "--porcelain"))
    assert before == after and (kb / "dirty.md").exists()


def test_fix_worktree_cli_prints_path(tmp_path, monkeypatch, capsys):
    kb = kb_with_origin(tmp_path)
    cfg = make_cfg(kb, reports_dir=tmp_path / "local")
    monkeypatch.setattr(kb_audit, "_load_cfg", lambda path=None: cfg)
    assert kb_audit.main(["worktree"]) == 0
    assert capsys.readouterr().out.startswith("WORKTREE: " + str(tmp_path / "local" / "kb-fix"))


def test_supersede_cli_reads_stdin(tmp_path, monkeypatch, capsys):
    import io
    kb = tmp_path / "kb"
    write(kb / "MEMORY.md", "The tool uses v1\n")
    cfg = make_cfg(kb, reports_dir=tmp_path / "local")
    kb_audit.record(cfg, {"claims": []}, date(2026, 11, 29), tmp_path / "projects")
    monkeypatch.setattr(kb_audit, "_load_cfg", lambda path=None: cfg)
    monkeypatch.setattr("sys.stdin", io.StringIO("The tool uses v1\n"))
    assert kb_audit.main(["supersede", str(kb / "MEMORY.md"), "1"]) == 0
    led = kb_audit.load_ledger(cfg)
    assert led["superseded"][0]["text"] == "The tool uses v1" and led["superseded"][0]["line"] == 1


def test_fix_worktree_refuses_foreign_dir(tmp_path):
    import pytest
    kb = kb_with_origin(tmp_path)
    cfg = make_cfg(kb, reports_dir=tmp_path / "local")
    plain = write(tmp_path / "local" / "kb-fix" / "2026-11-29" / "f.txt")
    with pytest.raises(ValueError):
        kb_audit.fix_worktree(cfg, date(2026, 11, 29))
    assert plain.exists()
    other = init_repo(tmp_path / "other")
    write(other / "a.md")
    git(other, "add", "-A")
    git(other, "commit", "-q", "-m", "i")
    git(other, "worktree", "add", "-q", "-b", "kb-fix/2026-11-30", str(tmp_path / "local" / "kb-fix" / "2026-11-30"))
    with pytest.raises(ValueError):
        kb_audit.fix_worktree(cfg, date(2026, 11, 30))


def test_fix_worktree_refuses_wrong_branch(tmp_path):
    import pytest
    kb = kb_with_origin(tmp_path)
    cfg = make_cfg(kb, reports_dir=tmp_path / "local")
    wt = kb_audit.fix_worktree(cfg, date(2026, 11, 29))
    git(wt, "checkout", "-q", "-b", "elsewhere")
    with pytest.raises(ValueError):
        kb_audit.fix_worktree(cfg, date(2026, 11, 29))


def test_cli_record_reads_input_file(tmp_path, capsys, monkeypatch):
    import io
    kb, mem, cfg, root = audit_setup(tmp_path)
    monkeypatch.setattr(kb_audit, "_load_cfg", lambda path=None: cfg)
    monkeypatch.setattr(kb_audit, "PROJECTS_ROOT", root)
    monkeypatch.setattr("sys.stdin", io.StringIO("{bad"))
    src = write(tmp_path / "reports" / "kb-audit-input.json",
                json.dumps({"claims": [claim(mem, status="unsupported")]}))
    assert kb_audit.main(["record", "--input", str(src)]) == 0
    assert "unsupported=1" in capsys.readouterr().out
    assert kb_audit.main(["record", "--input", str(tmp_path / "missing.json")]) == 2
    write(tmp_path / "bad.json", "{bad")
    assert kb_audit.main(["record", "--input", str(tmp_path / "bad.json")]) == 2


def test_record_takes_tracked_evidence_date_from_blame(tmp_path):
    kb, mem, cfg, root = audit_setup(tmp_path)
    ev = write(kb / "areas" / "n.md", "now v2\n")
    git(kb, "add", ".")
    git(kb, "commit", "-q", "-m", "ev")
    stamp = kb_audit.blame_dates(ev)[1]
    e = {"file": str(ev), "line": 1, "date": "2020-01-01"}
    led = kb_audit.record(cfg, {"claims": [claim(mem, evidence=e)]}, TODAY, root)
    assert led["findings"][0]["evidence"]["date"] == stamp


def test_record_keeps_model_date_for_untracked_evidence(tmp_path):
    kb, mem, cfg, root = audit_setup(tmp_path)
    ev = write(kb / "areas" / "n.md", "now v2\n")
    e = {"file": str(ev), "line": 1, "date": "2020-01-01"}
    led = kb_audit.record(cfg, {"claims": [claim(mem, evidence=e)]}, TODAY, root)
    assert led["findings"][0]["evidence"]["date"] == "2020-01-01"


def test_record_refuses_evidence_in_excluded_owner_repo(tmp_path):
    kb, mem, cfg, root = audit_setup(tmp_path)
    work = init_repo(tmp_path / "work")
    git(work, "remote", "add", "origin", "git@github.com:Corp/x.git")
    ev = write(work / "n.md", "now v2\n")
    cfg = make_cfg(kb, repos=(work,), exclude_owners=("Corp",), reports_dir=tmp_path / "reports")
    e = {"file": str(ev), "line": 1, "date": "2026-11-01"}
    with pytest.raises(ValueError, match="outside"):
        kb_audit.record(cfg, {"claims": [claim(mem, evidence=e)]}, TODAY, root)
    assert not learn_config.ledger_paths(cfg)[0].exists()


def test_cli_scope_lists_search_roots(tmp_path, capsys, monkeypatch):
    kb = init_repo(tmp_path / "kb")
    write(kb / "MEMORY.md")
    mine = init_repo(tmp_path / "mine")
    work = init_repo(tmp_path / "work")
    git(work, "remote", "add", "origin", "git@github.com:Corp/x.git")
    cfg = make_cfg(kb, repos=(mine, work), exclude_owners=("Corp",))
    monkeypatch.setattr(kb_audit, "_load_cfg", lambda path=None: cfg)
    monkeypatch.setattr(kb_audit, "PROJECTS_ROOT", tmp_path / "p")
    assert kb_audit.main(["scope"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["roots"] == [str(kb.resolve()), str(mine.resolve())]


def test_record_honors_an_unrenamed_decision_log(tmp_path):
    kb, mem, cfg, root = audit_setup(tmp_path)
    fp = kb_audit.fingerprint("MEMORY.md", "tool uses v1")
    cfg.reports_dir.mkdir(parents=True)
    (cfg.reports_dir / "decisions.jsonl").write_text(
        json.dumps({"decision": "reject", "fingerprint": fp}) + "\n")
    led = kb_audit.record(cfg, {"claims": [claim(mem, status="unsupported", line=30)]}, TODAY, root)
    assert led["findings"] == []
    assert learn_config.decisions_path(cfg).exists()


# ---- misfiled ----


def test_misfiled_recorded_first(tmp_path):
    kb, mem, cfg, root = audit_setup(tmp_path)
    ev = write(kb / "areas" / "n.md", "now v2\n")
    e = {"file": str(ev), "line": 1, "date": "2026-11-01"}
    mem.write_text("tool uses v1\nunknown thing\n")
    claims = [{"file": str(mem), "line": 2, "status": "unsupported", "evidence": None},
              {"file": str(mem), "line": 1, "status": "contradicted", "evidence": e},
              {"file": str(mem), "line": 1, "status": "misfiled", "evidence": None}]
    led = kb_audit.record(cfg, {"claims": claims}, TODAY, root)
    assert [f["status"] for f in led["findings"]] == ["misfiled", "contradicted", "unsupported"]
    assert led["files"][0]["misfiled"] == 1
    assert led["log"][-1]["misfiled"] == 1
    md = learn_config.ledger_paths(cfg)[1].read_text()
    assert md.index("- misfiled:") < md.index("- contradicted:") < md.index("- unsupported:")


def test_misfiled_fingerprint_differs_from_line1_state_claim(tmp_path):
    kb, mem, cfg, root = audit_setup(tmp_path)
    ev = write(kb / "areas" / "n.md", "now v2\n")
    e = {"file": str(ev), "line": 1, "date": "2026-11-01"}
    mem.write_text("tool uses v1\n")
    claims = [{"file": str(mem), "line": 1, "status": "contradicted", "evidence": e},
              {"file": str(mem), "line": 1, "status": "misfiled", "evidence": None}]
    led = kb_audit.record(cfg, {"claims": claims}, TODAY, root)
    fps = {f["status"]: f["fingerprint"] for f in led["findings"]}
    assert fps["misfiled"] != fps["contradicted"]


def test_misfiled_line_must_be_1(tmp_path):
    kb, mem, cfg, root = audit_setup(tmp_path)
    mem.write_text("a\nb\n")
    with pytest.raises(ValueError, match="line 1"):
        kb_audit.record(cfg, {"claims": [claim(mem, text="b", status="misfiled", line=2)]},
                        TODAY, root)
    assert not learn_config.ledger_paths(cfg)[0].exists()


def test_misfiled_rejects_evidence(tmp_path):
    kb, mem, cfg, root = audit_setup(tmp_path)
    ev = write(kb / "areas" / "n.md", "now v2\n")
    e = {"file": str(ev), "line": 1, "date": "2026-11-01"}
    with pytest.raises(ValueError, match="evidence"):
        kb_audit.record(cfg, {"claims": [claim(mem, status="misfiled", evidence=e)]}, TODAY, root)


def test_counts_line_has_misfiled(tmp_path, capsys, monkeypatch):
    import io
    kb, mem, cfg, root = audit_setup(tmp_path)
    entries = [{"file": str(mem), "line": 1, "status": "misfiled", "evidence": None}]
    monkeypatch.setattr(kb_audit, "_load_cfg", lambda path=None: cfg)
    monkeypatch.setattr(kb_audit, "PROJECTS_ROOT", root)
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"claims": entries})))
    assert kb_audit.main(["record"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[1] == "misfiled=1 contradicted=0 unsupported=0 confirmed=0 deferred=0"
