import json
from datetime import date
from pathlib import Path

import learn_config
import report
from model import Report

DAY = "2026-12-07"
KEYS = ["schema", "version", "ok", "errors", "date", "status", "headline", "subject",
        "recommendations", "html_path", "md_path"]
SCHEMA_DOC = Path(__file__).resolve().parent.parent / "skills" / "report" / "references" / "schema.md"


def _cfg(tmp_path):
    return learn_config.LearnConfig(kb=tmp_path, reports_dir=tmp_path / "local")


def _report(**kw):
    base = dict(
        date=DAY, status="green", headline="Nothing needs attention.", top=[],
        total_cost=None, total_prev_cost=None, recommendations=[], followups=[],
        builds={"count": 0, "repeated": []},
        rot={k: [] for k in ("broken", "stale", "permission")},
        rot_totals={k: 0 for k in ("broken", "stale", "permission")},
        health={"prometheus": None, "loki": None}, errors=[],
        links={"grafana": "http://127.0.0.1:3000/d/cta-skills?from=1&to=2"})
    base.update(kw)
    return Report(**base)


def _render(tmp_path, **kw):
    """Write a rendered report (json, md, html) and return the config and folder."""
    cfg = _cfg(tmp_path)
    folder = report._reports_dir(cfg)
    folder.mkdir(parents=True, exist_ok=True)
    r = _report(**kw)
    (folder / f"{DAY}.json").write_text(report.to_json(r))
    (folder / f"{DAY}.md").write_text(report.render_md(r))
    (folder / f"{DAY}.html").write_text(report.render_html(r))
    return cfg, folder


def _not_ok(out, error):
    assert out["ok"] is False
    assert out["errors"] == [error]
    assert out["status"] is None and out["headline"] is None and out["subject"] is None
    assert out["recommendations"] is None
    assert out["html_path"] is None and out["md_path"] is None


def test_collect_ok_shape(tmp_path):
    cfg, folder = _render(tmp_path)
    out = report.collect(cfg, DAY)
    assert list(out) == KEYS
    assert out["schema"] == "cta.learn.report" and out["version"] == 1
    assert out["ok"] is True and out["errors"] == []
    assert out["date"] == DAY
    assert out["subject"].startswith("CTA weekly report 2026-12-07: ")
    assert out["html_path"].endswith("2026-12-07.html") and out["md_path"].endswith("2026-12-07.md")
    assert out["html_path"] == str(folder / f"{DAY}.html")


def test_collect_missing_html_not_ok(tmp_path):
    cfg, folder = _render(tmp_path)
    (folder / f"{DAY}.html").unlink()
    _not_ok(report.collect(cfg, DAY), f"no rendered report for {DAY}")


def test_collect_missing_md_not_ok(tmp_path):
    cfg, folder = _render(tmp_path)
    (folder / f"{DAY}.md").unlink()
    _not_ok(report.collect(cfg, DAY), f"no rendered report for {DAY}")


def test_collect_date_mismatch_not_ok(tmp_path):
    cfg, folder = _render(tmp_path, date="2026-11-30")
    _not_ok(report.collect(cfg, DAY), f"report JSON date is not {DAY}")


def test_collect_unreadable_json_not_ok(tmp_path):
    cfg, folder = _render(tmp_path)
    (folder / f"{DAY}.json").write_text("{")
    _not_ok(report.collect(cfg, DAY), f"report JSON for {DAY} is unreadable")


def test_collect_bad_status_not_ok(tmp_path):
    cfg, _ = _render(tmp_path, status="purple")
    _not_ok(report.collect(cfg, DAY), "report JSON status is not valid")


def test_subject_has_no_shell_metacharacters():
    subject = report.subject_for(DAY, "green", "a'b\"c$(d) `e` f\\g")
    for ch in "'\"`$\\":
        assert ch not in subject


def test_subject_one_line_capped():
    subject = report.subject_for(DAY, "green", "a\nb\t" + "x" * 300)
    assert "\n" not in subject and "\t" not in subject
    assert len(subject) <= 150


def test_collect_cli_bad_date_exits_2(tmp_path, capsys):
    assert report.main(["collect", "--date", "12/07/2026"]) == 2


def test_collect_cli_prints_json(tmp_path, capsys):
    cfg, _ = _render(tmp_path)
    cfgfile = tmp_path / "config.toml"
    cfgfile.write_text(f'kb = "{tmp_path}"\n[learn]\nreports_dir = "{tmp_path / "local"}"\n')
    assert report.main(["collect", "--date", DAY, "--config", str(cfgfile)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert list(out) == KEYS and out["ok"] is True


def test_schema_doc_names_every_key():
    text = SCHEMA_DOC.read_text()
    assert "cta.learn.report" in text
    for key in KEYS:
        assert f"`{key}`" in text


# --- run errors read core:deliver's shared log ---

PRIOR = "2026-11-30"
SRC = "CTA weekly report"


def _prior_reports(tmp_path):
    reports = tmp_path / "reports"
    reports.mkdir()
    (reports / "index.json").write_text(json.dumps([{"date": PRIOR}]))
    return reports


def _log(monkeypatch, tmp_path, lines):
    d = tmp_path / "d"
    d.mkdir(exist_ok=True)
    monkeypatch.setenv("CTA_DELIVERY_DIR", str(d))
    (d / "log.jsonl").write_text("\n".join(
        x if isinstance(x, str) else json.dumps(x) for x in lines) + "\n")


def _row(result, source=SRC, ref=PRIOR):
    return {"source": source, "result": result, "ref": ref}


FALLBACK = [f"delivery fallback for {PRIOR}"]
END = date(2026, 12, 7)


def test_log_fallback_marks_next_report(tmp_path, monkeypatch):
    reports = _prior_reports(tmp_path)
    _log(monkeypatch, tmp_path, [_row("fallback")])
    assert report._delivery_errors(reports, END) == FALLBACK


def test_log_last_matching_row_wins(tmp_path, monkeypatch):
    reports = _prior_reports(tmp_path)
    _log(monkeypatch, tmp_path, [_row("fallback"), _row("sent")])
    assert report._delivery_errors(reports, END) == []


def test_log_ignores_other_source_and_ref(tmp_path, monkeypatch):
    reports = _prior_reports(tmp_path)
    _log(monkeypatch, tmp_path, [_row("fallback", source="CTA Digest"),
                                 _row("fallback", ref="2026-11-23")])
    assert report._delivery_errors(reports, END) == []


def test_log_bad_lines_skipped(tmp_path, monkeypatch):
    reports = _prior_reports(tmp_path)
    _log(monkeypatch, tmp_path, ["", "not json", "[1,2]", _row("fallback")])
    assert report._delivery_errors(reports, END) == FALLBACK


def test_legacy_delivery_file_still_read(tmp_path, monkeypatch):
    reports = _prior_reports(tmp_path)
    (reports / f"{PRIOR}.delivery.json").write_text(json.dumps({"result": "fallback"}))
    assert report._delivery_errors(reports, END) == FALLBACK


def test_log_row_beats_legacy_file(tmp_path, monkeypatch):
    reports = _prior_reports(tmp_path)
    (reports / f"{PRIOR}.delivery.json").write_text(json.dumps({"result": "fallback"}))
    _log(monkeypatch, tmp_path, [_row("sent")])
    assert report._delivery_errors(reports, END) == []


def test_delivery_dir_env_honored(tmp_path, monkeypatch):
    reports = _prior_reports(tmp_path)
    home = tmp_path / "home"
    fake = home / ".local" / "share" / "cta" / "delivery"
    fake.mkdir(parents=True)
    (fake / "log.jsonl").write_text(json.dumps(_row("fallback")) + "\n")
    monkeypatch.setenv("HOME", str(home))
    _log(monkeypatch, tmp_path, [_row("sent")])
    assert report._delivery_log() == tmp_path / "d" / "log.jsonl"
    assert report._delivery_errors(reports, END) == []
    monkeypatch.delenv("CTA_DELIVERY_DIR")
    assert report._delivery_log() == fake / "log.jsonl"


def test_skipped_does_not_mark_next_report(tmp_path, monkeypatch):
    reports = _prior_reports(tmp_path)
    _log(monkeypatch, tmp_path, [_row("skipped")])
    assert report._delivery_errors(reports, END) == []


def test_subject_has_status_and_headline():
    assert report.subject_for(DAY, "amber", "2 recommendation(s) to decide") == \
        f"CTA weekly report {DAY}: amber — 2 recommendation(s) to decide"


def test_subject_is_one_clean_line():
    subject = report.subject_for(DAY, "amber", "A\r\nBcc: x@example.com\x00\x1b[0m  B")
    for bad in ("\r", "\n", "\x00", "\x1b", "  "):
        assert bad not in subject
