import json
import os
import subprocess
from pathlib import Path

import pytest

import diagnose
import learn_config
from kb_audit import encode_project

SID = "11111111-1111-4111-8111-111111111111"
SID2 = "22222222-2222-4222-8222-222222222222"
TS = "2026-01-01T00:00:00.000Z"


def rec(kind, **kw):
    cwd = kw.pop("cwd", "/x")
    base = {"cwd": cwd, "timestamp": kw.pop("timestamp", TS), "sessionId": kw.pop("sessionId", SID)}
    if kind == "user":
        base.update(type="user", message={"role": "user", "content": "SENTINEL_BODY_7Q"})
    elif kind == "assistant":
        base.update(type="assistant", message={"id": "m1", "role": "assistant",
                                               "content": [{"type": "text", "text": "SENTINEL_BODY_7Q"}]})
    elif kind == "tool_use":
        base.update(type="assistant", message={"id": "m2", "role": "assistant", "content": [
            {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "SENTINEL_BODY_7Q"}}]})
    elif kind == "tool_result":
        base.update(type="user", message={"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t1", "content": "SENTINEL_BODY_7Q"}]})
    base.update(kw)
    return base


def make_session(root, folder, sid, records, trailing_newline=True):
    d = Path(root) / folder
    d.mkdir(parents=True, exist_ok=True)
    text = "\n".join(r if isinstance(r, str) else json.dumps(r) for r in records)
    if trailing_newline:
        text += "\n"
    p = d / f"{sid}.jsonl"
    p.write_text(text)
    return p


def make_cfg(kb, repos=(), **kw):
    return learn_config.LearnConfig(kb=kb, repos=tuple(repos), **kw)


def git_init(path, origin=None):
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    if origin:
        subprocess.run(["git", "-C", str(path), "remote", "add", "origin", origin], check=True)
    return path


@pytest.fixture
def personal(tmp_path):
    kb = git_init(tmp_path / "kb")
    repo = git_init(tmp_path / "repo")
    return {"kb": kb, "repo": repo, "kb_folder": encode_project(kb),
            "repo_folder": encode_project(repo), "cfg": make_cfg(kb, [repo])}


@pytest.fixture
def root():
    return diagnose.PROJECTS_ROOT


# ---- iter_lines ----

def test_iter_lines_caps_head_of_long_line(tmp_path):
    p = tmp_path / "a.jsonl"
    p.write_bytes(b"x" * (9 * 1024 * 1024) + b"\nshort\n")
    lines = list(diagnose.iter_lines(p, 100))
    assert lines[0].size == 9 * 1024 * 1024
    assert len(lines[0].head) == 100
    assert lines[0].complete is False
    assert lines[0].number == 1
    assert lines[1] == diagnose.Line(2, 5, b"short", True)


def test_iter_lines_last_line_without_newline(tmp_path):
    p = tmp_path / "a.jsonl"
    p.write_bytes(b"one\ntwo")
    lines = list(diagnose.iter_lines(p, 100))
    assert [(l.number, l.size, l.head, l.complete) for l in lines] == [
        (1, 3, b"one", True), (2, 3, b"two", True)]


# ---- locate ----

def test_locate_finds_session_by_id(personal, root):
    p = make_session(root, personal["repo_folder"], SID, [rec("user", cwd=str(personal["repo"]))])
    found = diagnose.find_transcript(SID, personal["cfg"])
    assert found == p
    t = diagnose.check_transcript(found, personal["cfg"])
    assert t.session_id == SID and t.subagent is False


def test_locate_latest_picks_newest_in_cwd_folder(personal, root):
    cwd = str(personal["repo"])
    a = make_session(root, personal["repo_folder"], SID, [rec("user", cwd=cwd)])
    b = make_session(root, personal["repo_folder"], SID2, [rec("user", cwd=cwd, sessionId=SID2)])
    os.utime(a, (2000, 2000))
    os.utime(b, (1000, 1000))
    assert diagnose.find_transcript("latest", personal["cfg"], cwd=personal["repo"]) == a
    os.utime(b, (3000, 3000))
    assert diagnose.find_transcript("latest", personal["cfg"], cwd=personal["repo"]) == b


def test_locate_latest_without_session_refused(personal):
    with pytest.raises(diagnose.Refused, match="no session found"):
        diagnose.find_transcript("latest", personal["cfg"], cwd=personal["repo"])


def _add_subagents(root, folder, sid, stems, cwd):
    d = Path(root) / folder / sid / "subagents"
    d.mkdir(parents=True)
    for s in stems:
        (d / f"{s}.jsonl").write_text(json.dumps(rec("user", cwd=cwd)) + "\n")


def test_locate_lists_subagents(personal, root, monkeypatch, capsys):
    cwd = str(personal["repo"])
    make_session(root, personal["repo_folder"], SID, [rec("user", cwd=cwd), rec("assistant", cwd=cwd)])
    _add_subagents(root, personal["repo_folder"], SID, ["agent-b", "agent-a"], cwd)
    monkeypatch.setattr(diagnose, "_load_cfg", lambda path=None: personal["cfg"])
    assert diagnose.main(["locate", SID]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == f"SESSION: {SID}"
    assert out[1] == f"FIRST: {TS}"
    assert out[2] == "LINES: 2"
    assert out[3:] == ["SUBAGENT: agent-a", "SUBAGENT: agent-b"]


def test_subagent_with_foreign_cwd_not_listed(personal, root):
    cwd = str(personal["repo"])
    p = make_session(root, personal["repo_folder"], SID, [rec("user", cwd=cwd)])
    _add_subagents(root, personal["repo_folder"], SID, ["agent-a"], cwd)
    _add_subagents_foreign = root / personal["repo_folder"] / SID / "subagents" / "agent-x.jsonl"
    _add_subagents_foreign.write_text(json.dumps(rec("user", cwd="/elsewhere/x")) + "\n")
    t = diagnose.check_transcript(p, personal["cfg"])
    assert [f.stem for f in diagnose.subagent_files(t, None, personal["cfg"])] == ["agent-a"]
    with pytest.raises(TypeError):  # cfg is required: the check can never be skipped
        diagnose.subagent_files(t, None)


def test_locate_without_subagents_prints_none(personal, root, monkeypatch, capsys):
    make_session(root, personal["repo_folder"], SID, [rec("assistant", cwd=str(personal["repo"]))])
    monkeypatch.setattr(diagnose, "_load_cfg", lambda path=None: personal["cfg"])
    assert diagnose.main(["locate", SID]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out == [f"SESSION: {SID}", "FIRST: -", "LINES: 1"]


def test_worktree_folder_allowed(personal, root):
    wt = personal["repo"] / ".claude" / "worktrees" / "a"
    wt.mkdir(parents=True)
    folder = personal["repo_folder"] + "--claude-worktrees-a"
    assert folder == encode_project(wt)
    p = make_session(root, folder, SID, [rec("user", cwd=str(wt))])
    assert diagnose.check_transcript(p, personal["cfg"]).session_id == SID


# ---- the personal gate ----

def test_refuses_non_personal_folder(personal, root, tmp_path):
    other = tmp_path / "work"
    p = make_session(root, encode_project(other), SID, [rec("user", cwd=str(other))])
    with pytest.raises(diagnose.Refused, match="not a personal session"):
        diagnose.check_transcript(p, personal["cfg"])


def test_refuses_before_reading(personal, root, tmp_path):
    other = tmp_path / "work"
    p = make_session(root, encode_project(other), SID, [rec("user", cwd=str(other))])
    p.chmod(0o000)
    try:
        with pytest.raises(diagnose.Refused):
            diagnose.check_transcript(p, personal["cfg"])
    finally:
        p.chmod(0o600)


def test_refuses_personal_folder_with_foreign_cwd(personal, root):
    p = make_session(root, personal["repo_folder"], SID, [rec("user", cwd="/elsewhere/x")])
    with pytest.raises(diagnose.Refused, match="not a personal session"):
        diagnose.check_transcript(p, personal["cfg"])


def test_refuses_cwd_not_matching_folder_name(personal, root):
    p = make_session(root, personal["repo_folder"], SID,
                     [rec("user", cwd=str(personal["repo"] / "sub"))])
    with pytest.raises(diagnose.Refused, match="not a personal session"):
        diagnose.check_transcript(p, personal["cfg"])


def test_refuses_excluded_owner_repo(tmp_path, root):
    repo = git_init(tmp_path / "repo", origin="git@github.com:Corp/x.git")
    cfg = make_cfg(tmp_path / "kb", [repo], exclude_owners=("Corp",))
    p = make_session(root, encode_project(repo), SID, [rec("user", cwd=str(repo))])
    with pytest.raises(diagnose.Refused, match="not a personal session"):
        diagnose.check_transcript(p, cfg)


def test_refuses_symlinked_transcript(personal, root, tmp_path):
    real = tmp_path / "real.jsonl"
    real.write_text(json.dumps(rec("user", cwd=str(personal["repo"]))) + "\n")
    d = root / personal["repo_folder"]
    d.mkdir()
    link = d / f"{SID}.jsonl"
    link.symlink_to(real)
    with pytest.raises(diagnose.Refused):
        diagnose.check_transcript(link, personal["cfg"])


def test_refuses_symlinked_folder(personal, root, tmp_path):
    real = tmp_path / "realdir"
    real.mkdir()
    (real / f"{SID}.jsonl").write_text(json.dumps(rec("user", cwd=str(personal["repo"]))) + "\n")
    link = root / personal["repo_folder"]
    link.symlink_to(real, target_is_directory=True)
    with pytest.raises(diagnose.Refused):
        diagnose.check_transcript(link / f"{SID}.jsonl", personal["cfg"])
    with pytest.raises(diagnose.Refused, match="no session found"):
        diagnose.find_transcript(SID, personal["cfg"])


def test_refuses_path_outside_projects_root(personal, tmp_path):
    p = make_session(tmp_path / "elsewhere", personal["repo_folder"], SID,
                     [rec("user", cwd=str(personal["repo"]))])
    with pytest.raises(diagnose.Refused):
        diagnose.check_transcript(p, personal["cfg"])


def test_refuses_bad_layout(personal, root):
    d = root / personal["repo_folder"] / "x" / "y"
    d.mkdir(parents=True)
    p = d / f"{SID}.jsonl"
    p.write_text(json.dumps(rec("user", cwd=str(personal["repo"]))) + "\n")
    with pytest.raises(diagnose.Refused):
        diagnose.check_transcript(p, personal["cfg"])


def test_session_id_must_be_uuid(personal):
    for bad in ("../x", "a b", "ABC", SID + '"} or vector(1)', ""):
        with pytest.raises(ValueError):
            diagnose.resolve_session(bad, personal["cfg"])
    for bad in ("a b", "ABC", SID + '"} or vector(1)'):
        with pytest.raises(diagnose.Refused):
            diagnose.find_transcript(bad, personal["cfg"])
    with pytest.raises(ValueError):
        diagnose.diagnosis_dir(personal["cfg"], SID + '"} or vector(1)')


def test_cwd_must_have_no_dotdot(personal, root):
    cwd = str(personal["repo"]) + "/../repo"
    p = make_session(root, personal["repo_folder"], SID, [rec("user", cwd=cwd)])
    with pytest.raises(diagnose.Refused):
        diagnose.check_transcript(p, personal["cfg"])


def test_cwd_found_among_first_records_skipping_bad_lines(personal, root):
    cwd = str(personal["repo"])
    p = make_session(root, personal["repo_folder"], SID, ["not json", {"type": "x"}, rec("user", cwd=cwd)])
    assert diagnose.check_transcript(p, personal["cfg"]).session_id == SID


# ---- resolve_session ----

def test_resolve_session_by_id_and_stem(personal, root):
    cwd = str(personal["repo"])
    make_session(root, personal["repo_folder"], SID, [rec("user", cwd=cwd)])
    _add_subagents(root, personal["repo_folder"], SID, ["agent-a", "agent-b"], cwd)
    main_t = diagnose.resolve_session(SID, personal["cfg"])
    assert main_t.subagent is False and main_t.session_id == SID
    sub = diagnose.resolve_session(SID, personal["cfg"], stem="agent-b")
    assert sub.subagent is True and sub.stem == "agent-b"
    assert sub.session_id == SID and sub.parent_id == SID
    assert sub.path.name == "agent-b.jsonl"


def test_resolve_session_rejects_bad_stem(personal, root, monkeypatch):
    opened = []
    real_open = Path.open
    monkeypatch.setattr(Path, "open", lambda self, *a, **k: (opened.append(self), real_open(self, *a, **k))[1])
    for bad in ("../x", "a b", ""):
        with pytest.raises(ValueError):
            diagnose.resolve_session(SID, personal["cfg"], stem=bad)
    assert opened == []


def test_resolve_session_unknown_stem_refused(personal, root):
    make_session(root, personal["repo_folder"], SID, [rec("user", cwd=str(personal["repo"]))])
    with pytest.raises(diagnose.Refused, match="no session found"):
        diagnose.resolve_session(SID, personal["cfg"], stem="nope")


# ---- diagnosis folder and private writes ----

def test_diagnosis_dir_refuses_inside_kb_or_repo(personal, tmp_path):
    kb, repo = personal["kb"], personal["repo"]
    ok = make_cfg(kb, [repo], reports_dir=tmp_path / "out")
    assert diagnose.diagnosis_dir(ok, SID) == tmp_path / "out" / "diagnoses" / SID
    assert not (tmp_path / "out").exists()
    for inside in (kb / "learn", repo / "reports"):
        inside.mkdir(exist_ok=True)
        with pytest.raises(diagnose.Refused, match="diagnosis folder must not be inside"):
            diagnose.diagnosis_dir(make_cfg(kb, [repo], reports_dir=inside), SID)
    link = tmp_path / "link"
    link.symlink_to(kb / "learn", target_is_directory=True)
    with pytest.raises(diagnose.Refused):
        diagnose.diagnosis_dir(make_cfg(kb, [repo], reports_dir=link), SID)


def test_private_modes(tmp_path):
    old = os.umask(0)
    try:
        d = diagnose.make_private_dir(tmp_path / "a" / "b")
        assert d.is_dir()
        assert (tmp_path / "a").stat().st_mode & 0o777 == 0o700
        assert d.stat().st_mode & 0o777 == 0o700
        seen = []
        real_replace = os.replace

        def spy(src, dst):
            seen.append(os.stat(src).st_mode & 0o777)
            return real_replace(src, dst)

        os.replace = spy
        try:
            diagnose.write_private(d / "f.txt", "hello")
        finally:
            os.replace = real_replace
        assert seen == [0o600]
        assert (d / "f.txt").stat().st_mode & 0o777 == 0o600
        assert (d / "f.txt").read_text() == "hello"
        assert [p.name for p in d.iterdir()] == ["f.txt"]
        diagnose.write_private(d / "f.txt", "again")
        assert (d / "f.txt").read_text() == "again"
    finally:
        os.umask(old)


def test_make_private_dir_leaves_existing_parent(tmp_path):
    (tmp_path / "p").mkdir(mode=0o740)
    (tmp_path / "p").chmod(0o740)
    diagnose.make_private_dir(tmp_path / "p" / "c")
    assert (tmp_path / "p").stat().st_mode & 0o777 == 0o740


def test_make_private_dir_refuses_symlink(tmp_path):
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real", target_is_directory=True)
    with pytest.raises(diagnose.Refused):
        diagnose.make_private_dir(tmp_path / "link")
    (tmp_path / "dangling").symlink_to(tmp_path / "nowhere")
    with pytest.raises(diagnose.Refused):
        diagnose.make_private_dir(tmp_path / "dangling" / "c")


def test_write_private_refuses_symlink(tmp_path):
    target = tmp_path / "target.txt"
    target.write_text("keep")
    link = tmp_path / "out.txt"
    link.symlink_to(target)
    with pytest.raises(diagnose.Refused):
        diagnose.write_private(link, "x")
    assert target.read_text() == "keep"


# ---- CLI ----

def test_locate_cli_prints_lines(personal, root, monkeypatch, capsys):
    make_session(root, personal["repo_folder"], SID,
                 [rec("assistant", cwd=str(personal["repo"])), rec("user", cwd=str(personal["repo"]),
                                                                    timestamp="2026-02-02T10:00:00Z")])
    monkeypatch.setattr(diagnose, "_load_cfg", lambda path=None: personal["cfg"])
    assert diagnose.main(["locate", SID]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == f"SESSION: {SID}"
    assert out[1] == "FIRST: 2026-02-02T10:00:00Z"
    assert out[2] == "LINES: 2"


def test_locate_cli_prints_no_paths(tmp_path, root, monkeypatch, capsys):
    odd = git_init(tmp_path / "odd $(x) repo")
    cfg = make_cfg(tmp_path / "kb", [odd])
    folder = encode_project(odd)
    make_session(root, folder, SID, [rec("user", cwd=str(odd))])
    _add_subagents(root, folder, SID, ["agent-a"], str(odd))
    monkeypatch.setattr(diagnose, "_load_cfg", lambda path=None: cfg)
    assert diagnose.main(["locate", SID]) == 0
    out = capsys.readouterr().out
    assert "TRANSCRIPT:" not in out
    assert "/" not in out
    assert "odd" not in out and "$(" not in out and folder not in out
    assert "SUBAGENT: agent-a" in out.splitlines()


def test_locate_cli_refusal_exits_2(personal, root, tmp_path, monkeypatch, capsys):
    other = tmp_path / "workrepo"
    p = make_session(root, encode_project(other), SID, [rec("user", cwd=str(other))])
    monkeypatch.setattr(diagnose, "_load_cfg", lambda path=None: personal["cfg"])
    assert diagnose.main(["locate", str(p)]) == 2
    cap = capsys.readouterr()
    assert cap.out == ""
    assert cap.err.startswith("diagnose locate: ")
    assert "workrepo" not in cap.err and encode_project(other) not in cap.err
    assert diagnose.main(["locate", "ABC"]) == 2
    assert capsys.readouterr().out == ""
