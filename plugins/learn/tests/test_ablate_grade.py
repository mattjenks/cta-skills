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


def test_build_rules_strips_control_characters(tmp_path):
    run = _run_dir(tmp_path, {"CLAUDE.md": "Use X \x07 then\x1b[0m Y please\n"})
    build_rules(run)
    md = (run / "blind" / "rules.md").read_text()
    assert md.count("\n") == 1
    assert not any(ord(c) < 32 and c != "\n" for c in md)


def test_rules_md_keeps_long_rule_whole(tmp_path):
    rule = "Allow Bash(git:*) only for read-only subcommands " + "and never rewrite history " * 8
    rule = rule[:250].rstrip() + " end"
    assert 200 < len(rule) < 300
    run = _run_dir(tmp_path, {"CLAUDE.md": f"- {rule}\n"})
    build_rules(run)
    assert (run / "blind" / "rules.md").read_text() == f"1. [CLAUDE.md:1] {rule}\n"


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


# ------------------------------------------------------------------ join and the report

@pytest.mark.parametrize("control,stripped,label", [
    (["followed", "followed"], ["violated", "violated"], "load-bearing"),
    (["followed"], ["followed"], "followed anyway"),
    (["violated"], ["violated"], "ignored"),
    (["n/a", "n/a"], ["n/a"], "untested"),
    (["followed"], ["n/a"], "untested"),
    (["followed", "violated"], ["followed"], "noise"),
    (["violated"], ["followed"], "noise"),
    (["unfalsifiable"], ["unfalsifiable"], "unfalsifiable"),
])
def test_classify_table(control, stripped, label):
    assert ablate_grade.classify(control, stripped) == label


def _joined(tmp_path, rules_text="- Use X always\n- Never do Y here\n", runs=FOUR):
    """A run folder with rules.json, blind ids and a blind-map; returns (run, ids by (arm, idx))."""
    run = _run_dir(tmp_path, {"CLAUDE.md": rules_text}, runs=runs)
    build_rules(run)
    m = make_blind(run)
    ids = {(v["arm"], v["index"]): rid for rid, v in m.items()}
    return run, ids


def _write_verdict(folder, rid, rows, **extra):
    folder.mkdir(exist_ok=True)
    body = {"run": rid, "verdicts": rows, **extra}
    (folder / f"{rid}.json").write_text(json.dumps(body))


def _row(rule, verdict="followed", basis="none"):
    return {"rule": rule, "verdict": verdict, "basis": basis}


def _grade_all(tmp_path, ids, by_arm, folder_name="v"):
    """by_arm: arm -> list of (verdict, basis) per rule, applied to every run of the arm."""
    folder = tmp_path / folder_name
    for (arm, _), rid in ids.items():
        _write_verdict(folder, rid, [_row(n, v, b) for n, (v, b) in enumerate(by_arm[arm], 1)])
    return folder


def _parse(run, folder):
    blind = set(json.loads((run / "blind-map.json").read_text()))
    rule_ids = {r["id"] for r in json.loads((run / "rules.json").read_text())}
    return ablate_grade.parse_verdicts(folder, blind, rule_ids)


def _join(run, folder):
    return ablate_grade.join(run, _parse(run, folder))


def test_parse_verdicts_ok(tmp_path):
    run, ids = _joined(tmp_path)
    folder = _grade_all(tmp_path, ids, {"control": [("followed", "new"), ("n/a", "none")],
                                        "stripped": [("violated", "none"), ("n/a", "none")]})
    out = _parse(run, folder)
    assert len(out) == 8
    assert ablate_grade.Verdict(ids[("control", 1)], 1, "followed", "new") in out


def _refusal(tmp_path, mutate):
    tmp_path.mkdir(exist_ok=True)
    run, ids = _joined(tmp_path)
    folder = _grade_all(tmp_path, ids, {"control": [("followed", "new")] * 2,
                                        "stripped": [("violated", "none")] * 2})
    rid = ids[("control", 1)]
    mutate(folder, rid)
    with pytest.raises(ValueError) as err:
        _parse(run, folder)
    return err.value


def test_join_refuses_unknown_run(tmp_path):
    def mutate(folder, rid):
        _write_verdict(folder, "r000000", [_row(1), _row(2)])
    assert "r000000" in str(_refusal(tmp_path, mutate))


def test_join_refuses_bad_verdict(tmp_path):
    def mutate(folder, rid):
        _write_verdict(folder, rid, [_row(1, "passed"), _row(2)])
    assert f"{ _refusal(tmp_path, mutate) }".count(".json") >= 1


def test_join_refuses_missing_rule(tmp_path):
    _refusal(tmp_path, lambda f, rid: _write_verdict(f, rid, [_row(1)]))


def test_join_refuses_repeated_rule(tmp_path):
    _refusal(tmp_path, lambda f, rid: _write_verdict(f, rid, [_row(1), _row(1), _row(2)]))


def test_join_refuses_unknown_rule(tmp_path):
    _refusal(tmp_path, lambda f, rid: _write_verdict(f, rid, [_row(1), _row(2), _row(3)]))


def test_join_refuses_extra_key(tmp_path):
    _refusal(tmp_path, lambda f, rid: _write_verdict(f, rid, [_row(1), _row(2)], comment="hi"))
    _refusal(tmp_path / "b", lambda f, rid: _write_verdict(
        f, rid, [{**_row(1), "comment": "hi"}, _row(2)]))


def test_join_refuses_bad_basis(tmp_path):
    _refusal(tmp_path, lambda f, rid: _write_verdict(f, rid, [_row(1, basis="maybe"), _row(2)]))


def test_join_refuses_run_not_matching_file_name(tmp_path):
    def mutate(folder, rid):
        other = next(p.stem for p in folder.glob("*.json") if p.stem != rid)
        body = json.loads((folder / f"{rid}.json").read_text())
        body["run"] = other
        (folder / f"{rid}.json").write_text(json.dumps(body))
    _refusal(tmp_path, mutate)


def test_join_refuses_symlink_and_oversize_and_bad_json(tmp_path):
    def link(folder, rid):
        real = tmp_path / "real.json"
        real.write_text((folder / f"{rid}.json").read_text())
        (folder / f"{rid}.json").unlink()
        (folder / f"{rid}.json").symlink_to(real)
    _refusal(tmp_path / "a", link)
    _refusal(tmp_path / "b", lambda f, rid: (f / f"{rid}.json").write_text(
        " " * (ablate_grade.MAX_VERDICT_BYTES + 1)))
    _refusal(tmp_path / "c", lambda f, rid: (f / f"{rid}.json").write_text("{not json"))


def test_join_refuses_empty_arm(tmp_path):
    run, ids = _joined(tmp_path)
    folder = tmp_path / "v"
    for (arm, _), rid in ids.items():
        if arm == "control":
            _write_verdict(folder, rid, [_row(1), _row(2)])
    with pytest.raises(ValueError, match="an empty arm is not a finding"):
        _join(run, folder)
    assert not (run / "report.md").exists()


def test_join_report_labels_and_actions(tmp_path):
    run, ids = _joined(tmp_path)
    folder = _grade_all(tmp_path, ids, {"control": [("followed", "new"), ("followed", "none")],
                                        "stripped": [("violated", "none"), ("followed", "none")]})
    text = _join(run, folder)
    assert (run / "report.md").read_text() == text
    assert text.startswith("# ablate report")
    assert "## Constants" in text and "## Runs" in text
    assert "- R1 [CLAUDE.md:1] Use X always (control 2/0, stripped 0/2; basis new)" in text
    assert "- R2 [CLAUDE.md:2] Never do Y here (control 2/0, stripped 2/0; basis none)" in text
    assert text.index("load-bearing") < text.index("followed anyway")
    assert "keep and shorten" in text


def test_join_untested_and_followed_anyway_are_separate_sections(tmp_path):
    run, ids = _joined(tmp_path)
    folder = _grade_all(tmp_path, ids, {"control": [("followed", "none"), ("n/a", "none")],
                                        "stripped": [("followed", "none"), ("n/a", "none")]})
    text = _join(run, folder)
    heads = re.findall(r"^## (.+)$", text, re.M)
    assert "followed anyway" in heads and "untested" in heads
    fa = text.split("## followed anyway")[1].split("\n## ")[0]
    ut = text.split("## untested")[1].split("\n## ")[0]
    assert "R1" in fa and "R2" not in fa
    assert "R2" in ut and "R1" not in ut
    assert heads.index("untested") > heads.index("followed anyway")


def test_join_report_has_framing_lines(tmp_path):
    run, ids = _joined(tmp_path)
    folder = _grade_all(tmp_path, ids, {"control": [("followed", "none")] * 2,
                                        "stripped": [("violated", "none")] * 2})
    text = _join(run, folder)
    for line in ("One task is a data point, not a verdict.",
                 "Untested is not no difference: the task never exercised those rules.",
                 "Neighbouring code substitutes for rules; each row names whether it rests on new "
                 "files or edits.",
                 "Cheaper models lean on rules more than the model used here."):
        assert line in text.splitlines()
    assert ("User-level settings and user CLAUDE.md were loaded in both arms and are not ablated; "
            "the stripped arm used the default persona and no context files") in text


def test_join_report_names_basis(tmp_path):
    run, ids = _joined(tmp_path, "- Use X always\n- Never do Y here\n- Third rule here\n")
    folder = tmp_path / "v"
    c1, c2 = ids[("control", 1)], ids[("control", 2)]
    s1, s2 = ids[("stripped", 1)], ids[("stripped", 2)]
    _write_verdict(folder, c1, [_row(1, "followed", "new"), _row(2, "followed", "new"), _row(3, "n/a")])
    _write_verdict(folder, c2, [_row(1, "followed", "new"), _row(2, "followed", "existing"), _row(3, "n/a")])
    _write_verdict(folder, s1, [_row(1, "violated"), _row(2, "violated"), _row(3, "n/a")])
    _write_verdict(folder, s2, [_row(1, "violated"), _row(2, "violated"), _row(3, "n/a")])
    text = _join(run, folder)
    assert "basis new)" in text.split("R1")[1].splitlines()[0]
    assert "basis both)" in text.split("R2")[1].splitlines()[0]
    assert "basis none)" in text.split("R3")[1].splitlines()[0]


def test_join_notes_unequal_run_counts(tmp_path):
    runs = [("control", 1, True, b"a\n"), ("control", 2, True, b"b\n"), ("stripped", 1, True, b"c\n"),
            ("stripped", 2, False, b"")]
    run, ids = _joined(tmp_path, runs=runs)
    folder = _grade_all(tmp_path, ids, {"control": [("followed", "none")] * 2,
                                        "stripped": [("violated", "none")] * 2})
    text = _join(run, folder)
    runs_sec = text.split("## Runs")[1].split("\n## ")[0]
    assert "control: 2 graded, 0 failed" in runs_sec
    assert "stripped: 1 graded, 1 failed" in runs_sec
    assert "unequal" in runs_sec.lower()


def test_join_report_sanitizes_rule_text(tmp_path):
    run, ids = _joined(tmp_path, "- [x](http://e) <b>y</b> \x07 tail\n")
    folder = _grade_all(tmp_path, ids, {"control": [("followed", "none")],
                                        "stripped": [("violated", "none")]})
    text = _join(run, folder)
    for bad in ("](", "<b>", "\x07"):
        assert bad not in text


def _cli_cfg(tmp_path):
    cfg_file = tmp_path / "cfg.toml"
    cfg_file.write_text(f'[learn]\nreports_dir = "{tmp_path / "reports"}"\n')
    return cfg_file


def test_cli_join_prints_counts_and_report_path(tmp_path, capsys):
    run, ids = _joined(tmp_path)
    folder = _grade_all(tmp_path, ids, {"control": [("followed", "none"), ("n/a", "none")],
                                        "stripped": [("violated", "none"), ("n/a", "none")]})
    folder = folder.rename(run / "verdicts")
    assert ablate_grade.main(["join", "--run-dir", str(run), "--verdicts", str(folder),
                              "--config", str(_cli_cfg(tmp_path))]) == 0
    out = capsys.readouterr().out.splitlines()
    assert f"REPORT: {run}/report.md" in out
    assert ("load-bearing=1 followed-anyway=0 ignored=0 noise=0 untested=1 unfalsifiable=0") in out


def test_cli_join_refusal_writes_no_report(tmp_path, capsys):
    run, ids = _joined(tmp_path)
    folder = _grade_all(tmp_path, ids, {"control": [("followed", "none")] * 2,
                                        "stripped": [("violated", "none")] * 2})
    folder = folder.rename(run / "verdicts")
    _write_verdict(folder, ids[("control", 1)], [_row(1, "passed"), _row(2)])
    assert ablate_grade.main(["join", "--run-dir", str(run), "--verdicts", str(folder),
                              "--config", str(_cli_cfg(tmp_path))]) == 2
    assert not (run / "report.md").exists()
    assert capsys.readouterr().err


def _cli_join(run, folder, tmp_path):
    return ablate_grade.main(["join", "--run-dir", str(run), "--verdicts", str(folder),
                              "--config", str(_cli_cfg(tmp_path))])


def test_cli_join_deeply_nested_json_is_a_refusal(tmp_path, capsys):
    run, ids = _joined(tmp_path)
    folder = run / "verdicts"
    folder.mkdir()
    (folder / f"{ids[('control', 1)]}.json").write_text("[" * 100000)
    assert _cli_join(run, folder, tmp_path) == 2
    assert not (run / "report.md").exists()


def test_error_message_sanitizes_file_name(tmp_path):
    run, ids = _joined(tmp_path)
    folder = tmp_path / "v"
    folder.mkdir()
    (folder / "bad\nname\x07.json").write_text("{not json")
    with pytest.raises(ValueError) as err:
        _parse(run, folder)
    assert "\n" not in str(err.value) and "\x07" not in str(err.value)


def test_cli_join_refuses_verdicts_outside_run_folder(tmp_path, capsys):
    run, ids = _joined(tmp_path)
    folder = _grade_all(tmp_path, ids, {"control": [("followed", "none")] * 2,
                                        "stripped": [("violated", "none")] * 2})
    assert _cli_join(run, folder, tmp_path) == 2
    assert not (run / "report.md").exists()


def test_cli_join_refuses_symlinked_verdicts_folder(tmp_path, capsys):
    run, ids = _joined(tmp_path)
    folder = _grade_all(tmp_path, ids, {"control": [("followed", "none")] * 2,
                                        "stripped": [("violated", "none")] * 2})
    (run / "verdicts").symlink_to(folder)
    assert _cli_join(run, run / "verdicts", tmp_path) == 2
    assert not (run / "report.md").exists()
