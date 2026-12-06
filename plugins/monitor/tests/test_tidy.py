"""tidy.py: the search query and the pick of older CTA mail to trash."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "tidy.py"
OWNER = "owner@example.com"
DIGEST = "CTA Digest"
WEEKLY = "CTA weekly report"
TODAY = "2026-12-04"


@pytest.fixture
def config(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(f'[owner]\nemail = "{OWNER}"\n')
    return path


def run(*args):
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True)


def thread(tid, subject, **over):
    msg = {"sender": OWNER, "subject": subject, "toRecipients": [OWNER], "ccRecipients": [],
           "labelIds": ["INBOX"]}
    msg.update(over.pop("msg", {}))
    out = {"id": tid, "messageCount": 1, "messages": [msg]}
    out.update(over)
    return out


def pick(tmp_path, config, source, threads):
    path = tmp_path / "threads.json"
    path.write_text(json.dumps({"threads": threads}))
    res = run("pick", "--source", source, "--threads", str(path), "--config", str(config),
              "--today", TODAY)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


def d(tid, date, **kw):
    return thread(tid, f"CTA daily digest {date}", **kw)


def legacy(tid, date, half="AM", **kw):
    return thread(tid, f"CTA Digest {date} {half}: 2 en route", **kw)


def test_query_format(config):
    res = run("query", "--source", DIGEST, "--config", str(config))
    assert json.loads(res.stdout) == {
        "tidy": True, "query": f'from:{OWNER} to:{OWNER} -is:starred subject:(CTA digest)'}
    res = run("query", "--source", WEEKLY, "--config", str(config))
    assert json.loads(res.stdout)["query"] == f'from:{OWNER} to:{OWNER} -is:starred subject:(CTA weekly report)'


def test_query_unknown_source_and_no_address(config, tmp_path):
    assert json.loads(run("query", "--source", "Other", "--config", str(config)).stdout) == {"tidy": False}
    missing = tmp_path / "none.toml"
    assert json.loads(run("query", "--source", DIGEST, "--config", str(missing)).stdout) == {"tidy": False}


def test_pick_unknown_source_and_no_address(config, tmp_path):
    assert pick(tmp_path, config, "Other", [d("a1", "2026-12-01")]) == {"tidy": False}
    path = tmp_path / "t.json"
    path.write_text(json.dumps({"threads": [d("a1", "2026-12-01")]}))
    res = run("pick", "--source", DIGEST, "--threads", str(path), "--config", str(tmp_path / "none.toml"))
    assert json.loads(res.stdout) == {"tidy": False}


def test_older_trashed_newest_kept(tmp_path, config):
    out = pick(tmp_path, config, DIGEST, [d("old1", "2026-12-02"), d("new1", "2026-12-04"), d("mid1", "2026-12-03")])
    assert out == {"tidy": True, "trash": ["old1", "mid1"], "keep": ["new1"]}


def test_same_date_keeps_only_the_latest_gmail_id(tmp_path, config):
    am, pm, old = "1a24b0ea45a4948e", "1a24c83f75ae64d3", "1a2475df37a05d2a"
    out = pick(tmp_path, config, DIGEST, [d(am, "2026-12-04"), d(old, "2026-12-03"), d(pm, "2026-12-04")])
    assert out == {"tidy": True, "trash": [am, old], "keep": [pm]}


def test_same_date_with_a_non_gmail_id_keeps_all(tmp_path, config):
    pm = "1a24c83f75ae64d3"
    out = pick(tmp_path, config, DIGEST, [d(pm, "2026-12-04"), d("ZZ1", "2026-12-04"), d("o1", "2026-12-03")])
    assert out["trash"] == ["o1"] and sorted(out["keep"]) == sorted([pm, "ZZ1"])


def test_same_date_am_and_pm_legacy_both_kept(tmp_path, config):
    out = pick(tmp_path, config, DIGEST, [legacy("am1", "2026-12-04", "AM"), legacy("pm1", "2026-12-04", "PM"),
                                          legacy("o1", "2026-12-03", "PM")])
    assert out["trash"] == ["o1"] and sorted(out["keep"]) == ["am1", "pm1"]


def test_legacy_and_new_digest_formats_share_a_kind(tmp_path, config):
    out = pick(tmp_path, config, DIGEST, [legacy("old1", "2026-12-02"), d("new1", "2026-12-04"),
                                          legacy("mid1", "2026-12-03", "PM"), d("old2", "2026-12-01")])
    assert out["trash"] == ["old1", "mid1", "old2"] and out["keep"] == ["new1"]


def test_legacy_weekly_format(tmp_path, config):
    old = thread("wk1", "CTA weekly report 2026-11-20: amber \u2014 2 to decide")
    new = thread("wk2", "CTA weekly report 2026-12-03")
    assert pick(tmp_path, config, WEEKLY, [old, new]) == {"tidy": True, "trash": ["wk1"], "keep": ["wk2"]}


def test_two_threads_with_newest_key_both_kept(tmp_path, config):
    out = pick(tmp_path, config, DIGEST, [d("a1", "2026-12-04"), d("b1", "2026-12-04"), d("c1", "2026-12-03")])
    assert out["trash"] == ["c1"] and sorted(out["keep"]) == ["a1", "b1"]


def test_one_candidate_or_one_key_trashes_nothing(tmp_path, config):
    assert pick(tmp_path, config, DIGEST, [d("a1", "2026-12-04")])["trash"] == []
    assert pick(tmp_path, config, DIGEST, [d("a1", "2026-12-04"), d("b1", "2026-12-04")])["trash"] == []
    assert pick(tmp_path, config, DIGEST, [])["trash"] == []


def test_empty_object_trashes_nothing(tmp_path, config):
    path = tmp_path / "t.json"
    path.write_text("{}")
    res = run("pick", "--source", DIGEST, "--threads", str(path), "--config", str(config))
    assert res.returncode == 0 and json.loads(res.stdout)["trash"] == []


def test_starred_kept(tmp_path, config):
    old = d("old1", "2026-12-01", msg={"labelIds": ["INBOX", "STARRED"]})
    out = pick(tmp_path, config, DIGEST, [old, d("new1", "2026-12-04")])
    assert out["trash"] == [] and out["keep"] == ["new1"]


def test_label_ids_non_list_kept(tmp_path, config):
    bad = d("bad1", "2026-12-01", msg={"labelIds": "STARRED"})
    out = pick(tmp_path, config, DIGEST, [bad, d("old1", "2026-12-03"), d("new1", "2026-12-04")])
    assert out["trash"] == ["old1"]


def summary_thread(tid, date):
    """The real THREAD_VIEW_SUMMARY shape: no labelIds, no date, no ccRecipients on the message."""
    return {"id": tid, "messageCount": 1,
            "messages": [{"id": tid, "threadId": tid, "sender": OWNER, "toRecipients": [OWNER],
                          "subject": f"CTA daily digest {date}"}]}


def test_summary_view_without_label_ids_is_tidied(tmp_path, config):
    threads = [summary_thread("new1", "2026-12-04"), summary_thread("old1", "2026-12-03"),
               summary_thread("old2", "2026-12-02")]
    assert pick(tmp_path, config, DIGEST, threads) == {"tidy": True, "trash": ["old1", "old2"], "keep": ["new1"]}


def test_future_dated_thread_neither_kept_nor_trashed(tmp_path, config):
    future = d("fut1", "2099-01-01")
    out = pick(tmp_path, config, DIGEST, [future, d("old1", "2026-12-01"), d("new1", "2026-12-04")])
    assert out == {"tidy": True, "trash": ["old1"], "keep": ["new1"]}


def test_tomorrow_still_a_candidate(tmp_path, config):
    out = pick(tmp_path, config, DIGEST, [d("old1", "2026-12-04"), d("new1", "2026-12-05")])
    assert out["trash"] == ["old1"] and out["keep"] == ["new1"]


def test_two_message_thread_kept(tmp_path, config):
    old = d("old1", "2026-12-01")
    old["messageCount"] = 2
    old["messages"].append(dict(old["messages"][0]))
    assert pick(tmp_path, config, DIGEST, [old, d("new1", "2026-12-04")])["trash"] == []


def test_cc_and_other_sender_kept(tmp_path, config):
    cc = d("cc1", "2026-12-01", msg={"ccRecipients": ["someone@example.com"]})
    other = d("ot1", "2026-12-01", msg={"sender": "someone@example.com"})
    to2 = d("to1", "2026-12-01", msg={"toRecipients": [OWNER, "someone@example.com"]})
    assert pick(tmp_path, config, DIGEST, [cc, other, to2, d("new1", "2026-12-04")])["trash"] == []


@pytest.mark.parametrize("subject", ["Re: CTA Digest 2026-12-01 AM: x", "CTA Digestive 2026-12-01 AM: x",
                                     "CTA Digest: no date", "CTA Digest 2026-12-01: no half",
                                     "CTA Digest 2026-12-01 AM x", "CTA daily digest 2026-12-01 extra",
                                     "CTA daily digest 2026-12-01: x", "Re: CTA daily digest 2026-12-01",
                                     "CTA daily digestive 2026-12-01", "CTA daily digest"])
def test_non_candidates_never_trashed(tmp_path, config, subject):
    out = pick(tmp_path, config, DIGEST, [thread("odd1", subject), d("new1", "2026-12-04")])
    assert out["trash"] == []


def test_non_candidate_does_not_set_newest(tmp_path, config):
    future = thread("fut1", "Re: CTA daily digest 2030-01-01")
    out = pick(tmp_path, config, DIGEST, [future, d("old1", "2026-12-01"), d("new1", "2026-12-04")])
    assert out["trash"] == ["old1"]


def test_sources_do_not_cross(tmp_path, config):
    w = lambda tid, date: thread(tid, f"CTA weekly report {date}")
    mixed = [d("dg1", "2026-12-01"), d("dg2", "2026-12-04"), w("wk1", "2026-11-20"), w("wk2", "2026-12-03")]
    assert pick(tmp_path, config, WEEKLY, mixed) == {"tidy": True, "trash": ["wk1"], "keep": ["wk2"]}
    out = pick(tmp_path, config, DIGEST, mixed)
    assert out["trash"] == ["dg1"]


def test_cap_50(tmp_path, config):
    old = [d(f"o{i:03d}", f"2026-09-{(i % 28) + 1:02d}" if i < 28 else f"2026-10-{(i % 28) + 1:02d}") for i in range(60)]
    out = pick(tmp_path, config, DIGEST, old + [d("new1", "2026-12-04")])
    assert len(out["trash"]) == 50 and "new1" not in out["trash"]


@pytest.mark.parametrize("tid", ["bad id", "a/b", "", "x" * 41, 12])
def test_bad_thread_id_exits_2(tmp_path, config, tid):
    path = tmp_path / "t.json"
    path.write_text(json.dumps({"threads": [{"id": tid}]}))
    res = run("pick", "--source", DIGEST, "--threads", str(path), "--config", str(config))
    assert res.returncode == 2 and res.stdout == ""


@pytest.mark.parametrize("body", [None, "not json", "[1]", '{"threads": 3}'])
def test_bad_file_exits_2(tmp_path, config, body):
    path = tmp_path / "t.json"
    if body is not None:
        path.write_text(body)
    res = run("pick", "--source", DIGEST, "--threads", str(path), "--config", str(config))
    assert res.returncode == 2


def test_config_env_and_fallback_key(tmp_path, monkeypatch):
    cfg = tmp_path / "c.toml"
    cfg.write_text('[learn.delivery]\nto = "owner@example.com"\n')
    monkeypatch.setenv("CTA_CONFIG", str(cfg))
    res = subprocess.run([sys.executable, str(SCRIPT), "query", "--source", DIGEST], capture_output=True, text=True)
    assert json.loads(res.stdout)["tidy"] is True
