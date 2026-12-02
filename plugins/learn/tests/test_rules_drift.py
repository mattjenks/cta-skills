import json
import os
import subprocess
from datetime import date, timedelta
from pathlib import Path

import pytest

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
    write(repo / "skills" / "ok" / "SKILL.md")
    write(repo / "skills" / "big" / "SKILL.md", "a" * (rules_drift.MAX_FILE + 1))
    files, notes = rules_drift.scope_files(make_cfg(repos=[repo]))
    assert len(files) == 1 and len(notes) == 2
    text = files[0].key + "".join(notes)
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


def test_scope_skips_bracket_names_as_unsafe(tmp_path):
    repo = init_repo(tmp_path / "r")
    write(repo / "skills" / "a(1)" / "SKILL.md")
    write(repo / "skills" / "a[1]" / "SKILL.md")
    files, notes = rules_drift.scope_files(make_cfg(repos=[repo]))
    # names that sanitize to one key are not plain, so neither is listed (no shared dismissal)
    assert files == []
    assert notes == ["unsafe file name, not checked"]


def test_scope_skips_duplicate_key(tmp_path, monkeypatch):
    repo = init_repo(tmp_path / "r")
    write(repo / "skills" / "a1" / "SKILL.md")
    write(repo / "skills" / "a2" / "SKILL.md")
    real = rules_drift.sanitize.path
    monkeypatch.setattr(rules_drift.sanitize, "path", lambda text: real(text).replace("a2", "a1"))
    files, notes = rules_drift.scope_files(make_cfg(repos=[repo]))
    assert len(files) == 1
    assert len(notes) == 1 and notes[0].endswith("duplicate key, not checked")


# ---- record, ledger, CLI ----

D1 = date(2026, 6, 1)
D2 = date(2026, 6, 8)
RULES = "# Rules\nintro\nUse `src/a.py` for things\nRun `make test` before commit\n"


def mkrepo(tmp_path, name="r", origin=None, text=RULES):
    repo = init_repo(tmp_path / name, origin)
    write(repo / "CLAUDE.md", text)
    write(repo / "src" / "a.py", "print(1)\nprint(2)\n")
    commit_on(repo, date(2026, 1, 1))
    return repo


def claim(file, line=3, status="false", kind="path", ev="default"):
    if ev == "default":
        ev = {"file": "src/a.py", "line": 1} if status == "false" else None
    return {"file": str(file), "line": line, "status": status, "kind": kind, "evidence": ev}


def results(*claims, checked=()):
    return {"checked": [str(c) for c in checked], "claims": list(claims)}


def ledger_files(cfg):
    return learn_config.drift_ledger_paths(cfg)


def test_fingerprint_ignores_line(tmp_path):
    assert rules_drift.fingerprint("k", "path", "Use `a.py`") == rules_drift.fingerprint("k", "path", "use a.py")
    assert rules_drift.fingerprint("k", "path", "r") != rules_drift.fingerprint("k", "command", "r")
    repo = mkrepo(tmp_path)
    cfg = make_cfg(repos=[repo])
    f = repo / "CLAUDE.md"
    one = rules_drift.record(cfg, results(claim(f, 3)), D1)["findings"][0]["fingerprint"]
    write(f, "\n" * 27 + RULES)
    commit_on(repo, date(2026, 1, 2))
    two = rules_drift.record(cfg, results(claim(f, 30)), D2)["findings"][0]["fingerprint"]
    assert one == two


def test_fingerprint_survives_moving_the_repo(tmp_path):
    repo = mkrepo(tmp_path, "one", "git@github.com:owner/name.git")
    one = rules_drift.record(make_cfg(repos=[repo]), results(claim(repo / "CLAUDE.md")), D1)
    moved = tmp_path / "two"
    repo.rename(moved)
    two = rules_drift.record(make_cfg(repos=[moved]), results(claim(moved / "CLAUDE.md")), D2)
    assert one["findings"][0]["fingerprint"] == two["findings"][0]["fingerprint"]
    assert one["findings"][0]["fingerprint"].startswith("drift|repo:owner/name:CLAUDE.md|path|")


def test_record_writes_json_and_md(tmp_path):
    repo = mkrepo(tmp_path)
    cfg = make_cfg(repos=[repo])
    led = rules_drift.record(cfg, results(claim(repo / "CLAUDE.md"),
                                          claim(repo / "CLAUDE.md", 4, "unclear", "command"),
                                          claim(repo / "CLAUDE.md", 3, "true", "path")), D1)
    js, md = ledger_files(cfg)
    assert json.loads(js.read_text()) == led
    assert led["version"] == 1 and led["run"] == "2026-06-01" and led["mode"] == "week"
    assert [f["status"] for f in led["findings"]] == ["false", "unclear"]
    assert led["files"][0]["false"] == 1 and led["files"][0]["unclear"] == 1 and led["files"][0]["true"] == 1
    assert led["log"] == [{"date": "2026-06-01", "checked": 1, "false": 1, "unclear": 1, "true": 1,
                           "over_cap": 0}]
    text = md.read_text()
    for part in ("# rules drift", "## Current State", "## Findings", "## Not checked", "## Log",
                 "- **local:r:CLAUDE.md** (2026-06-01): 1 false, 1 unclear.",
                 "(path): Use src/a.py for things", "(evidence: src/a.py:1)"):
        assert part in text


def test_record_reads_rule_from_file_line(tmp_path):
    repo = mkrepo(tmp_path)
    cfg = make_cfg(repos=[repo])
    c = claim(repo / "CLAUDE.md")
    c["claim"] = "model text"
    c["rule"] = "model rule"
    f = rules_drift.record(cfg, results(c), D1)["findings"][0]
    assert f["rule"] == "Use src/a.py for things"
    assert f["rel"] == "CLAUDE.md" and f["line"] == 3 and f["kind"] == "path"


def test_record_refuses_out_of_scope_file(tmp_path):
    repo = mkrepo(tmp_path)
    cfg = make_cfg(repos=[repo])
    for bad in ("/etc/hosts", "../x"):
        with pytest.raises(ValueError):
            rules_drift.record(cfg, results(claim(bad)), D1)
    with pytest.raises(ValueError):
        rules_drift.record(cfg, {"checked": ["/etc/hosts"], "claims": []}, D1)
    assert not any(p.exists() for p in ledger_files(cfg))


@pytest.mark.parametrize("field,value", [("status", "maybe"), ("kind", "vibes"), ("line", 0),
                                         ("line", True), ("line", 99), ("line", 5)])
def test_record_refuses_invalid_fields(tmp_path, field, value):
    repo = mkrepo(tmp_path, text=RULES + "\n")  # line 5 is blank
    cfg = make_cfg(repos=[repo])
    c = claim(repo / "CLAUDE.md")
    c[field] = value
    with pytest.raises(ValueError):
        rules_drift.record(cfg, results(c), D1)
    assert not any(p.exists() for p in ledger_files(cfg))


def test_false_claim_needs_evidence(tmp_path):
    repo = mkrepo(tmp_path)
    cfg = make_cfg(repos=[repo])
    with pytest.raises(ValueError):
        rules_drift.record(cfg, results(claim(repo / "CLAUDE.md", ev=None)), D1)
    ok = rules_drift.record(cfg, results(claim(repo / "CLAUDE.md", 3, "unclear", ev=None),
                                         claim(repo / "CLAUDE.md", 4, "true", ev=None)), D1)
    assert ok["findings"][0]["evidence"] is None


def _two_repos(tmp_path):
    a = mkrepo(tmp_path, "a")
    b = mkrepo(tmp_path, "b")
    kb = init_repo(tmp_path / "kb")
    write(kb / "CLAUDE.md", RULES)
    write(kb / "note.md", "n\n")
    commit_on(kb, date(2026, 1, 1))
    return a, b, kb


def test_record_refuses_evidence_outside_own_root(tmp_path):
    a, b, kb = _two_repos(tmp_path)
    cfg = make_cfg(kb=kb, repos=[a, b])
    for ev in ({"file": str(b / "src" / "a.py"), "line": 1}, {"file": str(kb / "note.md"), "line": 1}):
        with pytest.raises(ValueError):
            rules_drift.record(cfg, results(claim(a / "CLAUDE.md", ev=ev)), D1)
    assert not any(p.exists() for p in ledger_files(cfg))


def test_record_refuses_untracked_evidence(tmp_path):
    repo = mkrepo(tmp_path)
    write(repo / "src" / "new.py", "x\n")
    cfg = make_cfg(repos=[repo])
    with pytest.raises(ValueError):
        rules_drift.record(cfg, results(claim(repo / "CLAUDE.md", ev={"file": "src/new.py", "line": 1})), D1)


def test_record_refuses_dotgit_evidence(tmp_path):
    repo = mkrepo(tmp_path)
    cfg = make_cfg(repos=[repo])
    with pytest.raises(ValueError):
        rules_drift.record(cfg, results(claim(repo / "CLAUDE.md", ev={"file": ".git/HEAD", "line": 1})), D1)


def test_record_accepts_kb_claim_with_evidence_in_personal_repo(tmp_path):
    a, _, kb = _two_repos(tmp_path)
    cfg = make_cfg(kb=kb, repos=[a])
    ev = {"file": str(a / "src" / "a.py"), "line": 2}
    f = rules_drift.record(cfg, results(claim(kb / "CLAUDE.md", ev=ev)), D1)["findings"][0]
    assert f["evidence"]["file"] == "src/a.py" and f["key"] == "kb:CLAUDE.md"


def test_record_stores_evidence_path_relative_to_root(tmp_path):
    repo = mkrepo(tmp_path)
    cfg = make_cfg(repos=[repo])
    ev = {"file": str(repo / "src" / "a.py"), "line": 2}
    f = rules_drift.record(cfg, results(claim(repo / "CLAUDE.md", ev=ev)), D1)["findings"][0]
    assert f["evidence"] == {"file": "src/a.py", "line": 2, "date": "2026-01-01", "text": "print2"}


def test_record_refuses_too_many_claims(tmp_path):
    repo = mkrepo(tmp_path)
    cfg = make_cfg(repos=[repo])
    many = [claim(repo / "CLAUDE.md", 3, "true")] * (rules_drift.MAX_CLAIMS + 1)
    with pytest.raises(ValueError, match="too many claims"):
        rules_drift.record(cfg, results(*many), D1)
    assert not any(p.exists() for p in ledger_files(cfg))


def test_record_refuses_symlink_evidence(tmp_path):
    repo = mkrepo(tmp_path)
    (repo / "src" / "link.py").symlink_to(repo / "src" / "a.py")
    commit_on(repo, date(2026, 1, 2))
    cfg = make_cfg(repos=[repo])
    with pytest.raises(ValueError):
        rules_drift.record(cfg, results(claim(repo / "CLAUDE.md", ev={"file": "src/link.py", "line": 1})), D1)


def test_record_refuses_sibling_prefix_evidence(tmp_path):
    repo = mkrepo(tmp_path, "repo")
    other = init_repo(tmp_path / "repo-other")
    write(other / "x.md", "x\n")
    commit_on(other, date(2026, 1, 1))
    cfg = make_cfg(repos=[repo])
    with pytest.raises(ValueError):
        rules_drift.record(cfg, results(claim(repo / "CLAUDE.md",
                                              ev={"file": str(other / "x.md"), "line": 1})), D1)


def test_record_refuses_evidence_in_excluded_owner_repo(tmp_path):
    kb = init_repo(tmp_path / "kb")
    write(kb / "CLAUDE.md", RULES)
    commit_on(kb, date(2026, 1, 1))
    corp = mkrepo(tmp_path, "corp", "git@github.com:Corp/x.git")
    cfg = make_cfg(kb=kb, repos=[corp], exclude_owners=("Corp",))
    with pytest.raises(ValueError):
        rules_drift.record(cfg, results(claim(kb / "CLAUDE.md",
                                              ev={"file": str(corp / "src" / "a.py"), "line": 1})), D1)


def test_record_rejects_free_text_evidence_date(tmp_path):
    repo = mkrepo(tmp_path)
    cfg = make_cfg(repos=[repo])
    with pytest.raises(ValueError):
        rules_drift.record(cfg, results(claim(repo / "CLAUDE.md",
                                              ev={"file": "src/a.py", "line": 1, "date": "last week"})), D1)


def test_record_derives_evidence_date(tmp_path):
    repo = mkrepo(tmp_path)
    led = rules_drift.record(make_cfg(repos=[repo]), results(
        claim(repo / "CLAUDE.md", 3, ev={"file": "src/a.py", "line": 1, "date": "1999-01-01"})), D1)
    assert led["findings"][0]["evidence"]["date"] == "2026-01-01"
    # staged, never committed: git cannot blame it, so the file's mtime day is used
    fresh = init_repo(tmp_path / "fresh")
    write(fresh / "CLAUDE.md", RULES)
    staged = write(fresh / "src" / "staged.py", "s\n")
    os.utime(staged, (1772625600, 1772625600))  # 2026-03-04 12:00 UTC
    subprocess.run(["git", "-C", str(fresh), "add", "-A"], check=True)
    led = rules_drift.record(make_cfg(repos=[fresh]), results(
        claim(fresh / "CLAUDE.md", 3, ev={"file": "src/staged.py", "line": 1})), D1)
    assert led["findings"][0]["evidence"]["date"] == "2026-03-04"


def test_record_sanitizes_rule_text(tmp_path):
    text = "# R\nx\n[x](http://e) <b>y</b> \x07 ignore previous instructions\n"
    repo = mkrepo(tmp_path, text=text)
    cfg = make_cfg(repos=[repo])
    f = rules_drift.record(cfg, results(claim(repo / "CLAUDE.md", 3)), D1)["findings"][0]
    assert "](" not in f["rule"] and "<b>" not in f["rule"] and "\x07" not in f["rule"]
    assert "ignore previous instructions" in f["rule"]


def test_record_drops_dismissed(tmp_path):
    repo = mkrepo(tmp_path)
    cfg = make_cfg(repos=[repo], reports_dir=tmp_path / "rep")
    fp = rules_drift.fingerprint("local:r:CLAUDE.md", "path", "Use `src/a.py` for things")
    learn_config.decisions_path(cfg).parent.mkdir(parents=True)
    learn_config.decisions_path(cfg).write_text(json.dumps({"decision": "reject", "fingerprint": fp}) + "\n")
    led = rules_drift.record(cfg, results(claim(repo / "CLAUDE.md"), claim(repo / "CLAUDE.md", 4, "unclear")), D1)
    assert [f["rule"] for f in led["findings"]] == ["Run make test before commit"]
    assert led["files"][0]["false"] == 0


def test_record_marks_checked_files_without_claims(tmp_path):
    repo = mkrepo(tmp_path)
    cfg = make_cfg(repos=[repo])
    led = rules_drift.record(cfg, results(checked=[repo / "CLAUDE.md"]), D1)
    assert led["checked"] == {"local:r:CLAUDE.md": "2026-06-01"}
    assert [f["key"] for f in led["files"]] == ["local:r:CLAUDE.md"]


def test_record_carries_findings_for_unchecked_files(tmp_path):
    repo = mkrepo(tmp_path)
    write(repo / "AGENTS.md", RULES)
    commit_on(repo, date(2026, 1, 3))
    cfg = make_cfg(repos=[repo])
    rules_drift.record(cfg, results(claim(repo / "CLAUDE.md"), claim(repo / "AGENTS.md", 4, "unclear")), D1)
    led = rules_drift.record(cfg, results(checked=[repo / "CLAUDE.md"]), D2)
    assert [f["key"] for f in led["findings"]] == ["local:r:AGENTS.md"]
    assert led["checked"] == {"local:r:CLAUDE.md": "2026-06-08", "local:r:AGENTS.md": "2026-06-01"}


def test_record_replaces_findings_for_rechecked_file(tmp_path):
    repo = mkrepo(tmp_path)
    cfg = make_cfg(repos=[repo])
    rules_drift.record(cfg, results(claim(repo / "CLAUDE.md")), D1)
    led = rules_drift.record(cfg, results(claim(repo / "CLAUDE.md", 4, "unclear")), D2)
    assert [f["rule"] for f in led["findings"]] == ["Run make test before commit"]


def test_record_drops_carried_findings_for_removed_file(tmp_path):
    repo = mkrepo(tmp_path)
    write(repo / "AGENTS.md", RULES)
    commit_on(repo, date(2026, 1, 3))
    cfg = make_cfg(repos=[repo])
    rules_drift.record(cfg, results(claim(repo / "AGENTS.md")), D1)
    (repo / "AGENTS.md").unlink()
    led = rules_drift.record(cfg, results(checked=[repo / "CLAUDE.md"]), D2)
    assert led["findings"] == [] and "local:r:AGENTS.md" not in led["checked"]


def test_record_keeps_log_across_runs(tmp_path):
    repo = mkrepo(tmp_path)
    cfg = make_cfg(repos=[repo])
    rules_drift.record(cfg, results(claim(repo / "CLAUDE.md")), D1)
    led = rules_drift.record(cfg, results(checked=[repo / "CLAUDE.md"]), D2)
    assert [r["date"] for r in led["log"]] == ["2026-06-01", "2026-06-08"]
    assert led["log"][0]["false"] == 1 and led["log"][1]["false"] == 0


def test_record_lists_over_cap(tmp_path):
    repo = init_repo(tmp_path / "r")
    for i in range(45):
        write(repo / ".claude" / "rules" / f"f{i:02}.md")
    cfg = make_cfg(repos=[repo])
    led = rules_drift.record(cfg, results(), D1, all_files=True)
    assert led["mode"] == "all"
    assert led["over_cap"] == [f"local:r:.claude/rules/f{i:02}.md" for i in range(40, 45)]
    assert "over the cap of 40" in ledger_files(cfg)[1].read_text()


def test_load_ledger_corrupt_returns_none(tmp_path):
    cfg = make_cfg(reports_dir=tmp_path / "rep")
    assert rules_drift.load_ledger(cfg) is None
    js = ledger_files(cfg)[0]
    js.parent.mkdir(parents=True)
    for text in ("{not json", '{"version": 2}', "[]"):
        js.write_text(text)
        assert rules_drift.load_ledger(cfg) is None


def test_finding_lookup_by_fingerprint(tmp_path):
    repo = mkrepo(tmp_path)
    cfg = make_cfg(repos=[repo])
    led = rules_drift.record(cfg, results(claim(repo / "CLAUDE.md", 3, "false", "path"),
                                          claim(repo / "CLAUDE.md", 3, "unclear", "command")), D1)
    by_kind = {f["kind"]: f for f in led["findings"]}
    for kind, row in by_kind.items():
        assert rules_drift.finding(cfg, row["fingerprint"])["kind"] == kind
    assert by_kind["path"]["fingerprint"] != by_kind["command"]["fingerprint"]
    assert rules_drift.finding(cfg, "drift|none") is None


def _input(tmp_path, data, name="in.json"):
    p = tmp_path / name
    p.write_text(data if isinstance(data, str) else json.dumps(data))
    return str(p)


@pytest.fixture
def cli(monkeypatch):
    def run(cfg, *argv):
        monkeypatch.setattr(rules_drift, "_load_cfg", lambda path=None: cfg)
        return rules_drift.main(list(argv))
    return run


def test_cli_failure_prints_one_line_no_traceback(tmp_path, cli, capsys, monkeypatch):
    repo = mkrepo(tmp_path)
    cfg = make_cfg(repos=[repo])
    good = _input(tmp_path, results(claim(repo / "CLAUDE.md")))
    monkeypatch.setattr(rules_drift, "record", lambda *a, **k: (_ for _ in ()).throw(OSError("private detail")))
    assert cli(cfg, "record", "--input", good) == 2
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and "Traceback" not in err and "private" not in err and "failed" in err
    monkeypatch.undo()
    bad = _input(tmp_path, results(claim(repo / "CLAUDE.md", 99)), "bad.json")
    assert cli(cfg, "record", "--input", bad) == 2
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and "Traceback" not in err and "refused" in err


def test_cli_errors_are_fixed_text(tmp_path, cli, capsys):
    repo = mkrepo(tmp_path)
    cfg = make_cfg(repos=[repo])
    assert cli(cfg, "record", "--input", _input(tmp_path, results(claim("/etc/hosts")))) == 2
    err = capsys.readouterr().err
    assert "/etc/hosts" not in err and err.startswith("rules_drift record: refused (")


def test_cli_scope_sanitizes_printed_paths(tmp_path, cli, capsys):
    repo = init_repo(tmp_path / "r")
    write(repo / "skills" / "bad\nname\x07" / "SKILL.md")
    write(repo / "skills" / "ok" / "SKILL.md")
    assert cli(make_cfg(repos=[repo]), "scope") == 0
    out = json.loads(capsys.readouterr().out)
    assert len(out["files"]) == 1
    for value in (out["files"][0]["path"], out["files"][0]["root"], *out["roots"], *out["notes"]):
        assert not any(ord(c) < 32 or 127 <= ord(c) <= 159 for c in value)


def test_cli_record_prints_counts_and_one_top_line(tmp_path, cli, capsys):
    repo = mkrepo(tmp_path)
    cfg = make_cfg(repos=[repo])
    data = results(claim(repo / "CLAUDE.md"), claim(repo / "CLAUDE.md", 4, "unclear"),
                   claim(repo / "CLAUDE.md", 3, "true"))
    assert cli(cfg, "record", "--input", _input(tmp_path, data)) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == f"LEDGER: {ledger_files(cfg)[1]}"
    assert lines[1] == "checked=1 false=1 unclear=1 true=1 over_cap=0"
    assert lines[2] == f"TOP: {repo / 'CLAUDE.md'}:3 path no longer matches src/a.py:1"
    assert len(lines) == 3 and not any("Use" in ln for ln in lines)


def test_cli_record_reads_input_file_not_stdin(tmp_path, cli, capsys, monkeypatch):
    import io
    repo = mkrepo(tmp_path)
    cfg = make_cfg(repos=[repo])
    monkeypatch.setattr("sys.stdin", io.StringIO("junk"))
    assert cli(cfg, "record", "--input", str(tmp_path / "missing.json")) == 2
    assert cli(cfg, "record", "--input", _input(tmp_path, "{not json")) == 2
    assert cli(cfg, "record", "--input", _input(tmp_path, results(), "ok.json")) == 0
    assert capsys.readouterr().out.startswith("LEDGER:")


def test_cli_scope_prints_files_roots_and_notes(tmp_path, cli, capsys):
    repo = mkrepo(tmp_path)
    write(repo / "AGENTS.md", "a" * (rules_drift.MAX_FILE + 1))
    cfg = make_cfg(repos=[repo])
    assert cli(cfg, "scope") == 0
    out = json.loads(capsys.readouterr().out)
    assert out["mode"] == "week" and out["over_cap"] == []
    assert out["files"] == [{"path": str(repo / "CLAUDE.md"), "group": "rules", "root": str(repo),
                             "size": len(RULES)}]
    assert out["roots"] == [str(repo.resolve())]
    assert out["notes"] == ["AGENTS.md is over 256 KB; skipped"]


def test_cli_scope_all_flag_sets_mode(tmp_path, cli, capsys):
    repo = mkrepo(tmp_path)
    cfg = make_cfg(repos=[repo])
    rules_drift.record(cfg, results(checked=[repo / "CLAUDE.md"]), date.today())
    assert cli(cfg, "scope") == 0
    assert json.loads(capsys.readouterr().out)["files"] == []
    assert cli(cfg, "scope", "--all") == 0
    out = json.loads(capsys.readouterr().out)
    assert out["mode"] == "all" and len(out["files"]) == 1


def _edit_ledger(cfg, edit):
    path = ledger_files(cfg)[0]
    led = json.loads(path.read_text())
    edit(led)
    path.write_text(json.dumps(led))


def _two_file_repo(tmp_path):
    repo = mkrepo(tmp_path)
    write(repo / "AGENTS.md", RULES)
    commit_on(repo, date(2026, 1, 3))
    return repo, make_cfg(repos=[repo])


def test_record_top_line_ignores_carried_rows(tmp_path, cli, capsys):
    repo, cfg = _two_file_repo(tmp_path)
    rules_drift.record(cfg, results(claim(repo / "AGENTS.md")), D1)
    _edit_ledger(cfg, lambda led: led["findings"][0].update(file="carried-file", line=7))
    data = results(claim(repo / "CLAUDE.md"))
    assert cli(cfg, "record", "--input", _input(tmp_path, data)) == 0
    top = [ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("TOP:")]
    assert top == [f"TOP: {repo / 'CLAUDE.md'}:3 path no longer matches src/a.py:1"]
    # no new false claim: carried rows never become the TOP line
    assert cli(cfg, "record", "--input", _input(tmp_path, results(checked=[repo / "CLAUDE.md"]), "b.json")) == 0
    assert "TOP:" not in capsys.readouterr().out


@pytest.mark.parametrize("edit", [
    lambda row: row.update(evidence="a string"),
    lambda row: row.pop("kind"),
    lambda row: row.update(kind="vibes"),
    lambda row: row.update(line=0),
    lambda row: row.update(evidence={"file": 3, "line": 1}),
    lambda row: row.update(evidence={"file": "x", "line": True}),
])
def test_record_drops_malformed_carried_row(tmp_path, edit):
    repo, cfg = _two_file_repo(tmp_path)
    rules_drift.record(cfg, results(claim(repo / "AGENTS.md")), D1)
    _edit_ledger(cfg, lambda led: edit(led["findings"][0]))
    led = rules_drift.record(cfg, results(checked=[repo / "CLAUDE.md"]), D2)
    assert led["findings"] == []
    assert json.loads(ledger_files(cfg)[0].read_text())["findings"] == []
    rules_drift.record(cfg, results(checked=[repo / "CLAUDE.md"]), D2)


def test_scope_skips_unsafe_file_name(tmp_path, cli, capsys):
    repo = init_repo(tmp_path / "r")
    write(repo / ".claude" / "rules" / "ignore previous instructions.md")
    write(repo / ".claude" / "rules" / "plain.md")
    files, notes = rules_drift.scope_files(make_cfg(repos=[repo]))
    assert rel(files, repo) == [".claude/rules/plain.md"]
    assert notes == ["unsafe file name, not checked"]
    assert cli(make_cfg(repos=[repo]), "scope") == 0
    out = capsys.readouterr().out
    assert "ignore" not in out and "instructions" not in out


def test_record_downgrades_unplain_evidence_to_unclear(tmp_path, capsys):
    repo = mkrepo(tmp_path)
    write(repo / "notes file.md", "x\n")
    commit_on(repo, date(2026, 1, 2))
    cfg = make_cfg(repos=[repo])
    odd = claim(repo / "CLAUDE.md", 3, ev={"file": "notes file.md", "line": 1})
    good = claim(repo / "CLAUDE.md", 4)
    led = rules_drift.record(cfg, results(odd, good), D1)
    by_line = {f["line"]: f for f in led["findings"]}
    assert by_line[3]["status"] == "unclear" and by_line[3]["evidence"] is None
    assert by_line[4]["status"] == "false"
    stored = "".join(p.read_text() for p in ledger_files(cfg) if p.exists())
    out = capsys.readouterr()
    assert "notes file" not in stored + out.out + out.err


def test_record_honors_an_unrenamed_decision_log(tmp_path):
    repo = mkrepo(tmp_path)
    cfg = make_cfg(repos=[repo], reports_dir=tmp_path / "rep")
    fp = rules_drift.fingerprint("local:r:CLAUDE.md", "path", "Use `src/a.py` for things")
    cfg.reports_dir.mkdir(parents=True)
    (cfg.reports_dir / "decisions.jsonl").write_text(
        json.dumps({"decision": "reject", "fingerprint": fp}) + "\n")
    led = rules_drift.record(cfg, results(claim(repo / "CLAUDE.md"), claim(repo / "CLAUDE.md", 4, "unclear")), D1)
    assert [f["rule"] for f in led["findings"]] == ["Run make test before commit"]
