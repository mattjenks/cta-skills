import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import newsletters
from test_newsletters_extract import run, run_ok


@pytest.fixture(autouse=True)
def _forbidden(tmp_path, monkeypatch):
    fake = tmp_path / "fake-gigatech-kb"
    fake.mkdir(exist_ok=True)
    (fake / "secret.md").write_text("x")
    monkeypatch.setenv("CTA_FORBIDDEN_ROOT", str(fake))
    return fake


class Env:
    def __init__(self, tmp_path):
        self.tmp = tmp_path
        self.run = tmp_path / "run"
        self.idx = tmp_path / "idx"
        self.kb = tmp_path / "kb"
        self.run.mkdir()
        self.idx.mkdir()
        (self.kb / "projects" / "alpha").mkdir(parents=True)
        self.evidence = self.kb / "projects" / "alpha" / "README.md"
        self.evidence.write_text("alpha\n")
        self.config = tmp_path / "config.toml"
        self.config.write_text(
            f'kb = "{self.kb}"\n[monitor.newsletters]\n'
            'senders = ["a@b.com"]\n')
        self.needs = [
            {"id": f"n{p}", "project": "alpha", "kind": "backlog", "text": f"Need {p}",
             "path": str(self.evidence), "line": 1, "priority": p} for p in range(1, 4)]
        (self.idx / "needs.json").write_text(json.dumps({"needs": self.needs}))
        (self.run / "newsletters").mkdir()

    def common(self):
        return ["--run", str(self.run), "--index", str(self.idx), "--config", str(self.config)]

    def triage(self, scores, name="triage-1.json"):
        path = self.tmp / name
        path.write_text(json.dumps({"schema": "cta.monitor.newsletters.triage", "version": 1,
                                    "scores": scores}))
        return str(path)

    def candidates(self, n):
        rows = [{"id": f"id{i:02d}", "url": f"https://example.com/p{i}", "title": f"Title {i}",
                 "blurb": "b", "source": "Src"} for i in range(n)]
        (self.run / "newsletters" / "candidates.json").write_text(json.dumps({"candidates": rows}))

    def shortlist(self, scores, capsys):
        self.candidates(max(len(scores), 1))
        return run_ok(["shortlist", "--run", str(self.run), "--index", str(self.idx),
                       "--triage", self.triage(scores)], capsys)["shortlist"]

    def reply(self, name, doc):
        path = self.tmp / name
        path.write_text(doc if isinstance(doc, str) else json.dumps(doc))
        return str(path)

    def read(self, id_, **extra):
        return self.reply(f"read-{id_}.json", {"schema": "cta.monitor.newsletters.read", "version": 1,
                                               "id": id_, "technique": "t", "prerequisites": "p",
                                               "repo_url": None, **extra})

    def fit(self, id_, **extra):
        doc = {"schema": "cta.monitor.newsletters.fit", "version": 1, "id": id_, "keep": True,
               "already_built": False, "evidence": [str(self.evidence)], "first_step": "do it",
               "effort": "small", "bullets": ["one", "two"], **extra}
        return self.reply(f"fit-{id_}.json", doc)

    def merge(self, capsys, reads, fits, extra=()):
        out = self.tmp / "newsletters.json"
        run_ok(["merge", *self.common(), "--out", str(out)]
               + [a for r in reads for a in ("--read", r)]
               + [a for f in fits for a in ("--fit", f)] + list(extra), capsys)
        return json.loads(out.read_text())


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


def sc(id_, score, need):
    return {"id": id_, "score": score, "need_id": need, "reason": "r"}


def test_shortlist_threshold_and_need(env, capsys):
    short = env.shortlist([sc("id00", 9, "n1"), sc("id01", 9, None), sc("id02", 7, "n1"),
                           sc("id03", 9, "nope")], capsys)
    assert [s["id"] for s in short] == ["id00"]
    s = short[0]
    assert s["url"] == "https://example.com/p0" and s["title"] == "Title 0" and s["source"] == "Src"
    assert s["need"]["id"] == "n1"
    saved = json.loads((env.run / "newsletters" / "shortlist.json").read_text())
    assert saved == {"shortlist": short, "errors": []}


def test_shortlist_keeps_eight_and_up_with_no_cap(env, capsys):
    scores = [sc(f"id{i:02d}", 8 + i % 3, "n1") for i in range(12)] + [sc("id12", 7, "n1")]
    short = env.shortlist(scores, capsys)
    assert len(short) == 12 and "id12" not in {s["id"] for s in short}


def test_shortlist_groups_by_need(env, capsys):
    short = env.shortlist([sc("id00", 8, "n2"), sc("id01", 9, "n1"), sc("id02", 10, "n2"),
                           sc("id03", 8, "n1"), sc("id04", 9, "n2")], capsys)
    assert [(s["need"]["id"], s["id"]) for s in short] == [
        ("n1", "id01"), ("n1", "id03"), ("n2", "id02"), ("n2", "id04"), ("n2", "id00")]


def sn(id_, *pairs):
    return {"id": id_, "needs": [{"need_id": n, "score": s} for n, s in pairs], "reason": "r"}


def test_shortlist_takes_the_best_of_every_need_scored(env, capsys):
    short = env.shortlist([sn("id00", ("n2", 6), ("n1", 9)), sn("id01", ("n1", 5), ("n3", 7)),
                           sn("id02")], capsys)
    assert [(s["id"], s["need"]["id"]) for s in short] == [("id00", "n1")]


def test_shortlist_breaks_a_tie_for_planned_work(env, capsys):
    env.needs[0]["kind"] = "question"
    (env.idx / "needs.json").write_text(json.dumps({"needs": env.needs}))
    short = env.shortlist([sn("id00", ("n1", 8), ("n3", 8))], capsys)
    assert short[0]["need"]["id"] == "n3"


def test_shortlist_skips_bad_need_rows(env, capsys):
    rows = [{"id": "id00", "needs": [{"need_id": "n1", "score": 11}, {"need_id": ["n1"], "score": 9},
                                     {"need_id": "nope", "score": 9}, "x", {"need_id": "n2", "score": 8}],
             "reason": "r"},
            {"id": "id01", "needs": "n1", "reason": "r"}]
    short = env.shortlist(rows, capsys)
    assert [(s["id"], s["need"]["id"]) for s in short] == [("id00", "n2")]


def test_shortlist_writes_read_for_article_linked_to_its_email(env, capsys):
    rows = [{"id": "id00", "url": "https://mail.google.com/mail/u/0/#all/abc", "title": "Jev", "blurb": "Explains Jev.",
             "source": "Src", "kind": "full"},
            {"id": "id01", "url": "https://example.com/p1", "title": "Web", "blurb": "b", "source": "Src",
             "kind": "full"}]
    (env.run / "newsletters" / "candidates.json").write_text(json.dumps({"candidates": rows}))
    run_ok(["shortlist", "--run", str(env.run), "--index", str(env.idx),
            "--triage", env.triage([sc("id00", 9, "n1"), sc("id01", 9, "n1")])], capsys)
    read = json.loads((env.run / "newsletters" / "read-id00.json").read_text())
    assert read["technique"] == "Explains Jev." and read["repo_url"] is None
    assert not (env.run / "newsletters" / "read-id01.json").exists()


def test_shown_items_not_repeated(env, capsys, tmp_path):
    shown = tmp_path / "monitor" / "newsletters"
    shown.mkdir(parents=True)
    (shown / "shown.jsonl").write_text(
        json.dumps({"url": "https://example.com/p0", "date": datetime.now(timezone.utc).date().isoformat()}) + "\n")
    short = env.shortlist([sc("id00", 9, "n1"), sc("id01", 9, "n1")], capsys)
    assert [s["id"] for s in short] == ["id01"]


def make_short(env, capsys, n=1):
    return env.shortlist([sc(f"id{i:02d}", 9, "n1") for i in range(n)], capsys)


def test_merge_keeps_valid_fit(env, capsys):
    make_short(env, capsys)
    long = "x" * 400
    doc = env.merge(capsys, [env.read("id00", repo_url="https://github.com/o/r")],
                    [env.fit("id00", bullets=[long, "two"])])
    assert doc["ok"] is True and doc["errors"] == []
    (item,) = doc["items"]
    assert item["title"] == "Title 0" and item["url"] == "https://example.com/p0"
    assert item["project"] == "alpha" and item["source"] == "Src"
    assert item["need"] == {"text": "Need 1", "path": str(env.evidence)}
    assert item["bullets"] == ["x" * 300, "two"]
    assert item["repo_url"] == "https://github.com/o/r"


def test_merge_drops_already_built(env, capsys):
    make_short(env, capsys)
    doc = env.merge(capsys, [env.read("id00")], [env.fit("id00", already_built=True)])
    assert doc["items"] == [] and doc["errors"] == []


def test_merge_drops_keep_false(env, capsys):
    make_short(env, capsys)
    assert env.merge(capsys, [env.read("id00")], [env.fit("id00", keep=False)])["items"] == []


def test_merge_rejects_unknown_need_and_outside_evidence(env, capsys, tmp_path, _forbidden):
    make_short(env, capsys, 4)
    outside = tmp_path / "outside.md"
    outside.write_text("x")
    link = env.kb / "link.md"
    link.symlink_to(_forbidden / "secret.md")
    # id01: evidence outside the roots; id02: evidence in the forbidden folder; id03: fit id not in shortlist
    # id00: need removed from needs.json after the shortlist was made
    fits = [env.fit("id01", evidence=[str(outside)]),
            env.fit("id02", evidence=[str(link)]),
            env.fit("id03", evidence=[str(env.kb / "missing.md")]),
            env.fit("id99")]
    doc = env.merge(capsys, [env.read(f"id0{i}") for i in range(4)], fits)
    assert doc["items"] == []
    (env.idx / "needs.json").write_text(json.dumps({"needs": []}))
    doc = env.merge(capsys, [env.read("id00")], [env.fit("id00")])
    assert doc["items"] == []


def test_merge_fields_come_from_shortlist(env, capsys):
    make_short(env, capsys)
    doc = env.merge(capsys,
                    [env.read("id00", url="https://evil.io/x", title="Evil", need={"text": "bad"})],
                    [env.fit("id00", url="https://evil.io/y", title="Evil2", source="Evil",
                             need={"text": "bad"}, project="evil")])
    (item,) = doc["items"]
    assert item["url"] == "https://example.com/p0" and item["title"] == "Title 0"
    assert item["source"] == "Src" and item["need"]["text"] == "Need 1" and item["project"] == "alpha"


@pytest.mark.parametrize("url,ok", [
    ("https://github.com/o/r", True),
    ("https://github.com/o/r/", True),
    ("https://github.com/o", False),
    ("https://gitlab.com/o/r", False),
    ("https://github.com/o/r/../../x", False),
    ("http://github.com/o/r", False),
    (None, False),
])
def test_merge_repo_url_form(env, capsys, url, ok):
    make_short(env, capsys)
    doc = env.merge(capsys, [env.read("id00", repo_url=url)], [env.fit("id00")])
    (item,) = doc["items"]
    assert item["repo_url"] == (url if ok else None)


def test_merge_bad_reply_is_an_error(env, capsys):
    make_short(env, capsys, 2)
    doc = env.merge(capsys, [env.read("id00"), env.read("id01")],
                    [env.reply("fit-id00.json", "not json {"), env.fit("id01")])
    assert doc["ok"] is True
    assert [i["title"] for i in doc["items"]] == ["Title 1"]
    assert len(doc["errors"]) == 1 and isinstance(doc["errors"][0], str)


def test_merge_oversize_reply_is_an_error(env, capsys):
    make_short(env, capsys)
    big = env.reply("fit-id00.json", " " * (1024 * 1024 + 1))
    doc = env.merge(capsys, [], [big])
    assert doc["items"] == [] and len(doc["errors"]) == 1


def test_merge_has_no_item_cap(env, capsys):
    make_short(env, capsys, 7)
    fits = [env.fit(f"id{i:02d}") for i in range(7)]
    reads = [env.read(f"id{i:02d}") for i in range(7)]
    assert len(env.merge(capsys, reads, fits)["items"]) == 7


def test_merge_empty_shortlist_still_writes(env, capsys):
    env.candidates(1)
    run_ok(["shortlist", "--run", str(env.run), "--index", str(env.idx), "--triage", env.triage([])], capsys)
    doc = env.merge(capsys, [], [])
    assert doc["items"] == [] and doc["ok"] is True


def test_envelope_has_no_counts(env, capsys):
    make_short(env, capsys, 2)
    doc = env.merge(capsys, [env.read("id00")],
                    [env.fit("id00"), env.reply("fit-id01.json", "bad")])
    assert set(doc) == {"schema", "version", "ok", "errors", "items"}
    assert doc["schema"] == "cta.monitor.newsletters" and doc["version"] == 1

    def ints(value):
        if isinstance(value, bool):
            return []
        if isinstance(value, int):
            return [value]
        if isinstance(value, dict):
            return [n for v in value.values() for n in ints(v)]
        if isinstance(value, list):
            return [n for v in value for n in ints(v)]
        return []
    assert ints({k: v for k, v in doc.items() if k != "version"}) == []


def write_messages(env, ids):
    (env.run / "newsletters" / "messages.jsonl").write_text(
        "".join(json.dumps({"message_id": i}) + "\n" for i in ids))


def test_done_rejects_bad_id(env, capsys):
    write_messages(env, ["msg-0001"])
    for bad in ("x;y", "msg-9999"):
        code, _, err = run(["done", "--run", str(env.run), "--message-id", bad, "--result", "filed"], capsys)
        assert code == 2 and "error" in json.loads(err)
    code, _, _ = run(["done", "--run", str(env.run), "--message-id", "msg-0001", "--result", "odd"], capsys)
    assert code == 2


def test_actions_skip_filed_and_done_records(env, capsys):
    write_messages(env, ["msg-0001", "msg-0002", "msg-0003", "msg-0004"])
    run_ok(["done", "--run", str(env.run), "--message-id", "msg-0001", "--result", "filed"], capsys)
    run_ok(["done", "--run", str(env.run), "--message-id", "msg-0002", "--result", "gone"], capsys)
    run_ok(["done", "--run", str(env.run), "--message-id", "msg-0003", "--result", "failed"], capsys)
    out = run_ok(["actions", "--run", str(env.run), "--config", str(env.config)], capsys)
    assert out["label"] == "cta/newsletters/processed"
    assert out["message_ids"] == ["msg-0003", "msg-0004"]


def test_delivered_appends_and_prunes(env, capsys, tmp_path):
    make_short(env, capsys)
    doc = env.merge(capsys, [env.read("id00")], [env.fit("id00")])
    (env.run / "newsletters.json").write_text(json.dumps(doc))
    shown = tmp_path / "monitor" / "newsletters" / "shown.jsonl"
    shown.parent.mkdir(parents=True, exist_ok=True)
    old = (datetime.now(timezone.utc).date() - timedelta(days=31)).isoformat()
    shown.write_text(json.dumps({"url": "https://example.com/old", "date": old}) + "\n")
    run_ok(["delivered", "--run", str(env.run)], capsys)
    rows = [json.loads(l) for l in shown.read_text().splitlines()]
    assert rows == [{"url": "https://example.com/p0", "date": datetime.now(timezone.utc).date().isoformat()}]


def shortlist_raw(env, files, capsys):
    return run(["shortlist", "--run", str(env.run), "--index", str(env.idx), "--triage", *files], capsys)


def test_shortlist_skips_bad_field_types(env, capsys):
    env.candidates(3)
    path = env.triage([sc("id00", 9, ["x"]), {"id": {"a": 1}, "score": 9, "need_id": "n1", "reason": "r"},
                       sc("id01", 9, "n1")])
    code, out, _ = shortlist_raw(env, [path], capsys)
    assert code == 0
    assert [s["id"] for s in json.loads(out)["shortlist"]] == ["id01"]


@pytest.mark.parametrize("score", ["NaN", "11", "-1", "true", "Infinity", "99"])
def test_shortlist_rejects_out_of_range_scores(env, capsys, score):
    env.candidates(2)
    path = env.reply("triage-1.json", '{"schema": "cta.monitor.newsletters.triage", "version": 1, "scores": ['
                     '{"id": "id00", "score": %s, "need_id": "n1", "reason": "r"},'
                     '{"id": "id01", "score": 10, "need_id": "n1", "reason": "r"}]}' % score)
    code, out, _ = shortlist_raw(env, [path], capsys)
    assert code == 0
    assert [s["id"] for s in json.loads(out)["shortlist"]] == ["id01"]


def test_bad_triage_file_becomes_envelope_error(env, capsys):
    env.candidates(2)
    bad = env.reply("triage-bad.json", "not json {")
    good = env.triage([sc("id00", 9, "n1")])
    shortlist_raw(env, [bad, good], capsys)
    saved = json.loads((env.run / "newsletters" / "shortlist.json").read_text())
    assert saved["errors"] == ["triage reply triage-bad: reply is not JSON"]
    doc = env.merge(capsys, [env.read("id00")], [env.fit("id00"), env.reply("fit-id01.json", "bad")])
    assert doc["errors"][0] == "triage reply triage-bad: reply is not JSON"
    assert len(doc["errors"]) == 2 and len(doc["items"]) == 1


def test_merge_issue_need_kept(env, capsys):
    url = "https://github.com/o/r"
    env.needs[0].update(kind="issue", path=url, line=0)
    (env.idx / "needs.json").write_text(json.dumps({"needs": env.needs}))
    make_short(env, capsys)
    doc = env.merge(capsys, [env.read("id00")], [env.fit("id00", evidence=[url])])
    assert len(doc["items"]) == 1
    assert doc["items"][0]["need"]["path"] == url


def test_merge_other_url_evidence_rejected(env, capsys):
    env.needs[0].update(kind="issue", path="https://github.com/o/r", line=0)
    (env.idx / "needs.json").write_text(json.dumps({"needs": env.needs}))
    make_short(env, capsys)
    doc = env.merge(capsys, [env.read("id00")],
                    [env.fit("id00", evidence=["https://github.com/o/other"])])
    assert doc["items"] == []
    doc = env.merge(capsys, [env.read("id00")],
                    [env.fit("id00", evidence=["https://github.com/o/r", "https://evil.io/x"])])
    assert doc["items"] == []


def test_merge_url_evidence_needs_url_need(env, capsys):
    make_short(env, capsys)
    doc = env.merge(capsys, [env.read("id00")], [env.fit("id00", evidence=["https://github.com/o/r"])])
    assert doc["items"] == []


def test_merge_drops_item_without_read_reply(env, capsys):
    make_short(env, capsys, 3)
    doc = env.merge(capsys,
                    [env.read("id01"), env.read("id02", technique="")],
                    [env.fit("id00"), env.fit("id01"), env.fit("id02")])
    assert [i["url"] for i in doc["items"]] == ["https://example.com/p1"]
