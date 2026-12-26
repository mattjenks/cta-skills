import json
import shutil
import stat
from pathlib import Path

import pytest

import newsletters
from test_newsletters_extract import run, run_ok

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "newsletters"
MARKER = "SECRET-GIGATECH-MARKER-91"


@pytest.fixture
def kb(tmp_path):
    dest = tmp_path / "kb"
    shutil.copytree(FIXTURES / "kb", dest)
    return dest


@pytest.fixture(autouse=True)
def _forbidden(tmp_path, monkeypatch):
    """Point the forbidden root at a fake folder so tests never touch the real one."""
    fake = tmp_path / "fake-gigatech-kb"
    fake.mkdir(exist_ok=True)
    (fake / "secret.md").write_text(MARKER)
    monkeypatch.setenv("CTA_FORBIDDEN_ROOT", str(fake))
    return fake


def index(tmp_path, capsys, kb, *extra, config=None):
    argv = ["index", "--out", str(tmp_path / "out"), "--kb", str(kb),
            "--plugins", str(FIXTURES / "plugins"), "--no-gh"]
    if config:
        argv += ["--config", str(config)]
    return run_ok(argv + list(extra), capsys)


def load(result, key):
    return json.loads(Path(result[key]).read_text())


def test_needs_from_kb(tmp_path, capsys, kb):
    needs = load(index(tmp_path, capsys, kb), "needs_path")["needs"]
    texts = " | ".join(n["text"] for n in needs)
    assert "Speed up widget parsing" in texts
    assert "Report renders in under a second" in texts
    assert "Add retry" not in texts
    assert "Widgets load from disk" not in texts
    by_id = {n["id"]: n for n in needs}
    build = by_id["alpha:build:1"]
    assert build["kind"] == "build" and build["project"] == "alpha"
    assert build["path"].endswith("projects/alpha/README.md") and build["line"] == 7
    assert "alpha:build:2" not in by_id
    assert by_id["alpha:question:1"]["kind"] == "question"
    assert by_id["alpha:question:1"]["line"] == 13
    assert "alpha:question:2" not in by_id
    assert by_id["alpha:F1"]["kind"] == "prd"
    assert by_id["alpha:backlog:1"]["kind"] == "backlog"
    assert not any(k.startswith("alpha:backlog:2") for k in by_id)
    assert by_id["focus:1"]["kind"] == "focus"


def test_needs_priority_order(tmp_path, capsys, kb):
    (kb / "projects" / "beta").mkdir()
    (kb / "projects" / "beta" / "backlog.md").write_text("- Do the beta thing\n")
    needs = load(index(tmp_path, capsys, kb), "needs_path")["needs"]
    by_id = {n["id"]: n for n in needs}
    assert by_id["alpha:backlog:1"]["priority"] == 1
    assert by_id["beta:backlog:1"]["priority"] == 3  # two sections + 1


def test_built_lists_skills_and_designs(tmp_path, capsys, kb):
    built = load(index(tmp_path, capsys, kb), "built_path")["built"]
    skill = next(b for b in built if b["kind"] == "skill")
    assert skill["name"] == "widget-report"
    assert "Builds a report from widget files" in skill["summary"]
    design = next(b for b in built if b["kind"] == "design")
    assert design["name"] == "Widget cache design"
    assert "approved" in design["summary"]


def test_built_lists_scripts_mcp_and_repo(tmp_path, capsys, kb):
    plugins = tmp_path / "plugins"
    (plugins / "p" / "scripts").mkdir(parents=True)
    (plugins / "p" / "scripts" / "tool.py").write_text('"""Does the tool thing."""\n')
    (plugins / "p" / ".mcp.json").write_text(json.dumps({"mcpServers": {"srv": {"command": "x"}}}))
    (kb / "README.md").write_text("# KB\n\nMy notes.\n")
    result = run_ok(["index", "--out", str(tmp_path / "out"), "--kb", str(kb),
                     "--plugins", str(plugins), "--no-gh"], capsys)
    built = load(result, "built_path")["built"]
    kinds = {b["kind"]: b for b in built}
    assert kinds["script"]["name"] == "tool.py" and "tool thing" in kinds["script"]["summary"]
    assert kinds["mcp"]["name"] == "srv"
    assert kinds["repo"]["summary"] == "My notes."


def test_index_cache(tmp_path, capsys, kb):
    assert index(tmp_path, capsys, kb)["rebuilt"] is True
    assert index(tmp_path, capsys, kb)["rebuilt"] is False
    with (kb / "projects" / "alpha" / "backlog.md").open("a") as f:
        f.write("| Another open row | Open |\n")
    assert index(tmp_path, capsys, kb)["rebuilt"] is True


def test_triage_view_capped(tmp_path, capsys, kb):
    plugins = tmp_path / "plugins"
    for n in range(2000):
        skill = plugins / "p" / "skills" / f"s{n}"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text(f"---\nname: skill-{n}\ndescription: {'long ' * 60}\n---\n")
    result = run_ok(["index", "--out", str(tmp_path / "out"), "--kb", str(kb),
                     "--plugins", str(plugins), "--no-gh"], capsys)
    view = Path(result["view_path"]).read_text()
    assert len(view.encode()) <= 12 * 1024
    assert all(len(line) <= 160 for line in view.splitlines())
    for need in load(result, "needs_path")["needs"]:
        assert any(line.startswith(need["id"] + " | ") for line in view.splitlines())
    assert any(line.startswith("skill-") and ": " in line for line in view.splitlines())


def test_index_never_reads_gigatech(tmp_path, capsys, kb, _forbidden):
    parent = tmp_path
    gig = _forbidden
    (gig / "sub").mkdir()
    (gig / "sub" / "README.md").write_text(MARKER)
    (gig / "README.md").write_text(MARKER)
    (gig / "projects" / "p").mkdir(parents=True)
    (gig / "projects" / "p" / "README.md").write_text(f"# P\n\n## Build order\n\n1. {MARKER}\n")
    link = tmp_path / "link-to-gig"
    link.symlink_to(gig)
    (kb / "projects" / "x").symlink_to(gig / "projects" / "p")
    config = tmp_path / "config.toml"
    config.write_text(
        "[monitor.newsletters]\n"
        'senders = ["a@example.com"]\n'
        f'repos = ["{gig}", "{gig / "sub"}", "{link}", "{parent}"]\n')
    result = index(tmp_path, capsys, kb, config=config)
    for path in (tmp_path / "out").iterdir():
        assert MARKER not in path.read_text()
    notes = " ".join(result["notes"])
    assert str(gig) in notes and str(gig / "sub") in notes and str(link) in notes and str(parent) in notes
    assert "projects/x" in notes
    settings = newsletters.load_settings(config)
    roots = newsletters.allowed_roots(settings, newsletters.read_config(config))
    assert parent.resolve() not in roots
    assert all(not newsletters.is_forbidden(r) for r in roots)


def test_forbidden_default_always_checked(tmp_path):
    default = Path("~/Development/gigatech-kb").expanduser()
    assert newsletters.is_forbidden(default / "anything.md")
    assert newsletters.is_forbidden(default)
    assert not newsletters.is_forbidden(tmp_path / "ok.md")


def test_gh_failure_is_a_note(tmp_path, capsys, kb, monkeypatch):
    empty = tmp_path / "empty-bin"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    result = run_ok(["index", "--out", str(tmp_path / "out"), "--kb", str(kb),
                     "--plugins", str(FIXTURES / "plugins")], capsys)
    assert any("gh" in n for n in result["notes"])
    assert not any(n["id"].startswith("gh:") for n in load(result, "needs_path")["needs"])


def test_gh_output_becomes_needs_and_built(tmp_path, capsys, kb, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    gh = bin_dir / "gh"
    gh.write_text(
        "#!/bin/sh\n"
        'case "$1 $2" in\n'
        '  "repo list") echo \'[{"name":"alpha-repo","nameWithOwner":"o/alpha-repo",'
        '"description":"An alpha repo","repositoryTopics":[{"name":"python"}],'
        '"primaryLanguage":{"name":"Python"}}]\' ;;\n'
        '  "issue list") echo \'[{"number":7,"title":"Fix the alpha bug"}]\' ;;\n'
        "  *) exit 1 ;;\n"
        "esac\n")
    gh.chmod(gh.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", str(bin_dir))
    result = run_ok(["index", "--out", str(tmp_path / "out"), "--kb", str(kb),
                     "--plugins", str(FIXTURES / "plugins")], capsys)
    need = next(n for n in load(result, "needs_path")["needs"] if n["id"] == "gh:alpha-repo#7")
    assert need["kind"] == "issue" and need["text"] == "Fix the alpha bug" and need["priority"] == 3
    entry = next(b for b in load(result, "built_path")["built"] if b["kind"] == "gh_repo")
    assert entry["name"] == "alpha-repo" and "An alpha repo" in entry["summary"]
    assert "python" in entry["summary"].lower()


def test_index_prints_filtered_roots(tmp_path, capsys, kb, _forbidden):
    ok_repo = tmp_path / "ok-repo"
    ok_repo.mkdir()
    config = tmp_path / "config.toml"
    config.write_text(
        "[monitor.newsletters]\n"
        'senders = ["a@example.com"]\n'
        f'repos = ["{_forbidden}", "{ok_repo}"]\n')
    result = index(tmp_path, capsys, kb, config=config)
    roots = result["roots"]
    assert str(kb.resolve()) in roots and str(ok_repo.resolve()) in roots
    assert all(not newsletters.is_forbidden(Path(r)) for r in roots)
    assert str(_forbidden.resolve()) not in roots


def test_forbidden_case_variant(tmp_path, _forbidden):
    variant = Path(str(_forbidden.resolve()).swapcase())
    assert str(variant) != str(_forbidden.resolve())
    assert newsletters.is_forbidden(variant)
    assert newsletters.is_forbidden(variant / "secret.md")
    assert newsletters.contains_forbidden(Path(str(_forbidden.resolve().parent).swapcase()))
    default = Path(str(Path("~/Development/gigatech-kb").expanduser()).swapcase())
    assert newsletters.is_forbidden(default / "anything.md")
    config = tmp_path / "config.toml"
    config.write_text("[monitor.newsletters]\n"
                      'senders = ["a@example.com"]\n'
                      f'repos = ["{variant}", "{variant / "sub"}"]\n')
    roots = newsletters.allowed_roots(newsletters.load_settings(config), newsletters.read_config(config))
    assert roots == []


TOPICS = ("# Testing\n\n## Topics\n\n| Weight | Topic |\n|---|---|\n| top | Fast widget tests |\n"
          "| medium | Widget fixtures |\n\n| Weight | Topic |\n|---|---|\n| top | Second table |\n\n## Rules\n\n| Weight | Topic |\n|---|---|\n| top | Not a topic |\n\n"
          "- **WIDGET-1. Example.** Text.\n")


@pytest.fixture
def folder(tmp_path):
    path = tmp_path / "principles"
    path.mkdir()
    (path / "testing.md").write_text(TOPICS)
    return path


def principles_config(tmp_path, value):
    config = tmp_path / "config.toml"
    config.write_text(f"[principles]\ndir = {json.dumps(str(value) if isinstance(value, Path) else value)}\n")
    return config


def indexed(tmp_path, capsys, kb, value):
    result = index(tmp_path, capsys, kb, config=principles_config(tmp_path, value))
    return result, load(result, "needs_path")


def topic_rows(doc):
    return [n for n in doc["needs"] if n["kind"] == "topic"]


def has_alpha(doc):
    return any(n["id"] == "alpha:backlog:1" for n in doc["needs"])


def test_topics_become_needs(tmp_path, capsys, kb, folder):
    _, doc = indexed(tmp_path, capsys, kb, folder)
    first, second = topic_rows(doc)
    assert [first["id"], second["id"]] == ["topic:testing:1", "topic:testing:2"]
    assert [first["weight"], second["weight"]] == ["top", "medium"]
    assert first["text"] == "Testing: Fast widget tests"
    assert [first["priority"], second["priority"]] == [1, 3]
    assert [first["line"], second["line"]] == [7, 8]
    assert first["project"] == ""
    assert first["path"] == str((folder / "testing.md").resolve())
    assert doc["errors"] == []


def test_topics_lead_the_view(tmp_path, capsys, kb, folder):
    result, _ = indexed(tmp_path, capsys, kb, folder)
    assert Path(result["view_path"]).read_text().splitlines()[0].startswith("topic:testing:1 | ")


def test_no_principles_section_adds_no_topics(tmp_path, capsys, kb):
    doc = load(index(tmp_path, capsys, kb, config=tmp_path / "none.toml"), "needs_path")
    assert topic_rows(doc) == []
    assert doc["errors"] == []


def test_principles_folder_is_an_allowed_root(tmp_path, capsys, kb, folder):
    result, _ = indexed(tmp_path, capsys, kb, folder)
    assert str(folder.resolve()) in result["roots"]


@pytest.mark.parametrize("text", ['principles = "x"\n', "[principles]\ndir = 3\n",
                                  '[principles]\ndir = ""\n'])
def test_bad_principles_setting_is_an_error_line(tmp_path, capsys, kb, text):
    config = tmp_path / "config.toml"
    config.write_text(text)
    doc = load(index(tmp_path, capsys, kb, config=config), "needs_path")
    assert doc["errors"] == ["principles: dir is not set to a folder path"]
    assert has_alpha(doc)


def test_missing_folder_is_an_error_line(tmp_path, capsys, kb):
    result, doc = indexed(tmp_path, capsys, kb, tmp_path / "nowhere")
    assert doc["errors"] == ["principles: the folder was not found"]
    assert has_alpha(doc)
    assert str(tmp_path / "nowhere") not in result["roots"]


def test_forbidden_folder_is_never_read(tmp_path, capsys, kb, _forbidden):
    (_forbidden / "leak.md").write_text(f"## Topics\n\n| W | T |\n|---|---|\n| top | {MARKER} |\n")
    for target in (_forbidden, _forbidden / "sub"):
        target.mkdir(exist_ok=True)
        result, doc = indexed(tmp_path, capsys, kb, target)
        assert doc["errors"] == ["principles: the folder is not allowed"]
        assert str(target.resolve()) not in result["roots"]
        for path in (tmp_path / "out").iterdir():
            assert MARKER not in path.read_text()


def test_folder_holding_forbidden_is_refused(tmp_path, capsys, kb):
    (tmp_path / "leak.md").write_text(f"## Topics\n\n| W | T |\n|---|---|\n| top | {MARKER} |\n")
    result, doc = indexed(tmp_path, capsys, kb, tmp_path)
    assert doc["errors"] == ["principles: the folder is not allowed"]
    assert topic_rows(doc) == []
    assert str(tmp_path.resolve()) not in result["roots"]


@pytest.mark.parametrize("value", ["principles", "~nosuchuser/x", "/a\u0000b"])
def test_relative_unknown_user_and_nul_paths_are_error_lines(tmp_path, capsys, kb, value):
    _, doc = indexed(tmp_path, capsys, kb, value)
    assert doc["errors"] == ["principles: dir is not set to a folder path"]
    run_path = tmp_path / "run"
    (run_path / "newsletters").mkdir(parents=True)
    (run_path / "newsletters" / "shortlist.json").write_text(json.dumps({"shortlist": []}))
    config = tmp_path / "config.toml"
    config.write_text(config.read_text() + '[monitor.newsletters]\nsenders = ["a@example.com"]\n')
    run_ok(["merge", "--run", str(run_path), "--index", str(tmp_path / "out"), "--config", str(config),
            "--read", str(tmp_path / "no-read.json"), "--fit", str(tmp_path / "no-fit.json"),
            "--out", str(tmp_path / "envelope.json"), "--articles", str(tmp_path / "articles.json")], capsys)


@pytest.mark.parametrize("mode", [0o000, 0o700])
def test_unlistable_or_empty_folder_reports_no_topics(tmp_path, capsys, kb, mode):
    empty = tmp_path / "empty"
    empty.mkdir()
    if mode == 0:
        (empty / "testing.md").write_text(TOPICS)
    empty.chmod(mode)
    try:
        _, doc = indexed(tmp_path, capsys, kb, empty)
    finally:
        empty.chmod(0o700)
    assert doc["errors"] == ["principles: no topics were found"]
    assert has_alpha(doc)


def test_principles_folder_is_not_listed_as_built(tmp_path, capsys, kb, folder):
    (folder / "README.md").write_text("# P\n\nNotes.\n")
    result, _ = indexed(tmp_path, capsys, kb, folder)
    assert not any(b["id"] == "repo:principles" for b in load(result, "built_path")["built"])


def test_symlinked_topic_file_into_forbidden_is_not_read(tmp_path, capsys, kb, folder, _forbidden):
    (_forbidden / "leak.md").write_text(f"## Topics\n\n| W | T |\n|---|---|\n| top | {MARKER} |\n")
    (folder / "leak.md").symlink_to(_forbidden / "leak.md")
    _, doc = indexed(tmp_path, capsys, kb, folder)
    assert doc["errors"] == ["principles: leak.md could not be read"]
    for path in (tmp_path / "out").iterdir():
        assert MARKER not in path.read_text()


def test_bad_weight_row_is_reported_and_keeps_numbering(tmp_path, capsys, kb, folder):
    (folder / "testing.md").write_text("## Topics\n\n| Weight | Topic |\n|---|---|\n| top | A |\n"
                                       "| huge | B |\n| high | C |\n| top | |\n")
    _, doc = indexed(tmp_path, capsys, kb, folder)
    assert [n["id"] for n in topic_rows(doc)] == ["topic:testing:1", "topic:testing:3"]
    assert topic_rows(doc)[1]["priority"] == 2
    assert doc["errors"] == ["principles: testing.md line 6 has no valid weight or topic",
                             "principles: testing.md line 8 has no valid weight or topic"]


def test_topic_weight_ignores_letter_case(tmp_path, capsys, kb, folder):
    (folder / "testing.md").write_text("## Topics\n\n| Weight | Topic |\n|---|---|\n| Top | A |\n| HIGH | B |\n")
    _, doc = indexed(tmp_path, capsys, kb, folder)
    assert [(n["weight"], n["priority"]) for n in topic_rows(doc)] == [("top", 1), ("high", 2)]
    assert doc["errors"] == []


def test_readme_and_odd_names_are_skipped(tmp_path, capsys, kb, folder):
    (folder / "ReadMe.md").write_text(TOPICS)
    (folder / "Odd Name.md").write_text(TOPICS)
    (folder / "plain.md").write_text("# No topics here\n")
    _, doc = indexed(tmp_path, capsys, kb, folder)
    assert [n["id"] for n in topic_rows(doc)] == ["topic:testing:1", "topic:testing:2"]
    assert doc["errors"] == []


def test_unreadable_topic_file_is_an_error_line(tmp_path, capsys, kb, folder):
    locked = folder / "locked.md"
    locked.write_text(TOPICS)
    locked.chmod(0o000)
    try:
        _, doc = indexed(tmp_path, capsys, kb, folder)
    finally:
        locked.chmod(0o600)
    assert doc["errors"] == ["principles: locked.md could not be read"]
    assert len(topic_rows(doc)) == 2


def test_index_rebuilds_when_folder_disappears(tmp_path, capsys, kb, folder):
    assert indexed(tmp_path, capsys, kb, folder)[0]["rebuilt"] is True
    assert indexed(tmp_path, capsys, kb, folder)[0]["rebuilt"] is False
    shutil.rmtree(folder)
    assert indexed(tmp_path, capsys, kb, folder)[0]["rebuilt"] is True


def test_errors_are_in_the_index_hash(tmp_path, capsys, kb):
    empty = tmp_path / "empty"
    empty.mkdir()
    assert indexed(tmp_path, capsys, kb, empty)[0]["rebuilt"] is True
    assert indexed(tmp_path, capsys, kb, empty)[0]["rebuilt"] is False
    empty.rmdir()
    assert indexed(tmp_path, capsys, kb, empty)[0]["rebuilt"] is True


def test_oserror_from_the_folder_is_an_error_line(tmp_path, capsys, kb, folder, monkeypatch):
    real = Path.is_dir
    target = folder.resolve()

    def is_dir(self, *args, **kwargs):
        if self == target:
            raise OSError("boom")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "is_dir", is_dir)
    result, doc = indexed(tmp_path, capsys, kb, folder)
    assert doc["errors"] == ["principles: dir is not set to a folder path"]
    assert str(target) not in result["roots"]
    assert has_alpha(doc)


def test_index_format_is_in_the_hash(tmp_path, capsys, kb, monkeypatch):
    assert index(tmp_path, capsys, kb)["rebuilt"] is True
    assert index(tmp_path, capsys, kb)["rebuilt"] is False
    monkeypatch.setattr(newsletters, "INDEX_FORMAT", 99, raising=False)
    assert index(tmp_path, capsys, kb)["rebuilt"] is True


def focus_needs_for(tmp_path, capsys, kb, text):
    (kb / "priorities" / "personal-focus.md").write_text(text)
    needs = load(index(tmp_path, capsys, kb), "needs_path")["needs"]
    return [n for n in needs if n["kind"] == "focus"]


def test_focus_items_become_needs(tmp_path, capsys, kb):
    first, second = focus_needs_for(tmp_path, capsys, kb, (
        "# Personal focus\n\n## Building\n\n"
        "- **Widget** cache → [plan](../projects/alpha/README.md)\n"
        "- Read [the notes](notes.md) before\n"
        "  the next build\n"
        "- ~~Old thing~~\n"))
    assert (first["id"], first["line"], first["text"]) == ("focus:1.1", 5, "Building: Widget cache")
    assert (second["id"], second["line"], second["text"]) == (
        "focus:1.2", 6, "Building: Read the notes before the next build")
    assert first["priority"] == second["priority"] == 1


def test_nested_focus_item_is_part_of_its_parent(tmp_path, capsys, kb):
    first, second = focus_needs_for(tmp_path, capsys, kb,
                                    "# F\n\n## Making\n\n- Build a jig\n  - sub item\n- Sand it\n")
    assert first["text"] == "Making: Build a jig - sub item"
    assert second["id"] == "focus:1.2"


def test_ticked_sub_item_does_not_hide_an_open_item(tmp_path, capsys, kb):
    (need,) = focus_needs_for(tmp_path, capsys, kb, (
        "# F\n\n## Making\n\n- Widget work\n  - [x] first\n  - second\n"
        "- [x] Sand it\n  - open detail\n"))
    assert (need["id"], need["line"]) == ("focus:1.1", 5)
    assert need["text"].startswith("Making: Widget work")


def test_second_focus_section_numbers_its_items(tmp_path, capsys, kb):
    _, second = focus_needs_for(tmp_path, capsys, kb,
                                "# F\n\n## Building\n\n- One\n\n## Making\n\n- Two\n")
    assert (second["id"], second["text"], second["priority"]) == ("focus:2.1", "Making: Two", 2)


def test_focus_section_without_items_keeps_its_heading(tmp_path, capsys, kb):
    (need,) = focus_needs_for(tmp_path, capsys, kb, "# F\n\n## Making\n\nSmall experiments.\n")
    assert (need["id"], need["text"], need["line"], need["priority"]) == ("focus:1", "Making", 3, 1)
