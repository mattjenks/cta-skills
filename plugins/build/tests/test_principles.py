"""principles.py: which of the owner's principles files the skills may read."""

import json
import sys
from pathlib import Path

import pytest

import principles

BUILD = Path(__file__).resolve().parent.parent
WINDOWS = sys.platform == "win32"


@pytest.fixture(autouse=True)
def _isolated_config(tmp_path, monkeypatch):
    monkeypatch.setenv("CTA_CONFIG", str(tmp_path / "absent.toml"))


def run(capsys, *argv: str) -> dict:
    assert principles.main(list(argv)) == 0
    return json.loads(capsys.readouterr().out)


def set_home(monkeypatch, path: Path) -> None:
    monkeypatch.setenv("HOME", str(path))
    monkeypatch.setenv("USERPROFILE", str(path))  # Windows reads this one


def write_config(tmp_path: Path, text: str, name: str = "config.toml") -> str:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return str(path)


def dir_config(tmp_path: Path, folder, name: str = "config.toml") -> str:
    # json.dumps gives a valid TOML basic string, escapes included
    return write_config(tmp_path, f"[principles]\ndir = {json.dumps(str(folder))}\n", name)


def make_folder(path: Path, *names: str) -> Path:
    path.mkdir(parents=True)
    for name in names:
        (path / name).write_text("# Invented\n\nPrefer small widgets.\n", encoding="utf-8")
    return path


NOTHING = {"dir": None, "files": [], "note": None}


def test_no_config_file(tmp_path, capsys):
    assert run(capsys, "--config", str(tmp_path / "none.toml")) == NOTHING


def test_no_principles_section(tmp_path, capsys):
    assert run(capsys, "--config", write_config(tmp_path, 'kb = "/x"\n')) == NOTHING


def test_good_folder_in_name_order(tmp_path, capsys):
    folder = make_folder(tmp_path / "rules", "testing.md", "api.md", "data-2.md")
    out = run(capsys, "--config", dir_config(tmp_path, folder))
    root = folder.resolve()
    assert out == {"dir": str(root), "note": None, "files": [
        {"name": n, "path": str(root / f"{n}.md")} for n in ("api", "data-2", "testing")]}


def test_readme_and_odd_names_are_skipped(tmp_path, capsys):
    folder = make_folder(tmp_path / "rules", "ReadMe.md", "Odd Name.md", "Upper.md", "-lead.md",
                         "notes.txt", "a" * 41 + ".md", "testing.md")
    (folder / "sub.md").mkdir()
    out = run(capsys, "--config", dir_config(tmp_path, folder))
    assert [f["name"] for f in out["files"]] == ["testing"]


def test_cta_config_is_used(tmp_path, capsys, monkeypatch):
    folder = make_folder(tmp_path / "rules", "testing.md")
    monkeypatch.setenv("CTA_CONFIG", dir_config(tmp_path, folder))
    assert run(capsys)["dir"] == str(folder.resolve())


def test_config_flag_wins_over_cta_config(tmp_path, capsys, monkeypatch):
    first = make_folder(tmp_path / "from-env", "env.md")
    second = make_folder(tmp_path / "from-flag", "flag.md")
    monkeypatch.setenv("CTA_CONFIG", dir_config(tmp_path, first, "env.toml"))
    out = run(capsys, "--config", dir_config(tmp_path, second, "flag.toml"))
    assert out["dir"] == str(second.resolve())


UNSET = "principles: dir is not set to a folder path"


def refused(capsys, config: str, note: str) -> None:
    assert run(capsys, "--config", config) == {"dir": None, "files": [], "note": note}


@pytest.mark.parametrize("text", [
    'principles = "x"\n',
    "[principles]\n",
    "[principles]\ndir = 3\n",
    '[principles]\ndir = ""\n',
    '[principles]\ndir = "principles"\n',
    pytest.param('[principles]\ndir = "~nosuchuser/x"\n', marks=pytest.mark.skipif(
        WINDOWS, reason="Windows guesses a home folder for any user name")),
    '[principles]\ndir = "/a\\u0000b"\n',
], ids=["not-a-table", "no-dir", "number", "empty", "relative", "unknown-user", "nul"])
def test_bad_dir_setting(tmp_path, capsys, text):
    refused(capsys, write_config(tmp_path, text), UNSET)


def test_broken_toml(tmp_path, capsys):
    refused(capsys, write_config(tmp_path, "[principles\n"), "principles: the config could not be read")


def test_config_not_utf8(tmp_path, capsys):
    path = tmp_path / "config.toml"
    path.write_bytes(b'[principles]\ndir = "\xff"\n')
    refused(capsys, str(path), "principles: the config could not be read")


def test_config_that_is_a_folder(tmp_path, capsys):
    refused(capsys, str(tmp_path), "principles: the config could not be read")


def test_missing_folder(tmp_path, capsys):
    refused(capsys, dir_config(tmp_path, tmp_path / "gone"), "principles: the folder was not found")


def test_folder_with_no_usable_file(tmp_path, capsys):
    folder = make_folder(tmp_path / "rules", "README.md", "Odd Name.md")
    refused(capsys, dir_config(tmp_path, folder), "principles: the folder has no usable file")


@pytest.mark.skipif(WINDOWS, reason="chmod does not stop listing a folder")
def test_unlistable_folder(tmp_path, capsys):
    folder = make_folder(tmp_path / "rules", "testing.md")
    folder.chmod(0o000)
    try:
        refused(capsys, dir_config(tmp_path, folder), "principles: the folder could not be listed")
    finally:
        folder.chmod(0o755)


def test_note_never_holds_config_content(tmp_path, capsys):
    marker = "MARKER-VALUE-7"
    for text in (f'other = "{marker}"\n[principles]\ndir = 3\n',
                 f'other = "{marker}"\n[principles]\ndir = "{marker}"\n',
                 f'[principles]\ndir = "/nowhere/{marker}"\n',
                 f'other = "{marker}"\n[principles\n'):
        out = run(capsys, "--config", write_config(tmp_path, text))
        assert out["note"].startswith("principles:")
        assert marker not in json.dumps(out)


FORBIDDEN = "principles: the folder is not allowed"


@pytest.mark.parametrize("relative", ["GigaTech-KB", "gigatech-kb/principles"])
def test_forbidden_folder(tmp_path, capsys, relative):
    folder = make_folder(tmp_path / relative, "testing.md")
    refused(capsys, dir_config(tmp_path, folder), FORBIDDEN)


def test_symlinked_folder_into_forbidden(tmp_path, capsys):
    target = make_folder(tmp_path / "gigatech-kb" / "rules", "testing.md")
    link = tmp_path / "rules"
    link.symlink_to(target, target_is_directory=True)
    refused(capsys, dir_config(tmp_path, link), FORBIDDEN)


def test_symlinked_file_into_forbidden_is_left_out(tmp_path, capsys):
    target = make_folder(tmp_path / "gigatech-kb", "secret.md") / "secret.md"
    folder = make_folder(tmp_path / "rules", "testing.md")
    (folder / "linked.md").symlink_to(target)
    out = run(capsys, "--config", dir_config(tmp_path, folder))
    assert [f["name"] for f in out["files"]] == ["testing"]
    (folder / "testing.md").unlink()
    refused(capsys, dir_config(tmp_path, folder), "principles: the folder has no usable file")


def test_principles_copies_identical():
    plan_copy = BUILD.parent / "plan" / "scripts" / "principles.py"
    assert plan_copy.read_bytes() == (BUILD / "scripts" / "principles.py").read_bytes()


def test_tilde_in_dir_is_expanded(tmp_path, capsys, monkeypatch):
    set_home(monkeypatch, tmp_path)
    folder = make_folder(tmp_path / "rules", "testing.md")
    assert run(capsys, "--config", dir_config(tmp_path, "~/rules"))["dir"] == str(folder.resolve())


def test_default_config_path(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("CTA_CONFIG")
    set_home(monkeypatch, tmp_path)
    folder = make_folder(tmp_path / "rules", "testing.md")
    config = tmp_path / ".config" / "cta"
    config.mkdir(parents=True)
    dir_config(config, folder)
    assert run(capsys)["dir"] == str(folder.resolve())
