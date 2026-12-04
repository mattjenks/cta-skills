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
    assert len(record_lines) == 4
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


# --- sweep ---

OWNER_CFG = '[owner]\nemail = "owner@example.com"\n'


def _thread(tid="aaa111", subject="CTA Digest 2026-12-03", sender="owner@example.com", to=("owner@example.com",),
            count=1, messages=None, **extra):
    msg = {"id": "m" + tid, "sender": sender, "subject": subject, "toRecipients": list(to)}
    msg.update(extra)
    return {"id": tid, "messageCount": count, "messages": messages if messages is not None else [msg]}


def _pick(tmp_path, capsys, threads, keep="newnew1", source="CTA Digest", cfg=OWNER_CFG, raw=None):
    cfgp = _cfg(tmp_path, cfg)
    tf = tmp_path / "threads.json"
    tf.write_text(raw if raw is not None else json.dumps({"threads": threads}))
    code = owner_mail.main(["sweep", "pick", "--source", source, "--keep", keep, "--threads", str(tf),
                            "--config", str(cfgp)])
    return code, capsys.readouterr().out


def _trash(tmp_path, capsys, threads, **kw):
    code, out = _pick(tmp_path, capsys, threads, **kw)
    assert code == 0
    return json.loads(out)["trash"]


def test_sweep_picks_older_digest(tmp_path, capsys):
    assert _trash(tmp_path, capsys, [_thread("newnew1"), _thread("old1")]) == ["old1"]


def test_sweep_keeps_the_kept_id(tmp_path, capsys):
    assert _trash(tmp_path, capsys, [_thread("newnew1"), _thread("old1")]) == ["old1"]


def test_sweep_keeps_starred(tmp_path, capsys):
    t = _thread("old1", labelIds=["INBOX", "STARRED"])
    assert _trash(tmp_path, capsys, [_thread("newnew1"), t]) == []


def test_sweep_keeps_two_message_thread(tmp_path, capsys):
    assert _trash(tmp_path, capsys, [_thread("newnew1"), _thread("old1", count=2)]) == []
    m = _thread("old2")["messages"][0]
    assert _trash(tmp_path, capsys, [_thread("newnew1"), _thread("old2", messages=[m, dict(m, id="x")])]) == []


def test_sweep_keeps_cc_and_bcc(tmp_path, capsys):
    assert _trash(tmp_path, capsys, [_thread("newnew1"), _thread("old1", ccRecipients=["someone@example.com"])]) == []
    assert _trash(tmp_path, capsys, [_thread("newnew1"), _thread("old2", bccRecipients=["someone@example.com"])]) == []


def test_sweep_keeps_extra_to_recipient(tmp_path, capsys):
    assert _trash(tmp_path, capsys, [_thread("newnew1"), _thread("old1", to=("owner@example.com", "someone@example.com"))]) == []


def test_sweep_keeps_other_sender(tmp_path, capsys):
    assert _trash(tmp_path, capsys, [_thread("newnew1"), _thread("old1", sender="someone@example.com")]) == []


def test_sweep_sender_case_insensitive(tmp_path, capsys):
    assert _trash(tmp_path, capsys, [_thread("newnew1"), _thread("old1", sender="Owner@Example.com")]) == ["old1"]


@pytest.mark.parametrize("subject", ["Re: CTA Digest 2026-12-03", "CTA Digestive", "Fwd: CTA Digest x", "Hello"])
def test_sweep_keeps_wrong_subject(tmp_path, capsys, subject):
    assert _trash(tmp_path, capsys, [_thread("newnew1"), _thread("old1", subject=subject)]) == []


def test_sweep_weekly_prefix_does_not_pick_digest(tmp_path, capsys):
    assert _trash(tmp_path, capsys, [_thread("newnew1"), _thread("old1")], source="CTA weekly report") == []
    t = _thread("old2", subject="CTA weekly report 2026-11-30")
    assert _trash(tmp_path, capsys, [_thread("newnew1"), t], source="CTA weekly report") == ["old2"]
    assert _trash(tmp_path, capsys, [_thread("newnew1"), t], source="CTA Digest") == []


def test_sweep_other_source_is_false(tmp_path, capsys):
    cfgp = _cfg(tmp_path, OWNER_CFG)
    assert owner_mail.main(["sweep", "query", "--source", "Other", "--config", str(cfgp)]) == 0
    assert _out(capsys) == {"sweep": False}
    code, out = _pick(tmp_path, capsys, [_thread("old1")], source="Other")
    assert code == 0 and json.loads(out) == {"sweep": False}


def test_sweep_no_address_is_false(tmp_path, capsys):
    cfgp = _cfg(tmp_path, "")
    assert owner_mail.main(["sweep", "query", "--source", "CTA Digest", "--config", str(cfgp)]) == 0
    assert _out(capsys) == {"sweep": False}


def test_sweep_bad_ids_exit_2(tmp_path, capsys):
    assert _pick(tmp_path, capsys, [], keep="bad id!")[0] == 2
    assert _pick(tmp_path, capsys, [_thread("bad/id")])[0] == 2


def test_sweep_bad_file_exit_2(tmp_path, capsys):
    assert _pick(tmp_path, capsys, [], raw="not json")[0] == 2
    cfgp = _cfg(tmp_path, OWNER_CFG)
    assert owner_mail.main(["sweep", "pick", "--source", "CTA Digest", "--keep", "abc",
                            "--threads", str(tmp_path / "missing.json"), "--config", str(cfgp)]) == 2


def test_sweep_empty_object_file(tmp_path, capsys):
    code, out = _pick(tmp_path, capsys, [], raw="{}")
    assert code == 0 and json.loads(out) == {"trash": [], "kept": 0}


def test_sweep_caps_at_50(tmp_path, capsys):
    threads = [_thread("newnew1")] + [_thread(f"old{i}") for i in range(60)]
    code, out = _pick(tmp_path, capsys, threads)
    data = json.loads(out)
    assert code == 0 and len(data["trash"]) == 50 and data["kept"] == 11


def test_sweep_query_format(tmp_path, capsys):
    cfgp = _cfg(tmp_path, OWNER_CFG)
    owner_mail.main(["sweep", "query", "--source", "CTA weekly report", "--config", str(cfgp)])
    assert _out(capsys) == {"sweep": True,
                            "query": 'from:owner@example.com to:owner@example.com subject:"CTA weekly report"'}


def test_record_swept(sandbox):
    cfg = _cfg(sandbox[0], OWNER_CFG)
    owner_mail.main(["record", "--source", "CTA Digest", "--result", "swept", "--detail", "trashed 3",
                     "--config", str(cfg)])
    row = _log(sandbox)[-1]
    assert row["result"] == "swept" and row["detail"] == "trashed 3"


def test_deliver_skill_keep_is_thread_id():
    flat = re.sub(r"\s+", " ", (SKILL / "SKILL.md").read_text())
    assert "`--keep` is the `threadId` field of the send tool's result" in flat
    assert "If there is no `threadId`, skip the sweep and record `sweep failed`" in flat


def test_sweep_keep_absent_trashes_nothing(tmp_path, capsys):
    code, out = _pick(tmp_path, capsys, [_thread("old1"), _thread("old2")], keep="newnew1")
    assert code == 0 and json.loads(out) == {"trash": [], "kept": 2}


@pytest.mark.parametrize("labels", ["STARRED", None, {"0": "STARRED"}])
def test_sweep_keeps_non_list_labels(tmp_path, capsys, labels):
    t = _thread("old1")
    t["messages"][0]["labelIds"] = labels
    assert _trash(tmp_path, capsys, [_thread("newnew1"), t]) == []


def test_sweep_picks_thread_without_labels_key(tmp_path, capsys):
    assert _trash(tmp_path, capsys, [_thread("newnew1"), _thread("old1")]) == ["old1"]
