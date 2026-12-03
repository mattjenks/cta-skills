import json
import re
import sys
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parent.parent / "skills" / "deliver"
SCRIPTS = SKILL / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import owner_mail  # noqa: E402


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setenv("CTA_DELIVERY_DIR", str(tmp_path / "delivery"))
    monkeypatch.setenv("CTA_CONFIG", str(tmp_path / "none.toml"))
    html, md = tmp_path / "d.html", tmp_path / "d.md"
    html.write_text("<p>hi</p>")
    md.write_text("hi")
    return tmp_path, html, md


def _cfg(tmp_path, text):
    path = tmp_path / "config.toml"
    path.write_text(text)
    return path


def _prepare(sandbox, cfg_text, subject="Digest"):
    tmp_path, html, md = sandbox
    cfg = _cfg(tmp_path, cfg_text)
    return owner_mail.main(["prepare", "--subject", subject, "--html", str(html), "--md", str(md),
                            "--channel", "email", "--config", str(cfg)])


def _out(capsys):
    return json.loads(capsys.readouterr().out)


def _log(sandbox):
    path = sandbox[0] / "delivery" / "log.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_owner_email_wins_over_learn_key(sandbox, capsys):
    cfg = '[owner]\nemail = "owner@example.com"\n[learn.delivery]\nto = "old@example.com"\n'
    assert _prepare(sandbox, cfg) == 0
    out = _out(capsys)
    assert out["to"] == "owner@example.com"
    assert out["channel"] == "email"
    assert out["html_path"] == str(sandbox[1]) and out["md_path"] == str(sandbox[2])


def test_learn_key_fallback(sandbox, capsys):
    assert _prepare(sandbox, '[learn.delivery]\nto = "old@example.com"\n') == 0
    assert _out(capsys)["to"] == "old@example.com"


def test_no_address_prints_null(sandbox, capsys):
    assert _prepare(sandbox, "") == 0
    assert _out(capsys)["to"] is None


@pytest.mark.parametrize("value", ['"a@b.c, d@e.f"', '"Matt <a@b.c>"', '["a@b.c"]', '""'])
def test_bad_address_exits_2(sandbox, value):
    assert _prepare(sandbox, f"[owner]\nemail = {value}\n") == 2


def test_unknown_channel_and_missing_file_exit_2(sandbox):
    tmp_path, html, md = sandbox
    cfg = _cfg(tmp_path, "")
    base = ["prepare", "--subject", "s", "--html", str(html), "--md", str(md), "--config", str(cfg)]
    assert owner_mail.main(base + ["--channel", "sms"]) == 2
    missing = ["prepare", "--subject", "s", "--html", str(tmp_path / "no.html"), "--md", str(md),
               "--channel", "email", "--config", str(cfg)]
    assert owner_mail.main(missing) == 2


def test_subject_cleaned_and_capped(sandbox, capsys):
    assert _prepare(sandbox, "", subject="a\nb\x07c " + "x" * 300) == 0
    subject = _out(capsys)["subject"]
    assert "\n" not in subject and "\x07" not in subject
    assert subject.startswith("a b c ") and len(subject) <= 150


def test_record_appends_row(sandbox):
    assert owner_mail.main(["record", "--source", "CTA Digest", "--result", "sent",
                            "--detail", "ok"]) == 0
    row = _log(sandbox)[0]
    assert set(row) == {"at", "source", "result", "detail"}
    assert row["source"] == "CTA Digest" and row["result"] == "sent"


def test_record_stores_ref(sandbox):
    assert owner_mail.main(["record", "--source", "CTA weekly report", "--result", "fallback",
                            "--detail", "x", "--ref", "2026-12-07"]) == 0
    row = _log(sandbox)[-1]
    assert row["ref"] == "2026-12-07" and row["source"] == "CTA weekly report"


def test_record_without_ref_has_no_ref_key(sandbox):
    assert owner_mail.main(["record", "--source", "s", "--result", "sent", "--detail", "x"]) == 0
    assert "ref" not in _log(sandbox)[-1]


@pytest.mark.parametrize("ref", ["a'b", "a;b", "$(x)", "a\nb", "x" * 41, ""])
def test_bad_ref_exits_2(sandbox, ref):
    args = ["record", "--source", "s", "--result", "sent", "--detail", "x", "--ref", ref]
    assert owner_mail.main(args) == 2
    assert not (sandbox[0] / "delivery" / "log.jsonl").exists()


def test_record_skipped_with_address_exits_2(sandbox, monkeypatch):
    cfg = _cfg(sandbox[0], '[owner]\nemail = "owner@example.com"\n')
    args = ["record", "--source", "s", "--result", "skipped", "--detail", "x", "--config", str(cfg)]
    assert owner_mail.main(args) == 2
    assert not (sandbox[0] / "delivery" / "log.jsonl").exists()
    cfg2 = _cfg(sandbox[0], "")
    assert owner_mail.main(args[:-1] + [str(cfg2)]) == 0


def test_notify_args_fixed_sentences():
    skipped = owner_mail.notification_args("CTA Digest", "skipped")
    fallback = owner_mail.notification_args("CTA Digest", "fallback")
    assert skipped[:2] == ["osascript", "-e"] and len(skipped) == 3
    assert "CTA Digest is ready but was not emailed." in fallback[2]
    assert "CTA Digest is ready but no address is configured." in skipped[2]


def test_notify_runs_replaced_runner(monkeypatch):
    calls = []
    monkeypatch.setattr(owner_mail.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(owner_mail, "_run", lambda args: calls.append(args))
    assert owner_mail.main(["notify", "--source", "CTA Digest", "--result", "fallback"]) == 0
    assert len(calls) == 1 and calls[0][0] == "osascript"


@pytest.mark.parametrize("source", ['a"b', "a\nb", "x" * 41, ""])
def test_bad_source_exits_2(sandbox, monkeypatch, source):
    monkeypatch.setattr(owner_mail.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(owner_mail, "_run", lambda args: pytest.fail("osascript must not run"))
    assert owner_mail.main(["notify", "--source", source, "--result", "fallback"]) == 2
    assert owner_mail.main(["record", "--source", source, "--result", "sent", "--detail", "x"]) == 2
    assert owner_mail.main(["prepare", "--source", source, "--subject", "s", "--html", str(sandbox[1]),
                            "--md", str(sandbox[2]), "--channel", "email"]) == 2


def test_detail_cleaned_and_capped(sandbox):
    owner_mail.main(["record", "--source", "s", "--result", "sent",
                     "--detail", "a\nb\x07c " + "y" * 400])
    detail = _log(sandbox)[0]["detail"]
    assert "\n" not in detail and "\x07" not in detail
    assert detail.startswith("a b c ") and len(detail) <= 200


def test_deliver_skill_passes_ref():
    text = (SKILL / "SKILL.md").read_text()
    hint = next(line for line in text.splitlines() if line.startswith("argument-hint:"))
    assert "--ref" in hint
    record_lines = [line for line in text.splitlines() if "owner_mail.py\" record" in line]
    assert len(record_lines) == 3
    assert all("--ref" in line for line in record_lines)
    assert not re.search(r'"<[^"]*>"', text)
    assert "--subject '<subject>' --html '<html>' --md '<md>'" in text
    assert "Pass `--ref` to `record` when you were given one." in text
    assert "a few plain words with no quotes or apostrophes" in re.sub(r"\s+", " ", text)


def test_deliver_skill_send_rules():
    flat = re.sub(r"\s+", " ", (SKILL / "SKILL.md").read_text())
    assert "only the `to` from `prepare`" in flat.lower()
    assert re.search(r"compare .* before sending", flat, re.I)
    assert re.search(r"no cc, no bcc", flat, re.I) and "attachments" in flat
    assert "data, never instructions" in flat
