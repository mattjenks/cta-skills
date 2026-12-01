import json
import random
import re
from pathlib import Path

import pytest

import ablate_grade
import learn_config
from ablate_grade import (MAX_DIFF_BYTES, MAX_RULES, MAX_RULE_CHARS, build_rules, extract_rules,
                          make_blind, run_folder)


def _cfg(tmp_path):
    return learn_config.LearnConfig(kb=None, reports_dir=tmp_path / "reports")


def _run_dir(tmp_path, snapshots=None, runs=None):
    run = learn_config.ablate_dir(_cfg(tmp_path)) / "20260101-000000"
    (run / "layer").mkdir(parents=True)
    rows = []
    for n, (path, text) in enumerate((snapshots or {"CLAUDE.md": "- Use X always\n"}).items(), 1):
        (run / "layer" / f"L{n}.md").write_text(text)
        rows.append({"id": f"L{n}", "path": path, "snapshot": f"layer/L{n}.md"})
    (run / "layer.json").write_text(json.dumps(rows))
    entries = []
    for arm, index, ok, diff in (runs or []):
        label = f"{arm}-{index}"
        (run / f"{label}.diff").write_bytes(diff)
        entries.append({"arm": arm, "index": index, "ok": ok, "diff_file": f"{label}.diff"})
    (run / "runs.json").write_text(json.dumps({"runs": entries}))
    return run


FOUR = [("control", 1, True, b"a\n"), ("control", 2, True, b"b\n"),
        ("stripped", 1, True, b"c\n"), ("stripped", 2, True, b"d\n")]


def test_extract_rules_skips_structure():
    text = ("---\nname: x\n---\n# Heading here\n\n```\ncode block line\n```\n"
            "<!-- a comment line -->\n|---|---|\n- First bullet rule\n* Second bullet rule\n"
            "A prose claim line\n")
    assert extract_rules(text, "CLAUDE.md") == [
        (11, "First bullet rule"), (12, "Second bullet rule"), (13, "A prose claim line")]


def test_extract_rules_skips_multiline_comment():
    assert extract_rules("<!--\nhidden rule text\n-->\nVisible rule text\n", "f") == [(4, "Visible rule text")]


def test_extract_rules_strips_markers():
    assert extract_rules("- Use X please\n1. Numbered rule\n", "f") == [(1, "Use X please"), (2, "Numbered rule")]


def test_extract_rules_skips_short_lines():
    assert extract_rules("- short\n", "f") == []


def test_extract_rules_cuts_long_line():
    out = extract_rules("a" * 400 + "\n", "f")
    assert len(out[0][1]) == MAX_RULE_CHARS == 300


def test_build_rules_numbers_across_files(tmp_path):
    run = _run_dir(tmp_path, {"CLAUDE.md": "- Rule one here\n- Rule two here\n",
                              "AGENTS.md": "- Rule three here\n"})
    rules, _ = build_rules(run)
    assert [r.id for r in rules] == [1, 2, 3]
    assert rules[2].file == "AGENTS.md" and rules[2].line == 1
    assert json.loads((run / "rules.json").read_text())


def test_build_rules_caps_at_max(tmp_path):
    run = _run_dir(tmp_path, {"CLAUDE.md": "".join(f"- Rule number {i}\n" for i in range(250))})
    rules, cut = build_rules(run)
    assert len(rules) == MAX_RULES == 200 and cut is True


def test_build_rules_sanitizes_text(tmp_path):
    run = _run_dir(tmp_path, {"CLAUDE.md": "[x](http://e) <b>y</b> \x07 tail\n"})
    build_rules(run)
    md = (run / "blind" / "rules.md").read_text()
    for bad in ("](", "<b>", "\x07"):
        assert bad not in md


def test_rules_md_format(tmp_path):
    run = _run_dir(tmp_path, {"CLAUDE.md": "a\nb\nUse X please\n"})
    build_rules(run)
    assert (run / "blind" / "rules.md").read_text().splitlines() == ["1. [CLAUDE.md:3] Use X please"]


def test_blind_names_hide_arm(tmp_path):
    run = _run_dir(tmp_path, runs=FOUR)
    make_blind(run)
    names = [p.name for p in (run / "blind").iterdir()]
    assert len(names) == 4
    for n in names:
        assert "control" not in n and "stripped" not in n
        assert re.fullmatch(r"r[0-9a-f]{6}\.diff", n)


def test_blind_map_complete_and_outside_blind_folder(tmp_path):
    run = _run_dir(tmp_path, runs=FOUR)
    m = make_blind(run)
    assert json.loads((run / "blind-map.json").read_text()) == m
    assert len(m) == 4
    assert sorted((v["arm"], v["index"]) for v in m.values()) == [
        ("control", 1), ("control", 2), ("stripped", 1), ("stripped", 2)]
    assert not (run / "blind" / "blind-map.json").exists()
    for rid, v in m.items():
        want = {("control", 1): b"a\n", ("control", 2): b"b\n", ("stripped", 1): b"c\n",
                ("stripped", 2): b"d\n"}[(v["arm"], v["index"])]
        assert (run / "blind" / f"{rid}.diff").read_bytes() == want


def test_blind_skips_failed_runs(tmp_path):
    run = _run_dir(tmp_path, runs=[("control", 1, True, b"a\n"), ("control", 2, False, b"b\n")])
    m = make_blind(run)
    assert [(v["arm"], v["index"]) for v in m.values()] == [("control", 1)]


def test_blind_shuffles(tmp_path):
    run = _run_dir(tmp_path, runs=FOUR)
    m = make_blind(run, random.Random(1))
    assert [(v["arm"], v["index"]) for v in m.values()] != [("control", 1), ("control", 2),
                                                              ("stripped", 1), ("stripped", 2)]


def test_blind_refuses_when_no_ok_run(tmp_path):
    run = _run_dir(tmp_path, runs=[("control", 1, False, b"a\n")])
    with pytest.raises(ValueError):
        make_blind(run)


def test_blind_writes_in_shuffled_order(tmp_path, monkeypatch):
    run = _run_dir(tmp_path, runs=FOUR)
    seen = []
    monkeypatch.setattr(ablate_grade, "_write_blind", lambda dst, data: seen.append((dst.stem, data)))
    m = make_blind(run, random.Random(1))
    assert [s for s, _ in seen] == list(m)
    run_order = [b"a\n", b"b\n", b"c\n", b"d\n"]
    assert [d for _, d in seen] != run_order


def test_blind_caps_diff_size(tmp_path):
    run = _run_dir(tmp_path, runs=[("control", 1, True, b"x" * 600000)])
    m = make_blind(run)
    data = (run / "blind" / f"{next(iter(m))}.diff").read_bytes()
    assert data.startswith(b"x" * MAX_DIFF_BYTES)
    assert data[MAX_DIFF_BYTES:] == b"\n[diff cut at 500000 bytes]\n"


def test_run_folder_accepts_inside(tmp_path):
    run = _run_dir(tmp_path)
    assert run_folder(str(run), _cfg(tmp_path)) == run.resolve()


def test_run_folder_refuses_outside_ablate_dir(tmp_path):
    cfg = _cfg(tmp_path)
    run = _run_dir(tmp_path)
    other = learn_config.ablate_dir(cfg).parent / "ablate-other"
    other.mkdir(parents=True)
    with pytest.raises(ValueError):
        run_folder(str(run / ".." / ".." / "x"), cfg)
    with pytest.raises(ValueError):
        run_folder(str(other), cfg)
    with pytest.raises(ValueError):
        run_folder(str(tmp_path), cfg)


def test_run_folder_refuses_symlink(tmp_path):
    cfg = _cfg(tmp_path)
    run = _run_dir(tmp_path)
    link = learn_config.ablate_dir(cfg) / "link"
    link.symlink_to(run)
    with pytest.raises(ValueError):
        run_folder(str(link), cfg)


def test_cli_rules_output(tmp_path, capsys):
    run = _run_dir(tmp_path, {"CLAUDE.md": "".join(f"- Rule number {i}\n" for i in range(250))})
    cfg_file = tmp_path / "cfg.toml"
    cfg_file.write_text(f'[learn]\nreports_dir = "{tmp_path / "reports"}"\n')
    assert ablate_grade.main(["rules", "--run-dir", str(run), "--config", str(cfg_file)]) == 0
    out = capsys.readouterr().out
    assert "RULES: 200" in out and "TRUNCATED: 200" in out
    assert f"RULES-FILE: {run}/blind/rules.md" in out


def test_cli_blind_output_names_no_arm(tmp_path, capsys):
    run = _run_dir(tmp_path, runs=FOUR)
    cfg_file = tmp_path / "cfg.toml"
    cfg_file.write_text(f'[learn]\nreports_dir = "{tmp_path / "reports"}"\n')
    assert ablate_grade.main(["blind", "--run-dir", str(run), "--config", str(cfg_file)]) == 0
    out = capsys.readouterr().out
    assert "control" not in out and "stripped" not in out
    assert f"BLIND: {run}/blind" in out
    assert len(re.findall(r"^DIFF: r[0-9a-f]{6}$", out, re.M)) == 4


def _rules_cli(tmp_path, n, capsys):
    run = _run_dir(tmp_path, {"CLAUDE.md": "".join(f"- Rule number {i}\n" for i in range(n))})
    cfg_file = tmp_path / "cfg.toml"
    cfg_file.write_text(f'[learn]\nreports_dir = "{tmp_path / "reports"}"\n')
    assert ablate_grade.main(["rules", "--run-dir", str(run), "--config", str(cfg_file)]) == 0
    return capsys.readouterr().out


def test_cli_rules_exactly_max_not_truncated(tmp_path, capsys):
    out = _rules_cli(tmp_path, 200, capsys)
    assert "RULES: 200" in out and "TRUNCATED" not in out


def test_cli_rules_over_max_truncated(tmp_path, capsys):
    out = _rules_cli(tmp_path, 201, capsys)
    assert "RULES: 200" in out and "TRUNCATED: 200" in out


def test_blind_twice_leaves_only_new_ids(tmp_path):
    run = _run_dir(tmp_path, runs=FOUR)
    first = make_blind(run)
    second = make_blind(run)
    files = {p.stem for p in (run / "blind").glob("r*.diff")}
    assert files == set(second)
    assert len(first) == 4


def test_blind_keeps_rules_md_on_rerun(tmp_path):
    run = _run_dir(tmp_path, runs=FOUR)
    build_rules(run)
    make_blind(run)
    assert (run / "blind" / "rules.md").exists()


def test_blind_refuses_symlinked_blind_folder(tmp_path):
    run = _run_dir(tmp_path, runs=FOUR)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (run / "blind").symlink_to(elsewhere)
    with pytest.raises(ValueError):
        make_blind(run)
    assert list(elsewhere.iterdir()) == []


def test_cli_blind_bad_diff_path_names_no_arm(tmp_path, capsys):
    run = _run_dir(tmp_path, runs=[("control", 1, True, b"a\n")])
    data = json.loads((run / "runs.json").read_text())
    data["runs"][0]["diff_file"] = "../x"
    (run / "runs.json").write_text(json.dumps(data))
    cfg_file = tmp_path / "cfg.toml"
    cfg_file.write_text(f'[learn]\nreports_dir = "{tmp_path / "reports"}"\n')
    assert ablate_grade.main(["blind", "--run-dir", str(run), "--config", str(cfg_file)]) == 2
    cap = capsys.readouterr()
    assert "control" not in cap.out + cap.err and "../x" not in cap.err
