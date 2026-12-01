import json
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import prdwork  # noqa: E402

SCRIPT = SCRIPTS / "prdwork.py"
GIT = ["git", "-c", "user.name=Ada", "-c", "user.email=ada@example.invalid"]
LEGACY = "reqs" + ".md"
TODAY = date(2026, 1, 2)


def git(cwd, *args):
    return subprocess.run(
        [*GIT, "-C", str(cwd), *args], check=True, capture_output=True, text=True
    ).stdout


def make_kb(path: Path, files: dict[str, str] | None = None) -> Path:
    path.mkdir(parents=True)
    git(path, "init", "-q", "-b", "main")
    (path / "README.md").write_text("kb\n")
    for rel, text in (files or {}).items():
        target = path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
    git(path, "add", ".")
    git(path, "commit", "-q", "-m", "init")
    return path


def commit_symlink(kb: Path, rel: str, target: Path) -> None:
    link = kb / rel
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(target)
    git(kb, "add", ".")
    git(kb, "commit", "-q", "-m", "link")


def test_open_creates_worktree_branch_and_readme(tmp_path):
    kb = make_kb(tmp_path / "kb")
    root = tmp_path / "wt"
    out = prdwork.open_prd(kb, "projects", "demo", TODAY, root=root)
    assert out["branch"] == "plan/demo-2026-01-02-prd"
    assert Path(out["worktree"]) == root / "demo-2026-01-02-prd"
    assert out["found"] == "none"
    assert out["legacy"] is None
    assert out["readme_created"] is True
    readme = Path(out["folder"]) / "README.md"
    assert Path(out["folder"]) == root / "demo-2026-01-02-prd/projects/demo"
    assert "prd.md" in readme.read_text()
    assert Path(out["prd"]) == Path(out["folder"]) / "prd.md"
    listing = git(kb, "worktree", "list", "--porcelain")
    assert str((root / "demo-2026-01-02-prd").resolve()) in listing


def test_open_reuses_and_keeps_edits(tmp_path):
    kb = make_kb(tmp_path / "kb")
    root = tmp_path / "wt"
    first = prdwork.open_prd(kb, "projects", "demo", TODAY, root=root)
    readme = Path(first["folder"]) / "README.md"
    readme.write_text("edited\n")
    second = prdwork.open_prd(kb, "projects", "demo", TODAY, root=root)
    assert second["worktree"] == first["worktree"]
    assert second["branch"] == first["branch"]
    assert second["folder"] == first["folder"]
    assert second["readme_created"] is False
    assert readme.read_text() == "edited\n"


def test_found_prd_and_reqs(tmp_path):
    kb = make_kb(tmp_path / "a", {"projects/demo/prd.md": "# prd\n"})
    out = prdwork.open_prd(kb, "projects", "demo", TODAY, root=tmp_path / "wa")
    assert out["found"] == "prd" and out["legacy"] is None

    kb = make_kb(tmp_path / "b", {f"projects/demo/{LEGACY}": "# old\n"})
    out = prdwork.open_prd(kb, "projects", "demo", TODAY, root=tmp_path / "wb")
    assert out["found"] == "reqs"
    assert out["legacy"].endswith(LEGACY)

    kb = make_kb(
        tmp_path / "c",
        {"projects/demo/prd.md": "# prd\n", f"projects/demo/{LEGACY}": "# old\n"},
    )
    out = prdwork.open_prd(kb, "projects", "demo", TODAY, root=tmp_path / "wc")
    assert out["found"] == "prd" and out["legacy"] is None


@pytest.mark.parametrize("slug", ["../x", "A", "a/b", "", "-a"])
def test_bad_slug_refused(tmp_path, slug):
    kb = make_kb(tmp_path / "kb")
    root = tmp_path / "wt"
    with pytest.raises(ValueError):
        prdwork.open_prd(kb, "projects", slug, TODAY, root=root)
    assert not root.exists()


def test_worktree_path_conflicts(tmp_path):
    kb = make_kb(tmp_path / "kb")
    root = tmp_path / "wt"
    (root / "demo-2026-01-02-prd").mkdir(parents=True)
    with pytest.raises(prdwork.PrdError):
        prdwork.open_prd(kb, "projects", "demo", TODAY, root=root)

    root2 = tmp_path / "wt2"
    root2.mkdir()
    git(kb, "worktree", "add", "-b", "other", str(root2 / "demo-2026-01-02-prd"), "main")
    with pytest.raises(prdwork.PrdError):
        prdwork.open_prd(kb, "projects", "demo", TODAY, root=root2)


def test_kb_not_a_repo(tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    with pytest.raises(prdwork.PrdError, match="/core:init-kb"):
        prdwork.open_prd(plain, "projects", "demo", TODAY, root=tmp_path / "wt")


def test_load_config(tmp_path):
    cfg = tmp_path / "config.toml"
    cfg.write_text('other = "x"\n')
    with pytest.raises(prdwork.PrdError, match="/core:init-kb"):
        prdwork.load_config(cfg)
    with pytest.raises(prdwork.PrdError, match="/core:init-kb"):
        prdwork.load_config(tmp_path / "missing.toml")

    cfg.write_text("kb = [unterminated\n")
    with pytest.raises(prdwork.PrdError):
        prdwork.load_config(cfg)

    cfg.write_text('kb = "~/some-kb"\n')
    kb, projects_dir = prdwork.load_config(cfg)
    assert kb == Path.home() / "some-kb"
    assert projects_dir == "projects"

    cfg.write_text('kb = "/k"\nprojects_dir = "notes/p-1.x"\n')
    assert prdwork.load_config(cfg) == (Path("/k"), "notes/p-1.x")

    for bad in ("../x", "/abs", "a b;c", "a/../b", "a//b", ""):
        cfg.write_text(f'kb = "/k"\nprojects_dir = "{bad}"\n')
        if bad == "":
            # empty falls back to the default, like kbwork
            assert prdwork.load_config(cfg)[1] == "projects"
            continue
        with pytest.raises(prdwork.PrdError):
            prdwork.load_config(cfg)


def test_load_config_env(tmp_path, monkeypatch):
    cfg = tmp_path / "env.toml"
    cfg.write_text('kb = "/from-env"\n')
    monkeypatch.setenv("CTA_CONFIG", str(cfg))
    assert prdwork.load_config()[0] == Path("/from-env")


@pytest.mark.parametrize(
    "rel", ["projects/demo", "projects/demo/README.md", "projects/demo/prd.md", f"projects/demo/{LEGACY}"]
)
def test_symlink_refused(tmp_path, rel):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "f.md").write_text("secret\n")
    kb = make_kb(tmp_path / "kb")
    if rel == "projects/demo":
        commit_symlink(kb, rel, outside)
    else:
        (kb / "projects/demo").mkdir(parents=True)
        commit_symlink(kb, rel, outside / "f.md")
    before = sorted(p.name for p in outside.iterdir())
    with pytest.raises(prdwork.PrdError):
        prdwork.open_prd(kb, "projects", "demo", TODAY, root=tmp_path / "wt")
    assert sorted(p.name for p in outside.iterdir()) == before
    assert (outside / "f.md").read_text() == "secret\n"


def test_cli_json(tmp_path):
    kb = make_kb(tmp_path / "kb")
    cfg = tmp_path / "config.toml"
    cfg.write_text(f'kb = "{kb}"\n')
    base = [sys.executable, str(SCRIPT), "open", "--config", str(cfg), "--root", str(tmp_path / "wt")]
    ok = subprocess.run([*base, "--slug", "demo", "--date", "2026-01-02"], capture_output=True, text=True)
    assert ok.returncode == 0, ok.stderr
    data = json.loads(ok.stdout)
    assert set(data) == {"worktree", "branch", "folder", "prd", "found", "legacy", "readme_created"}
    bad = subprocess.run([*base, "--slug", "../x"], capture_output=True, text=True)
    assert bad.returncode == 1
    assert "error" in json.loads(bad.stdout)
