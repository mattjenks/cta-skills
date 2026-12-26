"""The script that writes an approved rule. Temporary folders, configs and bare remotes only."""

import datetime
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

PLUGINS = Path(__file__).resolve().parents[2]
SCRIPT = PLUGINS / "core" / "skills" / "update-principles" / "scripts" / "update_principles.py"
TODAY = datetime.date.today().isoformat()
NEW_TEXT = "Label every widget crate. Use the blue tags."
OWNER_NOTE = f"*(yours, {TODAY})*"

RULES = """# Widgets

## Topics

| Weight | Topic |
|--------|-------|
| top | widgets |

## Rules

- **W1. Count the widgets before packing.** *(yours, 2026-01-01)*
- **W2. Stack the widgets in the dry room** and keep the door closed
  when the room is in use. *(yours, 2026-01-02)*
- **W7. Weigh each widget crate.** *(yours, 2026-01-03)*

## Other

Words that stay.
"""


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """No test can reach the real home, config or git setup."""
    home = tmp_path / "home"
    home.mkdir()
    gitconfig = tmp_path / "gitconfig"
    gitconfig.write_bytes(b"")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("CTA_CONFIG", str(tmp_path / "config.toml"))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(gitconfig))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for role in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{role}_NAME", "Sample Person")
        monkeypatch.setenv(f"GIT_{role}_EMAIL", "sample@example.invalid")
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        monkeypatch.delenv(name, raising=False)


def git(cwd, *args):
    r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, check=False)
    assert r.returncode == 0, r.stderr.decode(errors="replace")
    return r.stdout.decode("utf-8").strip()


def set_config(folder, extra=""):
    cfg = Path(os.environ["CTA_CONFIG"])
    cfg.write_bytes(f"[principles]\ndir = {json.dumps(str(folder))}\n{extra}".encode("utf-8"))


def plain(tmp_path, content=RULES, name="widgets"):
    """A principles folder that is in no repository."""
    folder = tmp_path / "principles"
    folder.mkdir(exist_ok=True)
    (folder / f"{name}.md").write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
    set_config(folder)
    return folder / f"{name}.md"


class Repo:
    def __init__(self, tmp_path, content=RULES, branch="main", head="main"):
        self.tmp = tmp_path
        self.remote = tmp_path / "remote.git"
        self.top = tmp_path / "checkout"
        self.folder = self.top / "principles"
        self.file = self.folder / "widgets.md"
        subprocess.run(["git", "init", "-q", "--bare", f"--initial-branch={head}", str(self.remote)], check=True)
        subprocess.run(["git", "init", "-q", "--initial-branch=main", str(self.top)], check=True)
        self.folder.mkdir()
        self.file.write_bytes(content.encode("utf-8"))
        git(self.top, "add", "-A")
        git(self.top, "commit", "-qm", "start")
        git(self.top, "remote", "add", "origin", str(self.remote))
        git(self.top, "push", "-q", "origin", f"main:{branch}")
        set_config(self.folder)

    def state(self):
        return (git(self.top, "status", "--porcelain"), git(self.top, "symbolic-ref", "HEAD"),
                git(self.top, "rev-parse", "HEAD"), self.file.read_bytes())

    def refs(self):
        return git(self.remote, "for-each-ref", "--format=%(refname) %(objectname)")

    def local_branches(self):
        return git(self.top, "for-each-ref", "--format=%(refname)", "refs/heads").splitlines()

    def worktrees(self):
        return git(self.top, "worktree", "list", "--porcelain").count("worktree ")

    def move(self, content, path="principles/widgets.md", branch="main"):
        """Someone else pushes a change."""
        other = self.tmp / "other"
        if not other.exists():
            subprocess.run(["git", "clone", "-q", str(self.remote), str(other)], check=True)
        (other / path).write_bytes(content.encode("utf-8"))
        git(other, "add", "-A")
        git(other, "commit", "-qm", "another change")
        git(other, "push", "-q", "origin", f"HEAD:{branch}")

    def merge(self, branch):
        git(self.remote, "update-ref", "refs/heads/main", f"refs/heads/{branch}")

    def hook(self, name, script):
        path = self.top / ".git" / "hooks" / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(f"#!/bin/sh\n{script}\n".encode("utf-8"))
        path.chmod(0o755)


def request(tmp_path, **changes):
    doc = {"schema": "cta.research.rule", "version": 1, "action": "add", "file": "widgets", "rule_id": None,
           "text": NEW_TEXT, "source": None, "source_type": None, "url": None, **changes}
    path = tmp_path / "request.json"
    path.write_bytes(json.dumps(doc).encode("utf-8"))
    return path


def run(*args):
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], capture_output=True, text=True, check=False)


def ok(*args):
    r = run(*args)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def refused(*args, says=None):
    r = run(*args)
    assert r.returncode == 2, (r.returncode, r.stdout, r.stderr)
    assert r.stdout == ""
    assert r.stderr.startswith("update-principles: ") and r.stderr.count("\n") == 1, r.stderr
    if says:
        assert says in r.stderr, r.stderr
    return r.stderr


def preview(req, *extra):
    return ok("preview", "--request", req, *extra)


def apply(req, code, *extra):
    return ok("apply", "--request", req, "--approved", code, *extra)


# --- preview ---


def test_preview_of_an_owner_add(tmp_path):
    target = plain(tmp_path)
    req = request(tmp_path)
    out = preview(req)
    assert list(out) == ["file", "action", "rule_id", "now", "new", "origin", "source", "url", "rules", "mode",
                         "folder", "approval"]
    assert out["new"] == f"- **W8. Label every widget crate.** Use the blue tags. {OWNER_NOTE}"
    assert (out["file"], out["action"], out["rule_id"], out["now"]) == ("widgets", "add", "W8", None)
    assert (out["origin"], out["source"], out["url"]) == ("typed by the owner", None, None)
    assert (out["rules"], out["mode"], out["folder"]) == (4, "in_place", str(target.parent.resolve()))
    assert len(out["approval"]) == 64
    assert target.read_bytes() == RULES.encode("utf-8")


def test_preview_of_a_change_shows_the_whole_rule(tmp_path):
    plain(tmp_path)
    out = preview(request(tmp_path, action="change", rule_id="W2"))
    assert out["now"] == ("- **W2. Stack the widgets in the dry room** and keep the door closed\n"
                          "  when the room is in use. *(yours, 2026-01-02)*")
    assert (out["rule_id"], out["rules"]) == ("W2", 3)


def test_new_rule_wraps_at_100_and_never_splits_a_word(tmp_path):
    plain(tmp_path)
    text = "Widgets " + "go in the marked crate " * 8 + "today."
    new = preview(request(tmp_path, text=text))["new"].split("\n")
    assert len(new) > 1
    assert all(len(line) <= 100 for line in new)
    assert all(line.startswith("  ") and not line.startswith("   ") for line in new[1:])
    assert " ".join(line.strip() for line in new) == f"- **W8. {text}** {OWNER_NOTE}"


@pytest.mark.parametrize("mark", ["2026.", "2026)"])
def test_no_later_line_reads_as_a_list(tmp_path, mark):
    plain(tmp_path)
    # "- **W8. Go.**", 21 words of "abc" and "ab" fill 100 characters, so the number would start line two.
    text = "Go. Abc " + "abc " * 20 + f"ab {mark} Then stop."
    new = preview(request(tmp_path, text=text))["new"].split("\n")
    assert len(new) > 1
    assert not any(line.strip().startswith(mark) for line in new[1:])
    assert " ".join(line.strip() for line in new).count(mark) == 1


def test_refused_when_no_width_avoids_a_list_line(tmp_path):
    target = plain(tmp_path)
    text = "Abc " + "2026. " * 30 + "end."
    refused("preview", "--request", request(tmp_path, text=text), says="list")
    assert target.read_bytes() == RULES.encode("utf-8")


@pytest.mark.parametrize(("source_type", "source", "name"), [
    ("feed", "Widget Weekly", "Widget Weekly"),
    ("post", "Sample Maker", "Sample Maker"),
    ("feed", "Someone Else", "a feed"),
    ("post", "Someone Else", "a post"),
    ("newsletter", "Crate News", "a newsletter"),
    ("page", "Crate News", "the web"),
    ("", None, "the web"),
    ("feed", "Bad *name*", "a feed"),
    ("feed", "L" * 61, "a feed"),
])
def test_note_of_a_web_rule(tmp_path, source_type, source, name):
    plain(tmp_path)
    set_config(tmp_path / "principles", (
        "[monitor.newsletters]\n"
        'feeds = [{name = "Widget Weekly", url = "https://example.com/f"}, {name = "Bad *name*"}, '
        f'{{name = "{"L" * 61}"}}]\n'
        'people = [{name = "Sample Maker", handle = "sample"}]\n'))
    req = request(tmp_path, source_type=source_type, source=source, url="https://example.com/a")
    out = preview(req)
    assert out["new"].replace("\n ", "").endswith(f"*(suggested, from {name}, {TODAY})*")
    assert (out["origin"], out["source"], out["url"]) == ("came from the web", source, "https://example.com/a")


def test_replace_keeps_the_web_origin_and_source(tmp_path):
    plain(tmp_path)
    req = request(tmp_path, source_type="feed", source="Crate News", url="https://example.com/a")
    out = preview(req, "--replace", "W7")
    assert (out["action"], out["rule_id"], out["origin"]) == ("change", "W7", "came from the web")
    assert (out["source"], out["url"], out["rules"]) == ("Crate News", "https://example.com/a", 3)
    assert out["now"] == "- **W7. Weigh each widget crate.** *(yours, 2026-01-03)*"
    assert "suggested, from a feed" in out["new"]


def test_text_file_replaces_the_text(tmp_path):
    plain(tmp_path)
    words = tmp_path / "words.txt"
    words.write_bytes(b"Seal every widget crate twice.\r\n")
    req = request(tmp_path, source_type="post", source="x")
    out = preview(req, "--text-file", words)
    assert out["new"].startswith("- **W8. Seal every widget crate twice.** *(suggested")
    assert out["origin"] == "came from the web"


# --- refusals ---


@pytest.mark.parametrize("changes", [
    {"schema": "other"}, {"version": 2}, {"version": True}, {"action": "remove"}, {"file": "readme"},
    {"file": "../widgets"}, {"file": 3}, {"rule_id": "W1"}, {"action": "change", "rule_id": None},
    {"action": "change", "rule_id": "w1"}, {"source": 4}, {"source_type": 4}, {"url": []},
])
def test_bad_request(tmp_path, changes):
    plain(tmp_path)
    refused("preview", "--request", request(tmp_path, **changes), says="request")


@pytest.mark.parametrize("key", ["schema", "version", "action", "file", "rule_id", "text", "source",
                                 "source_type", "url"])
def test_every_request_key_must_be_there(tmp_path, key):
    plain(tmp_path)
    req = request(tmp_path)
    doc = json.loads(req.read_bytes())
    del doc[key]
    req.write_bytes(json.dumps(doc).encode("utf-8"))
    refused("preview", "--request", req, says="request")


@pytest.mark.parametrize("content", [b"", b"not json", b"[1]", b"\xff\xfe", b"[" * 60000, b" " * 70000])
def test_request_that_cannot_be_read(tmp_path, content):
    plain(tmp_path)
    req = tmp_path / "request.json"
    req.write_bytes(content)
    refused("preview", "--request", req, says="request")


def test_request_over_64_kib(tmp_path):
    plain(tmp_path)
    req = request(tmp_path)
    req.write_bytes(req.read_bytes() + b" " * (64 * 1024))
    refused("preview", "--request", req, says="request")


@pytest.mark.parametrize("text", ["too short", "See example.com for the widget list.", "A widget\nrule that is long."])
def test_bad_rule_text_is_refused_in_preview_and_apply(tmp_path, text):
    target = plain(tmp_path)
    req = request(tmp_path, text=text)
    for args in (["preview"], ["apply", "--approved", "0" * 64]):
        assert text not in refused(*args, "--request", req)
    assert target.read_bytes() == RULES.encode("utf-8")


def test_bad_arguments_are_not_repeated(tmp_path):
    plain(tmp_path)
    assert "SECRETWORD" not in refused("preview", "--request", request(tmp_path), "--SECRETWORD")
    assert "SECRETWORD" not in refused("preview", "--request", request(tmp_path), "--replace", "SECRETWORD")


@pytest.mark.parametrize("config", ["", "[principles]\n", '[principles]\ndir = "relative"\n'])
def test_no_folder_names_init_principles(tmp_path, config):
    Path(os.environ["CTA_CONFIG"]).write_bytes(config.encode("utf-8"))
    refused("preview", "--request", request(tmp_path), says="/core:init-principles")


def test_broken_config_is_not_repeated(tmp_path):
    Path(os.environ["CTA_CONFIG"]).write_bytes(b"SECRETWORD = [")
    assert "SECRETWORD" not in refused("preview", "--request", request(tmp_path))


def test_config_option(tmp_path):
    plain(tmp_path)
    other = tmp_path / "other.toml"
    other.write_bytes(Path(os.environ["CTA_CONFIG"]).read_bytes())
    Path(os.environ["CTA_CONFIG"]).unlink()
    assert preview(request(tmp_path), "--config", other)["rule_id"] == "W8"


def test_gigatech_folder_is_refused(tmp_path):
    folder = tmp_path / "gigatech-kb" / "principles"
    folder.mkdir(parents=True)
    (folder / "widgets.md").write_bytes(RULES.encode("utf-8"))
    set_config(folder)
    refused("preview", "--request", request(tmp_path), says="gigatech-kb")


@pytest.mark.parametrize("content", [None, b"\xff\xfe", RULES.encode("utf-8") + b"x" * (64 * 1024)])
def test_rule_file_that_cannot_be_used(tmp_path, content):
    target = plain(tmp_path, content or "")
    if content is None:
        target.unlink()
    refused("preview", "--request", request(tmp_path), says="file")


@pytest.mark.parametrize("repo", [False, True])
def test_linked_rule_file_is_refused(tmp_path, repo):
    target = Repo(tmp_path).file if repo else plain(tmp_path)
    real = tmp_path / "real.md"
    real.write_bytes(RULES.encode("utf-8"))
    target.unlink()
    try:
        target.symlink_to(real)
    except OSError:
        pytest.skip("links cannot be made here")
    refused("preview", "--request", request(tmp_path), says="link")
    assert real.read_bytes() == RULES.encode("utf-8")


@pytest.mark.parametrize("action", ["add", "change"])
def test_file_with_no_numbered_rule(tmp_path, action):
    plain(tmp_path, "# Widgets\n\n## Rules\n\n- Keep them dry.\n")
    req = request(tmp_path, action=action, rule_id=None if action == "add" else "W1")
    refused("preview", "--request", req, says="numbered rule")


def test_add_of_a_rule_the_file_holds(tmp_path):
    plain(tmp_path)
    req = request(tmp_path, text="Count the widgets, before packing!")
    refused("preview", "--request", req, says="already")


def test_change_to_the_same_words(tmp_path):
    plain(tmp_path)
    req = request(tmp_path, action="change", rule_id="W1", text="Count the widgets before packing!")
    refused("preview", "--request", req, says="already")


@pytest.mark.parametrize("content", [RULES, RULES.replace("W1.", "W3.").replace("W2.", "W3.")])
def test_change_needs_the_id_exactly_once(tmp_path, content):
    plain(tmp_path, content)
    rule_id = "W9" if content == RULES else "W3"
    refused("preview", "--request", request(tmp_path, action="change", rule_id=rule_id), says="once")


@pytest.mark.parametrize("args", [{"action": "change", "rule_id": "W7"}, {}])
def test_rule_with_an_indented_second_part(tmp_path, args):
    content = RULES.replace("2026-01-03)*\n", "2026-01-03)*\n\n  A second part of the rule.\n")
    target = plain(tmp_path, content)
    refused("preview", "--request", request(tmp_path, **args), says="second part")
    assert target.read_bytes() == content.encode("utf-8")


@pytest.mark.parametrize("char", ["\f", "\v", "\u2028", "\u0085", "\x1c", "\r"])
def test_other_line_breaks_are_refused(tmp_path, char):
    content = RULES.replace("Words that stay.", f"Words{char}that stay.")
    target = plain(tmp_path, content)
    refused("preview", "--request", request(tmp_path), says="line break")
    assert target.read_bytes() == content.encode("utf-8")


# --- apply in place ---


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("bom", [b"", b"\xef\xbb\xbf"])
def test_apply_change_keeps_every_other_byte(tmp_path, newline, bom):
    content = bom + RULES.replace("\n", newline).encode("utf-8")
    target = plain(tmp_path, content)
    req = request(tmp_path, action="change", rule_id="W2")
    out = apply(req, preview(req)["approval"])
    assert out == {"changed": True, "mode": "in_place", "file": "widgets", "rule_id": "W2", "branch": None,
                   "base": None, "repo": None}
    old = ("- **W2. Stack the widgets in the dry room** and keep the door closed\n"
           "  when the room is in use. *(yours, 2026-01-02)*").replace("\n", newline).encode("utf-8")
    new = f"- **W2. Label every widget crate.** Use the blue tags. {OWNER_NOTE}".encode("utf-8")
    assert target.read_bytes() == content.replace(old, new)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_apply_add_goes_after_the_last_rule(tmp_path, newline):
    content = RULES.replace("\n", newline)
    target = plain(tmp_path, content)
    req = request(tmp_path)
    apply(req, preview(req)["approval"])
    mark = f"2026-01-03)*{newline}"
    new = f"- **W8. Label every widget crate.** Use the blue tags. {OWNER_NOTE}{newline}"
    assert target.read_bytes() == content.replace(mark, mark + new).encode("utf-8")


@pytest.mark.parametrize("action", ["add", "change"])
@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_no_newline_at_the_end_is_kept(tmp_path, action, newline):
    head = newline.join(["# Widgets", "", "## Rules", "", "- **W1. Count the widgets.**"])
    target = plain(tmp_path, head)
    req = request(tmp_path, action=action, rule_id=None if action == "add" else "W1")
    out = preview(req)
    apply(req, out["approval"])
    want = head + newline + out["new"] if action == "add" else head.replace("- **W1. Count the widgets.**", out["new"])
    assert target.read_bytes() == want.encode("utf-8")


def test_next_number_follows_the_prefix_of_the_last_rule(tmp_path):
    plain(tmp_path, "## Rules\n\n- **WIDGETS-9. Count them all.**\n- **W3. Keep them dry.**\n"
                    "- **WIDGETS-4. Stack them low.**\n")
    assert preview(request(tmp_path))["rule_id"] == "WIDGETS-10"


def test_apply_with_a_wrong_code(tmp_path):
    target = plain(tmp_path)
    for code in ("0" * 64, "", "é"):
        refused("apply", "--request", request(tmp_path), "--approved", code, says="show it again")
    assert target.read_bytes() == RULES.encode("utf-8")


def test_apply_after_the_text_file_changed(tmp_path):
    target = plain(tmp_path)
    words = tmp_path / "words.txt"
    words.write_bytes(b"Seal every widget crate twice.")
    req = request(tmp_path)
    code = preview(req, "--text-file", words)["approval"]
    words.write_bytes(b"Seal every widget crate three times.")
    refused("apply", "--request", req, "--text-file", words, "--approved", code, says="show it again")
    assert target.read_bytes() == RULES.encode("utf-8")


def test_apply_after_the_file_changed(tmp_path):
    target = plain(tmp_path)
    req = request(tmp_path)
    code = preview(req)["approval"]
    changed = RULES.replace("Words that stay.", "Other words.").encode("utf-8")
    target.write_bytes(changed)
    refused("apply", "--request", req, "--approved", code, says="show it again")
    assert target.read_bytes() == changed


def test_apply_twice_in_place_writes_once(tmp_path):
    target = plain(tmp_path)
    req = request(tmp_path)
    code = preview(req)["approval"]
    apply(req, code)
    after = target.read_bytes()
    refused("apply", "--request", req, "--approved", code)
    assert target.read_bytes() == after


def test_repository_with_no_remote_is_in_place(tmp_path):
    target = plain(tmp_path)
    subprocess.run(["git", "init", "-q", "--initial-branch=main", str(target.parent)], check=True)
    req = request(tmp_path)
    out = preview(req)
    assert out["mode"] == "in_place"
    assert apply(req, out["approval"])["repo"] is None
    assert b"W8." in target.read_bytes()


def test_repository_that_git_cannot_read(tmp_path):
    target = plain(tmp_path)
    (target.parent / ".git").write_bytes(b"not a git folder\n")
    refused("preview", "--request", request(tmp_path), says="git")
    assert target.read_bytes() == RULES.encode("utf-8")


# --- pull request ---


def test_apply_pushes_one_branch_and_leaves_the_checkout(tmp_path):
    repo = Repo(tmp_path)
    req = request(tmp_path, title="**SECRETWORD** [x](https://example.com)", source="SECRETWORD",
                  source_type="feed", url="https://example.com/SECRETWORD")
    before = repo.state()
    out = preview(req)
    assert (out["mode"], out["folder"]) == ("pull_request", str(repo.folder.resolve()))
    done = apply(req, out["approval"])
    branch = f"principles/widgets-w8-{out['approval'][:8]}"
    assert done == {"changed": True, "mode": "pull_request", "file": "widgets", "rule_id": "W8", "branch": branch,
                    "base": "main", "repo": done["repo"]}
    assert Path(done["repo"]).resolve() == repo.top.resolve()
    assert repo.state() == before
    assert repo.worktrees() == 1
    assert git(repo.remote, "log", "-1", "--format=%B", branch) == "docs(principles): add widgets W8"
    assert git(repo.remote, "diff", "--name-only", "main", branch) == "principles/widgets.md"
    pushed = git(repo.remote, "show", f"{branch}:principles/widgets.md")
    assert out["new"] in pushed
    assert "SECRETWORD" not in pushed + branch
    assert git(repo.remote, "rev-parse", "main") == git(repo.top, "rev-parse", "HEAD")


def test_no_local_branch_is_left_after_a_push(tmp_path):
    repo = Repo(tmp_path)
    req = request(tmp_path)
    branch = apply(req, preview(req)["approval"])["branch"]
    assert f"refs/heads/{branch}" in repo.refs()
    assert repo.local_branches() == ["refs/heads/main"]
    assert "ctaprinciples" not in git(repo.top, "config", "--list", "--local")


def test_change_commit_says_update_and_keeps_crlf(tmp_path):
    repo = Repo(tmp_path, RULES.replace("\n", "\r\n"))
    req = request(tmp_path, action="change", rule_id="W7")
    done = apply(req, preview(req)["approval"])
    assert git(repo.remote, "log", "-1", "--format=%B", done["branch"]) == "docs(principles): update widgets W7"
    r = subprocess.run(["git", "-C", str(repo.remote), "show", f"{done['branch']}:principles/widgets.md"],
                       capture_output=True, check=True)
    old = b"- **W7. Weigh each widget crate.** *(yours, 2026-01-03)*"
    new = f"- **W7. Label every widget crate.** Use the blue tags. {OWNER_NOTE}".encode("utf-8")
    assert r.stdout == RULES.replace("\n", "\r\n").encode("utf-8").replace(old, new)


def test_the_remote_file_is_read_not_the_local_one(tmp_path):
    repo = Repo(tmp_path)
    repo.move(RULES.replace("W7.", "W9."))
    repo.file.write_bytes(RULES.replace("W7.", "W20.").encode("utf-8"))
    before = repo.state()
    assert preview(request(tmp_path))["rule_id"] == "W10"
    assert repo.state() == before


def test_remote_moved_on_the_same_file(tmp_path):
    repo = Repo(tmp_path)
    req = request(tmp_path)
    code = preview(req)["approval"]
    repo.move(RULES.replace("Words that stay.", "Other words."))
    refs = repo.refs()
    refused("apply", "--request", req, "--approved", code, says="show it again")
    assert repo.refs() == refs
    assert repo.local_branches() == ["refs/heads/main"]


def test_apply_twice_before_the_merge(tmp_path):
    repo = Repo(tmp_path)
    req = request(tmp_path)
    code = preview(req)["approval"]
    first = apply(req, code)
    refs = repo.refs()
    assert apply(req, code) == {**first, "changed": False}
    assert repo.refs() == refs
    assert repo.worktrees() == 1
    refused("apply", "--request", req, "--approved", "0" * 64, says="show it again")


def test_after_the_merge_nothing_is_written_twice(tmp_path):
    repo = Repo(tmp_path)
    req = request(tmp_path)
    code = preview(req)["approval"]
    repo.merge(apply(req, code)["branch"])
    refs = repo.refs()
    refused("apply", "--request", req, "--approved", code, says="already")
    refused("preview", "--request", req, says="already")
    assert repo.refs() == refs
    assert preview(request(tmp_path, text="Seal every widget crate twice."))["rule_id"] == "W9"


def test_failed_fetch(tmp_path):
    repo = Repo(tmp_path)
    git(repo.top, "remote", "set-url", "origin", str(tmp_path / "SECRETWORD"))
    assert "SECRETWORD" not in refused("preview", "--request", request(tmp_path), says="fetched")


def test_no_default_branch_on_the_remote(tmp_path):
    repo = Repo(tmp_path, branch="trunk", head="gone")
    refused("preview", "--request", request(tmp_path), says="default branch")
    assert repo.local_branches() == ["refs/heads/main"]


@pytest.mark.parametrize(("branch", "head"), [("master", "gone"), ("trunk", "trunk")])
def test_other_default_branches(tmp_path, branch, head):
    repo = Repo(tmp_path, branch=branch, head=head)
    git(repo.top, "fetch", "-q", "origin")
    if head == "trunk":
        git(repo.top, "remote", "set-head", "origin", "trunk")
    req = request(tmp_path)
    assert apply(req, preview(req)["approval"])["base"] == branch


def test_file_that_is_not_on_the_default_branch(tmp_path):
    repo = Repo(tmp_path)
    (repo.folder / "crates.md").write_bytes(RULES.encode("utf-8"))
    refused("preview", "--request", request(tmp_path, file="crates"), says="default branch")


def test_linked_file_on_the_default_branch(tmp_path):
    repo = Repo(tmp_path)
    blob = git(repo.top, "rev-parse", "HEAD:principles/widgets.md")
    git(repo.top, "update-index", "--cacheinfo", f"120000,{blob},principles/widgets.md")
    git(repo.top, "commit", "-qm", "link")
    git(repo.top, "push", "-q", "origin", "main")
    refused("preview", "--request", request(tmp_path), says="regular file")


@pytest.mark.parametrize("hook", ["pre-commit", "pre-push"])
def test_a_failing_hook_leaves_nothing(tmp_path, hook):
    repo = Repo(tmp_path)
    repo.hook(hook, "echo SECRETWORD >&2\nexit 1")
    req = request(tmp_path)
    code = preview(req)["approval"]
    before, refs = repo.state(), repo.refs()
    assert "SECRETWORD" not in refused("apply", "--request", req, "--approved", code)
    assert (repo.state(), repo.refs()) == (before, refs)
    assert repo.local_branches() == ["refs/heads/main"]
    assert repo.worktrees() == 1


def test_a_hook_that_changes_the_commit_stops_the_push(tmp_path):
    repo = Repo(tmp_path)
    repo.hook("pre-commit", "echo extra > extra.txt\ngit add extra.txt")
    req = request(tmp_path)
    code = preview(req)["approval"]
    refs = repo.refs()
    refused("apply", "--request", req, "--approved", code, says="approved")
    assert repo.refs() == refs
    assert repo.local_branches() == ["refs/heads/main"]
    assert repo.worktrees() == 1


def pushed_then_removed(tmp_path):
    """The marked local branch of a run that was stopped, with no branch on the remote."""
    repo = Repo(tmp_path)
    req = request(tmp_path)
    code = preview(req)["approval"]
    branch = apply(req, code)["branch"]
    tip = git(repo.remote, "rev-parse", f"refs/heads/{branch}")
    git(repo.top, "branch", "--no-track", branch, tip)
    git(repo.top, "config", f"branch.{branch}.ctaPrinciples", tip)
    git(repo.remote, "update-ref", "-d", f"refs/heads/{branch}")
    return repo, req, code, branch


def test_a_leftover_branch_of_this_script_does_not_block(tmp_path):
    repo, req, code, branch = pushed_then_removed(tmp_path)
    assert apply(req, code)["changed"] is True
    assert f"refs/heads/{branch}" in repo.refs()


@pytest.mark.parametrize("folder_left", [True, False])
@pytest.mark.parametrize("stopped", ["before the commit", "after the commit"])
def test_a_run_stopped_with_its_worktree_does_not_block(tmp_path, monkeypatch, stopped, folder_left):
    repo, req, code, branch = pushed_then_removed(tmp_path)
    temp = tmp_path / "temp"
    temp.mkdir()
    for name in ("TMPDIR", "TEMP", "TMP"):
        monkeypatch.setenv(name, str(temp))
    if stopped == "before the commit":
        git(repo.top, "branch", "-f", branch, "main")
        git(repo.top, "config", f"branch.{branch}.ctaPrinciples", git(repo.top, "rev-parse", "main"))
    left = temp / "cta-principles-x1" / "tree"
    git(repo.top, "worktree", "add", "-q", str(left), branch)
    if not folder_left:
        shutil.rmtree(left.parent)
    assert apply(req, code)["changed"] is True
    assert f"refs/heads/{branch}" in repo.refs()
    assert repo.worktrees() == 1
    assert repo.local_branches() == ["refs/heads/main"]


def test_the_branch_is_marked_before_the_commit(tmp_path):
    """So a run that is stopped at any later point can be cleared."""
    repo = Repo(tmp_path)
    repo.hook("pre-commit", 'b=$(git symbolic-ref --short HEAD)\n'
                            f'git config --get "branch.$b.ctaPrinciples" > "{(tmp_path / "mark").as_posix()}"')
    req = request(tmp_path)
    apply(req, preview(req)["approval"])
    assert (tmp_path / "mark").read_text().strip() == git(repo.top, "rev-parse", "main")


def test_bold_does_not_end_at_an_abbreviation(tmp_path):
    Repo(tmp_path)
    shown = preview(request(tmp_path, text="Label every crate, e.g. with a tag. Keep it dry."))
    assert "Label every crate, e.g. with a tag.** Keep it dry." in " ".join(shown["new"].split())


@pytest.mark.parametrize("case", ["checked out", "same name elsewhere", "moved", "not ours"])
def test_a_local_branch_that_is_kept(tmp_path, case):
    repo, req, code, branch = pushed_then_removed(tmp_path)
    if case == "checked out":
        git(repo.top, "worktree", "add", "-q", str(tmp_path / "wt"), branch)
    elif case == "same name elsewhere":
        mine = tmp_path / "cta-principles-mine" / "tree"
        git(repo.top, "worktree", "add", "-q", str(mine), branch)
        (mine / "work.txt").write_bytes(b"not committed")
    elif case == "moved":
        git(repo.top, "branch", "-f", branch, "main")
    else:
        git(repo.top, "config", "--unset", f"branch.{branch}.ctaPrinciples")
    tip = git(repo.top, "rev-parse", branch)
    refs = repo.refs()
    refused("apply", "--request", req, "--approved", code, says="local branch")
    assert git(repo.top, "rev-parse", branch) == tip
    assert repo.refs() == refs
    if case == "same name elsewhere":
        assert (mine / "work.txt").read_bytes() == b"not committed"


def test_git_environment_of_a_caller_is_ignored(tmp_path, monkeypatch):
    Repo(tmp_path)
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "nowhere"))
    assert preview(request(tmp_path))["mode"] == "pull_request"


def test_loads_by_path():
    spec = importlib.util.spec_from_file_location("update_principles_by_path", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert callable(module.main)
