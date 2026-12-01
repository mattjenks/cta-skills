import json
import subprocess
import sys
from pathlib import Path

import ablate_map
import learn_config
from ablate_map import ALWAYS, ONDEMAND, Artifact, classify, iter_matches, layer, totals

SCRIPT = Path(ablate_map.__file__)


def _w(path: Path, text: str = "text\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def _cfg(tmp_path, persona=None, context=()):
    lines = [f'kb = "{tmp_path}"']
    if persona:
        lines.append(f'persona = "{persona}"')
    if context:
        lines.append("context = [" + ", ".join(f'"{c}"' for c in context) + "]")
    conf = tmp_path / "config.toml"
    conf.write_text("\n".join(lines) + "\n")
    return conf


def test_classify_unscoped_rule_is_always(tmp_path):
    p = _w(tmp_path / ".claude/rules/a.md", "no frontmatter\n")
    assert classify(p, ALWAYS)[0] == ALWAYS


def test_classify_scoped_rule_is_ondemand(tmp_path):
    p = _w(tmp_path / ".claude/rules/a.md", "---\npaths:\n  - src/**\n---\nbody\n")
    assert classify(p, ALWAYS)[0] == ONDEMAND


def test_layer_sorts_always_first(tmp_path):
    repo = tmp_path / "repo"
    _w(repo / "CLAUDE.md")
    _w(repo / ".claude/skills/s/SKILL.md")
    cfg = learn_config.load_learn_config(_cfg(tmp_path))
    items = layer(repo, cfg)
    assert [i.kind for i in items] == sorted(i.kind for i in items)
    assert items[0].kind == ALWAYS


def test_iter_matches_skips_symlink(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    outside = _w(tmp_path / "outside.md")
    (repo / "CLAUDE.md").symlink_to(outside)
    assert list(iter_matches(repo)) == []


def test_cta_context_lists_persona_and_context(tmp_path):
    persona = _w(tmp_path / "p.md")
    c1, c2 = _w(tmp_path / "c1.md"), _w(tmp_path / "c2.md")
    cfg = learn_config.load_learn_config(_cfg(tmp_path, persona, [c1, c2]))
    items = ablate_map.cta_context(cfg)
    assert [i.path for i in items] == ["cta-context/p.md", "cta-context/c1.md", "cta-context/c2.md"]
    assert all(i.kind == ALWAYS and i.agent == "CTA" for i in items)
    assert items[0].source == persona.resolve() or items[0].source == persona


def test_cta_context_skips_missing(tmp_path):
    c1 = _w(tmp_path / "c1.md")
    cfg = learn_config.load_learn_config(_cfg(tmp_path, tmp_path / "nope.md", [c1, tmp_path / "gone.md"]))
    assert [i.path for i in ablate_map.cta_context(cfg)] == ["cta-context/c1.md"]


def test_totals_counts_always_only():
    items = [
        Artifact("a", "x", ALWAYS, "", 400, 10),
        Artifact("b", "x", ONDEMAND, "", 900, 20),
    ]
    assert totals(items) == {"files": 1, "lines": 10, "bytes": 400, "tokens": 100}


def test_json_omits_source(tmp_path):
    repo = tmp_path / "repo"
    _w(repo / "CLAUDE.md")
    ctx = _w(tmp_path / "c1.md")
    conf = _cfg(tmp_path, None, [ctx])
    out = subprocess.run(
        [sys.executable, str(SCRIPT), "--repo", str(repo), "--config", str(conf), "--json"],
        capture_output=True, text=True, timeout=60, check=True,
    ).stdout
    data = json.loads(out)
    assert any(a["path"] == "cta-context/c1.md" for a in data["artifacts"])
    assert all("source" not in a for a in data["artifacts"])
    assert str(tmp_path) not in out
