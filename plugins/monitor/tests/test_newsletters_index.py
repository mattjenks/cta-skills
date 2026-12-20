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
        'domains = ["example.com"]\n'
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
        'domains = ["example.com"]\n'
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
                      'senders = ["a@example.com"]\ndomains = ["example.com"]\n'
                      f'repos = ["{variant}", "{variant / "sub"}"]\n')
    roots = newsletters.allowed_roots(newsletters.load_settings(config), newsletters.read_config(config))
    assert roots == []
