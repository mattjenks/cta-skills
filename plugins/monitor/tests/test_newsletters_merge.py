import importlib.util
import json
import sys
from pathlib import Path

import pytest

import newsletters
from test_newsletters_extract import run, run_ok
from test_newsletters_items import DDODS, extract_items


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

    @property
    def articles_path(self):
        return self.run / "newsletters" / "articles.json"

    def articles(self):
        return json.loads(self.articles_path.read_text())

    def known(self, keys=(), name="known.json"):
        path = self.tmp / name
        path.write_text(json.dumps({"schema": "cta.research.known", "version": 1, "ok": True,
                                    "keys": list(keys)}))
        return str(path)

    def candidates(self, n):
        rows = [{"id": f"id{i:02d}", "url": f"https://example.com/p{i}", "title": f"Title {i}",
                 "blurb": "b", "source": "Src"} for i in range(n)]
        (self.run / "newsletters" / "candidates.json").write_text(json.dumps({"candidates": rows}))

    def shortlist(self, scores, capsys):
        self.candidates(max(len(scores), 1))
        return run_ok(["shortlist", "--run", str(self.run), "--index", str(self.idx), "--known", self.known(),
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
        run_ok(["merge", *self.common(), "--out", str(out), "--articles", str(self.articles_path)]
               + [a for r in reads for a in ("--read", r)]
               + [a for f in fits for a in ("--fit", f)] + list(extra), capsys)
        return json.loads(out.read_text())


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


def sc(id_, score, need):
    return {"id": id_, "score": score, "need_id": need, "reason": "r"}


def test_shortlist_threshold_and_need(env, capsys):
    short = env.shortlist([sc("id00", 9, "n1"), sc("id01", 9, None), sc("id02", 6, "n1"),
                           sc("id03", 9, "nope")], capsys)
    assert [s["id"] for s in short] == ["id00"]
    s = short[0]
    assert s["url"] == "https://example.com/p0" and s["title"] == "Title 0" and s["source"] == "Src"
    assert s["need"]["id"] == "n1"
    saved = json.loads((env.run / "newsletters" / "shortlist.json").read_text())
    assert saved == {"shortlist": short, "waiting": [], "errors": []}


def test_shortlist_keeps_seven_and_up_with_no_cap(env, capsys):
    scores = [sc(f"id{i:02d}", 7 + i % 4, "n1") for i in range(12)] + [sc("id12", 6, "n1")]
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
    short = env.shortlist([sn("id00", ("n2", 6), ("n1", 9)), sn("id01", ("n1", 5), ("n3", 6)),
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
    run_ok(["shortlist", "--run", str(env.run), "--index", str(env.idx), "--known", env.known(),
            "--triage", env.triage([sc("id00", 9, "n1"), sc("id01", 9, "n1")])], capsys)
    read = json.loads((env.run / "newsletters" / "read-id00.json").read_text())
    assert read["technique"] == "Explains Jev." and read["repo_url"] is None
    assert not (env.run / "newsletters" / "read-id01.json").exists()


def load_script(name, path):
    sys.path.insert(0, str(path.parent))
    try:
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(str(path.parent))
    return module


def test_key_matches_research():
    plugins = Path(__file__).resolve().parents[2]
    research = load_script("research_for_keys", plugins / "research" / "scripts" / "research.py")
    for url in ("https://Example.com/p/a/", "https://example.com/p/a?utm_source=x&id=2&Utm_Medium=y",
                "HTTPS://example.com/p/a#part", "https://mail.google.com/mail/u/0/#all/abc",
                "https://MAIL.google.com/mail/u/0/?utm_x=1#all/abc", "https://example.com/?q=&b=a+b"):
        title = "  Five  Guardrails, EXPLAINED "
        assert newsletters.article_key(url, title) == research.article_key(url, title), url


def test_shortlist_skips_known(env, capsys):
    env.candidates(3)
    rows = json.loads((env.run / "newsletters" / "candidates.json").read_text())["candidates"]
    rows[1].update(url="https://mail.google.com/mail/u/0/#all/abc", title="Jev  Explained")
    rows[2].update(url="https://mail.google.com/mail/u/0/#all/abc", title="Another one")
    (env.run / "newsletters" / "candidates.json").write_text(json.dumps({"candidates": rows}))
    known = env.known(["https://example.com/p0", "https://mail.google.com/mail/u/0#all/abc\njev explained"])
    out = run_ok(["shortlist", "--run", str(env.run), "--index", str(env.idx), "--known", known,
                  "--triage", env.triage([sc(f"id{i:02d}", 9, "n1") for i in range(3)])], capsys)
    assert [s["id"] for s in out["shortlist"]] == ["id02"]


@pytest.mark.parametrize("content", [
    None, "not json {", "[]", '{"schema": "other", "version": 1, "ok": true, "keys": []}',
    '{"schema": "cta.research.known", "version": 2, "ok": true, "keys": []}',
    '{"schema": "cta.research.known", "version": 1, "ok": false, "keys": []}',
    '{"schema": "cta.research.known", "version": 1, "ok": true}',
    '{"schema": "cta.research.known", "version": 1, "ok": true, "keys": [1]}',
])
def test_shortlist_needs_known_file(env, capsys, content):
    env.candidates(1)
    path = env.tmp / "known.json"
    if content is not None:
        path.write_text(content)
    code, _, err = run(["shortlist", "--run", str(env.run), "--index", str(env.idx), "--known", str(path),
                        "--triage", env.triage([sc("id00", 9, "n1")])], capsys)
    assert code == 2 and "known" in json.loads(err)["error"]
    assert not (env.run / "newsletters" / "shortlist.json").exists()


def test_shortlist_requires_known_option(env, capsys):
    env.candidates(1)
    code, _, err = run(["shortlist", "--run", str(env.run), "--index", str(env.idx),
                        "--triage", env.triage([])], capsys)
    assert code == 2 and "--known" in json.loads(err)["error"]


def test_known_file_over_one_megabyte(env, capsys):
    env.candidates(2)
    keys = [f"https://example.com/old/{i:07d}" for i in range(40000)] + ["https://example.com/p0"]
    known = env.known(keys)
    assert Path(known).stat().st_size > 1024 * 1024
    out = run_ok(["shortlist", "--run", str(env.run), "--index", str(env.idx), "--known", known,
                  "--triage", env.triage([sc("id00", 9, "n1"), sc("id01", 9, "n1")])], capsys)
    assert [s["id"] for s in out["shortlist"]] == ["id01"]


def test_shortlist_carries_score_and_reason(env, capsys):
    short = env.shortlist([sn("id00", ("n2", 7), ("n1", 9))], capsys)
    assert (short[0]["score"], short[0]["reason"]) == (9, "r")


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
    run_ok(["shortlist", "--run", str(env.run), "--index", str(env.idx), "--known", env.known(),
            "--triage", env.triage([])], capsys)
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


def test_merge_writes_articles_file(env, capsys):
    make_short(env, capsys)
    doc = env.merge(capsys, [env.read("id00", repo_url="https://github.com/o/r")], [env.fit("id00")])
    assert env.articles() == {"schema": "cta.research.articles", "version": 1, "articles": [{
        "title": "Title 0", "url": "https://example.com/p0", "repo_url": "https://github.com/o/r",
        "source_type": "newsletter", "source": "Src", "score": 9, "need_id": "n1", "need_text": "Need 1",
        "project": "alpha", "reason": "r", "suggestions": ["one", "two"]}]}
    assert set(doc) == {"schema", "version", "ok", "errors", "items"}
    assert set(doc["items"][0]) == {"title", "project", "need", "bullets", "url", "repo_url", "source"}


def test_merge_writes_empty_articles_file(env, capsys):
    make_short(env, capsys)
    env.merge(capsys, [env.read("id00")], [env.fit("id00", keep=False)])
    assert env.articles()["articles"] == []


def test_merge_removes_old_added_file(env, capsys):
    make_short(env, capsys)
    added = env.run / "newsletters" / "added.json"
    added.write_text('{"ok": true}')
    env.merge(capsys, [env.read("id00")], [env.fit("id00")])
    assert not added.exists()


def test_merge_requires_articles_option(env, capsys):
    make_short(env, capsys)
    code, _, err = run(["merge", *env.common(), "--out", str(env.tmp / "n.json")], capsys)
    assert code == 2 and "--articles" in json.loads(err)["error"]


@pytest.mark.parametrize("reason", [None, {"a": 1}])
def test_merge_survives_a_bad_reason_and_link(env, capsys, reason):
    env.candidates(2)
    rows = json.loads((env.run / "newsletters" / "candidates.json").read_text())["candidates"]
    rows[1]["url"] = "https://example.com/bad\ud800"
    (env.run / "newsletters" / "candidates.json").write_text(json.dumps({"candidates": rows}))
    scores = [{**sc(id_, 9, "n1"), "reason": reason} for id_ in ("id00", "id01")]
    run_ok(["shortlist", "--run", str(env.run), "--index", str(env.idx), "--known", env.known(),
            "--triage", env.triage(scores)], capsys)
    doc = env.merge(capsys, [env.read("id00"), env.read("id01")], [env.fit("id00"), env.fit("id01")])
    [article] = env.articles()["articles"]
    assert (article["url"], article["reason"]) == ("https://example.com/p0", "")
    assert doc["errors"] == ["article id01: link is not printable, not stored"]
    assert len(doc["items"]) == 2


def test_repo_link_becomes_mail_link_and_repo_url(env, capsys):
    title, repo = "How LLM routing actually works in production", "https://github.com/katanemo/plano"
    config = env.config.read_text()
    env.config.write_text(config.replace("a@b.com", "avi@dailydoseofds.com"))
    code, _, err = extract_items(env.tmp, capsys, "msg-dd-0300", DDODS,
                                 [{"title": title, "url": repo, "summary": "Routes requests.", "kind": "full"}])
    assert code == 0, err
    env.config.write_text(config)
    run_ok(["dedupe", "--run", str(env.run), "--config", str(env.config)], capsys)
    [cand] = json.loads((env.run / "newsletters" / "candidates.json").read_text())["candidates"]
    assert cand["repo_url"] == repo
    run_ok(["shortlist", "--run", str(env.run), "--index", str(env.idx), "--known", env.known(),
            "--triage", env.triage([sc(cand["id"], 9, "n1")])], capsys)
    read = env.run / "newsletters" / f"read-{cand['id']}.json"
    env.merge(capsys, [str(read)], [env.fit(cand["id"])])
    [article] = env.articles()["articles"]
    assert article["url"] == "https://mail.google.com/mail/u/0/#all/t-msg-dd-0300"
    assert (article["title"], article["repo_url"]) == (title, repo)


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
    write_stored(env, [])
    run_ok(["done", "--run", str(env.run), "--message-id", "msg-0001", "--result", "filed"], capsys)
    run_ok(["done", "--run", str(env.run), "--message-id", "msg-0002", "--result", "gone"], capsys)
    run_ok(["done", "--run", str(env.run), "--message-id", "msg-0003", "--result", "failed"], capsys)
    out = run_ok(["actions", "--run", str(env.run), "--config", str(env.config)], capsys)
    assert out["label"] == "cta/newsletters/processed"
    assert out["message_ids"] == ["msg-0003", "msg-0004"]


def shortlist_raw(env, files, capsys):
    return run(["shortlist", "--run", str(env.run), "--index", str(env.idx), "--known", env.known(),
                "--triage", *files], capsys)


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


def write_stored(env, articles, added=None):
    env.articles_path.write_text(json.dumps({"schema": "cta.research.articles", "version": 1,
                                             "articles": articles}))
    if added is not None:
        (env.run / "newsletters" / "added.json").write_text(added)


def actions(env, capsys):
    write_messages(env, ["msg-0001"])
    return run(["actions", "--run", str(env.run), "--config", str(env.config)], capsys)


def assert_refused(env, capsys):
    code, out, err = actions(env, capsys)
    assert code == 2 and out == "" and json.loads(err)["error"] == "articles are not stored yet"


@pytest.mark.parametrize("added", [None, "not json", "[]", '{"ok": false}', '{"ok": "true"}'])
def test_actions_refuse_until_stored(env, capsys, added):
    write_stored(env, [{"title": "T"}], added)
    assert_refused(env, capsys)


@pytest.mark.parametrize("content", [None, "not json", "[]", '{"articles": "x"}'])
def test_actions_refuse_without_articles_file(env, capsys, content):
    if content is not None:
        env.articles_path.write_text(content)
    (env.run / "newsletters" / "added.json").write_text('{"ok": true}')
    assert_refused(env, capsys)


def test_actions_allow_with_no_articles(env, capsys):
    write_stored(env, [])
    code, out, _ = actions(env, capsys)
    assert code == 0 and json.loads(out)["message_ids"] == ["msg-0001"]


def test_actions_allow_once_stored(env, capsys):
    write_stored(env, [{"title": "T"}], '{"schema": "cta.research.added", "version": 1, "ok": true, "ids": [1]}')
    code, out, _ = actions(env, capsys)
    assert code == 0 and json.loads(out)["message_ids"] == ["msg-0001"]


def test_link_with_a_space_is_encoded():
    spaced, encoded = " https://example.com/my page?id=2 ", "https://example.com/my%20page?id=2"
    research = load_script("research_for_spaces", Path(__file__).resolve().parents[2] / "research" / "scripts"
                           / "research.py")
    assert newsletters.canonical_url(spaced) == research.canonical_url(spaced) == encoded
    assert newsletters.item_url(spaced) == encoded
    for url in (spaced, "https://mail.google.com/mail/u/0/#label/My Letters/abc"):
        assert newsletters.article_key(url, "A title") == research.article_key(url, "A title")
    assert research.check_url("url", spaced) == encoded


THREAD_URL = "https://mail.google.com/mail/u/0/#all/abc"
SENDER = "Example Letter <News@Example.com>"


def merge_mail(env, capsys, messages, urls=(THREAD_URL,)):
    """Merge one kept article per url, with `messages` as the run's messages.jsonl."""
    (env.run / "newsletters" / "messages.jsonl").write_text("".join(json.dumps(m) + "\n" for m in messages))
    short = [{"id": f"id{i:02d}", "url": u, "title": f"Title {i}", "source": "Src", "need": env.needs[0], "score": 9}
             for i, u in enumerate(urls)]
    (env.run / "newsletters" / "shortlist.json").write_text(json.dumps({"shortlist": short}))
    env.merge(capsys, [env.read(s["id"]) for s in short], [env.fit(s["id"]) for s in short])
    return env.articles()["articles"]


def message(**over):
    return {"message_id": "msg-0001", "thread_id": "abc", "from": SENDER, "subject": "  Jev, explained  ",
            "received": "", **over}


def test_mail_article_gets_sender_and_subject(env, capsys):
    [article] = merge_mail(env, capsys, [message()])
    assert (article["mail_from"], article["mail_subject"]) == ("news@example.com", "Jev, explained")


def test_two_articles_of_one_thread_both_get_the_mail_fields(env, capsys):
    articles = merge_mail(env, capsys, [message()], urls=(THREAD_URL, THREAD_URL))
    assert [a["mail_subject"] for a in articles] == ["Jev, explained"] * 2


def test_first_message_of_a_thread_wins(env, capsys):
    [article] = merge_mail(env, capsys, [message(), message(message_id="msg-0002", subject="Re: later")])
    assert article["mail_subject"] == "Jev, explained"


def test_mail_subject_is_cleaned_and_capped(env, capsys):
    [article] = merge_mail(env, capsys, [message(subject="a\x00b" + "c" * 600)])
    assert article["mail_subject"] == ("ab" + "c" * 600)[:500]


@pytest.mark.parametrize("messages", [
    [], [message(thread_id="other")], [message(thread_id=7)], [message(subject="   ")],
    [message(subject=None)], [message(subject=5)], [message(**{"from": ""})], [message(**{"from": ["x"]})],
    [message(subject=""), message(message_id="msg-0002")],
])
def test_no_mail_keys_without_both_values(env, capsys, messages):
    [article] = merge_mail(env, capsys, messages)
    assert "mail_from" not in article and "mail_subject" not in article


def test_other_links_keep_their_keys(env, capsys):
    [article] = merge_mail(env, capsys, [message()], urls=("https://example.com/p",))
    assert set(article) == {"title", "url", "repo_url", "source_type", "source", "score", "need_id", "need_text",
                            "project", "reason", "suggestions"}


@pytest.mark.parametrize("use, weight, score", [
    ("apply", "top", 10), ("apply", "high", 8), ("apply", "medium", 7),
    ("inform", "top", 8), ("inform", "high", 6), ("inform", "medium", 5),
    ("mention", "top", 3), ("mention", "high", 2), ("mention", "medium", 1)])
def test_topic_score_table(use, weight, score):
    assert newsletters.pair_score({"use": use}, {"kind": "topic", "weight": weight}) == score


@pytest.mark.parametrize("pair, need, score", [
    ({"use": "apply"}, {"kind": "topic"}, None),
    ({"use": "apply"}, {"kind": "topic", "weight": ["top"]}, None),
    ({}, {"kind": "topic", "weight": "top"}, None),
    ({"score": 0}, {"kind": "backlog"}, 0),
    ({"score": 10}, {"kind": "backlog"}, 10),
    ({"score": True}, {"kind": "backlog"}, None),
    ({"score": 10.5}, {"kind": "backlog"}, None),
    ({"score": -1}, {"kind": "backlog"}, None),
    ({"score": "9"}, {"kind": "backlog"}, None),
    ({"score": float("nan")}, {"kind": "backlog"}, None)])
def test_pair_score_edges(pair, need, score):
    assert newsletters.pair_score(pair, need) == score


def add_topic(env, weight="top"):
    env.needs.append({"id": "t1", "project": "", "kind": "topic", "text": "Testing: widgets", "weight": weight,
                      "path": str(env.evidence), "line": 1, "priority": 1})
    (env.idx / "needs.json").write_text(json.dumps({"needs": env.needs}))


def pairs(id_, *rows):
    return {"id": id_, "needs": list(rows), "reason": "r"}


def test_topic_apply_on_top_is_shortlisted_with_ten(env, capsys):
    add_topic(env)
    [item] = env.shortlist([pairs("id00", {"need_id": "t1", "use": "apply"})], capsys)
    assert (item["need"]["id"], item["score"]) == ("t1", 10)


@pytest.mark.parametrize("pair", [{"score": 10}, {"use": "great"}, {"use": ["apply"]}])
def test_topic_ignores_a_number_and_an_unknown_use(env, capsys, pair):
    add_topic(env)
    assert env.shortlist([pairs("id00", {"need_id": "t1", **pair})], capsys) == []


def test_project_need_ignores_a_use(env, capsys):
    short = env.shortlist([pairs("id00", {"need_id": "n1", "use": "apply"}),
                           pairs("id01", {"need_id": "n1", "use": "mention", "score": 9})], capsys)
    assert [(s["id"], s["score"]) for s in short] == [("id01", 9)]


def test_bad_topic_pair_leaves_the_other_needs(env, capsys):
    add_topic(env)
    [item] = env.shortlist([pairs("id00", {"need_id": "t1", "use": "great", "score": 10},
                                  {"need_id": "n2", "score": 8})], capsys)
    assert item["need"]["id"] == "n2"


def test_tie_prefers_planned_work_then_topic_then_question():
    # Priority and id point the other way, so only the kind can give this order.
    needs = [{"id": "a", "kind": "question", "priority": 1}, {"id": "b", "kind": "topic", "priority": 2},
             {"id": "c", "kind": "focus", "priority": 3}, {"id": "d", "kind": "backlog", "priority": 4}]
    assert [n["id"] for n in sorted(needs, key=lambda n: newsletters.need_rank(8, n))] == ["c", "d", "b", "a"]
    assert newsletters.need_rank(9, needs[0]) < newsletters.need_rank(8, needs[3])


def mixed_shortlist(env, capsys, rows, known=(), sources=None):
    """`rows` are (source_type, score, need_id); ids are id00 onward. `sources` names each row's source, one
    name for all by default. Returns the saved shortlist file."""
    env.candidates(len(rows))
    path = env.run / "newsletters" / "candidates.json"
    cands = json.loads(path.read_text())["candidates"]
    for n, (cand, (kind, _, _)) in enumerate(zip(cands, rows)):
        cand["source_type"] = kind
        cand["source"] = sources[n] if sources else "Src"
    path.write_text(json.dumps({"candidates": cands}))
    triage = env.triage([sc(f"id{i:02d}", score, need) for i, (_, score, need) in enumerate(rows)])
    run_ok(["shortlist", "--run", str(env.run), "--index", str(env.idx), "--known", env.known(known),
            "--triage", triage], capsys)
    return json.loads((env.run / "newsletters" / "shortlist.json").read_text())


def test_limit_keeps_the_ten_best_items_of_a_source(env, capsys):
    rows = [("feed", 9, "n1")] * 12
    rows[3] = rows[7] = ("feed", 7, "n1")
    saved = mixed_shortlist(env, capsys, rows)
    assert len(saved["shortlist"]) == 10 and sorted(saved["waiting"]) == ["id03", "id07"]


def test_limit_breaks_a_tie_by_need_then_id(env, capsys):
    env.needs[0]["kind"] = "question"
    (env.idx / "needs.json").write_text(json.dumps({"needs": env.needs}))
    saved = mixed_shortlist(env, capsys, [("feed", 9, "n1")] + [("feed", 9, "n2")] * 11)
    assert sorted(saved["waiting"]) == ["id00", "id11"]


def test_newsletter_items_are_never_left_waiting(env, capsys):
    saved = mixed_shortlist(env, capsys, [("newsletter", 7, "n1")] * 12)
    assert len(saved["shortlist"]) == 12 and saved["waiting"] == []


def test_one_source_takes_no_place_from_another(env, capsys):
    rows = [("newsletter", 9, "n1")] * 11 + [("feed", 9, "n1")] * 11 + [("feed", 7, "n1")] * 10 + [("post", 7, "n1")]
    sources = ["Mail"] * 11 + ["Busy"] * 11 + ["Quiet"] * 10 + ["Ada"]
    saved = mixed_shortlist(env, capsys, rows, sources=sources)
    assert len(saved["shortlist"]) == 32 and saved["waiting"] == ["id21"]


def test_a_full_run_shares_its_50_places_between_the_sources(env, capsys):
    # Six feeds of ten and one person with one low post: the feeds score higher, and the person keeps a place.
    rows = [("feed", 9, "n1")] * 60 + [("post", 7, "n1")]
    sources = [f"Feed {i // 10}" for i in range(60)] + ["Ada"]
    saved = mixed_shortlist(env, capsys, rows, sources=sources)
    counts = {}
    for item in saved["shortlist"]:
        counts[item["source"]] = counts.get(item["source"], 0) + 1
    assert len(saved["shortlist"]) == 50 and len(saved["waiting"]) == 11
    assert counts["Ada"] == 1 and sorted(counts[f"Feed {i}"] for i in range(6)) == [8, 8, 8, 8, 8, 9]


def test_newsletter_items_count_toward_the_50(env, capsys):
    rows = [("newsletter", 7, "n1")] * 45 + [("feed", 9, "n1")] * 8
    saved = mixed_shortlist(env, capsys, rows)
    assert len(saved["shortlist"]) == 50 and sorted(saved["waiting"]) == ["id50", "id51", "id52"]


def test_newsletter_items_past_the_50_still_go_on(env, capsys):
    saved = mixed_shortlist(env, capsys, [("newsletter", 7, "n1")] * 51 + [("feed", 9, "n1")])
    assert len(saved["shortlist"]) == 51 and saved["waiting"] == ["id51"]


def test_a_feed_and_a_person_with_one_name_are_two_sources(env, capsys):
    saved = mixed_shortlist(env, capsys, [("feed", 9, "n1")] * 10 + [("post", 7, "n1")] * 10)
    assert len(saved["shortlist"]) == 20 and saved["waiting"] == []


def test_article_in_a_feed_and_a_newsletter_is_never_left_waiting(env, capsys):
    def row(id_, kind, day):
        return {"id": id_, "url": f"https://example.com/{id_}", "title": id_, "blurb": "b", "source": "Src",
                "source_type": kind, "received": f"2030-01-{day:02d}T06:00:00+00:00"}

    rows = [row(f"id{i:02d}", "feed", 1) for i in range(10)] + [row("dup", "feed", 1), row("dup", "newsletter", 2)]
    newsletters.write_json_lines(env.run / "newsletters" / "items.jsonl", rows)
    run_ok(["dedupe", "--run", str(env.run), "--config", str(env.config)], capsys)
    triage = env.triage([sc(f"id{i:02d}", 9, "n1") for i in range(10)] + [sc("dup", 7, "n1")])
    run_ok(["shortlist", "--run", str(env.run), "--index", str(env.idx), "--known", env.known(),
            "--triage", triage], capsys)
    saved = json.loads((env.run / "newsletters" / "shortlist.json").read_text())
    assert "dup" in {s["id"] for s in saved["shortlist"]}
    assert len(saved["shortlist"]) == 11 and saved["waiting"] == []


def test_known_articles_take_no_place(env, capsys):
    saved = mixed_shortlist(env, capsys, [("feed", 9, "n1")] * 11, known=["https://example.com/p0"])
    assert len(saved["shortlist"]) == 10 and saved["waiting"] == []


@pytest.mark.parametrize("extra, count", [
    ({"adds": "new"}, 1), ({"adds": "better"}, 1), ({"adds": "same"}, 0), ({}, 0), ({"adds": ["new"]}, 0),
    ({"adds": "new", "keep": False}, 0)])
def test_topic_fit_needs_adds(env, capsys, extra, count):
    add_topic(env)
    env.shortlist([pairs("id00", {"need_id": "t1", "use": "apply"})], capsys)
    assert len(env.merge(capsys, [env.read("id00")], [env.fit("id00", **extra)])["items"]) == count


@pytest.mark.parametrize("extra", [{}, {"adds": "same"}, {"adds": ["x"]}])
def test_project_fit_ignores_adds(env, capsys, extra):
    make_short(env, capsys)
    assert len(env.merge(capsys, [env.read("id00")], [env.fit("id00", **extra)])["items"]) == 1


def test_index_errors_reach_the_envelope(env, capsys):
    env.candidates(2)
    bad = env.reply("triage-bad.json", "not json {")
    shortlist_raw(env, [bad, env.triage([sc("id00", 9, "n1")])], capsys)
    (env.idx / "needs.json").write_text(json.dumps(
        {"needs": env.needs, "errors": ["principles: bad\x00 row", 7, "y" * 400]}))
    doc = env.merge(capsys, [env.read("id00")], [env.fit("id00"), env.reply("fit-id01.json", "bad")])
    assert doc["errors"] == ["triage reply triage-bad: reply is not JSON", "principles: bad row", "y" * 300,
                             "fit reply fit-id01: reply is not JSON"]


@pytest.mark.parametrize("errors", ["oops", 5, {"a": "b"}])
def test_index_errors_that_are_not_a_list_are_ignored(env, capsys, errors):
    make_short(env, capsys)
    (env.idx / "needs.json").write_text(json.dumps({"needs": env.needs, "errors": errors}))
    assert env.merge(capsys, [env.read("id00")], [env.fit("id00")])["errors"] == []


def test_topic_removed_after_shortlist_drops_the_item(env, capsys):
    add_topic(env)
    env.shortlist([pairs("id00", {"need_id": "t1", "use": "apply"})], capsys)
    env.needs.pop()
    (env.idx / "needs.json").write_text(json.dumps({"needs": env.needs}))
    assert env.merge(capsys, [env.read("id00")], [env.fit("id00", adds="new")])["items"] == []


# --- suggested rules -----------------------------------------------------------------------------------------

GOOD = "Water the seed trays from below to keep the stems dry."
OTHER = "Label every pot with the sowing date before it goes outside."
EXISTING = "Test the soil once each spring before adding feed."
UNREAD_RULES = "rules: the known rules could not be read"
PRINCIPLES = """# Gardening

## Rules

- **W1. Test the soil once each spring** before adding feed. *(yours, 2030-01-01)*
- **W2. Mulch the beds** after the first frost.
"""


def rule(**over):
    return {"action": "add", "file": "gardening", "id": None, "text": GOOD, **over}


class Rules:
    """One topic need with its principles file, and a known-rules file."""

    def __init__(self, env, capsys, n=1, content=PRINCIPLES, stem="gardening"):
        self.env, self.capsys = env, capsys
        self.folder = env.tmp / "principles"
        self.folder.mkdir()
        self.file = self.folder / f"{stem}.md"
        if content is not None:
            self.file.write_bytes(content if isinstance(content, bytes) else content.encode())
        env.config.write_text(env.config.read_text() + f'[principles]\ndir = "{self.folder.as_posix()}"\n')
        env.needs.append({"id": f"topic:{stem}:1", "project": "", "kind": "topic", "text": "Gardening: soil",
                          "weight": "top", "path": str(self.file), "line": 1, "priority": 1})
        (env.idx / "needs.json").write_text(json.dumps({"needs": env.needs}))
        self.ids = [f"id{i:02d}" for i in range(n)]
        env.shortlist([pairs(i, {"need_id": f"topic:{stem}:1", "use": "apply"}) for i in self.ids], capsys)

    def known(self, *texts, content=None):
        path = self.env.tmp / "rules.json"
        rows = [{"action": "add", "file": "other", "rule_id": None, "text": t, "status": "declined"}
                for t in texts]
        path.write_text(content if content is not None else json.dumps(
            {"schema": "cta.research.rules", "version": 1, "ok": True, "rules": rows}))
        return str(path)

    def merge(self, *rules, known=None, options=True, **fit):
        """One fit reply per rule. Returns (the printed result, the stored articles, the envelope)."""
        env = self.env
        out = env.tmp / "newsletters.json"
        fits = [env.fit(i, **{"adds": "new", "rule": r, **fit}) for i, r in zip(self.ids, rules)]
        argv = ["merge", *env.common(), "--out", str(out), "--articles", str(env.articles_path)]
        if options:
            argv += ["--rules", known or self.known()]
        for i in self.ids:
            argv += ["--read", env.read(i)]
        for f in fits:
            argv += ["--fit", f]
        printed = run_ok(argv, self.capsys)
        return printed, env.articles()["articles"], json.loads(out.read_text())


def assert_dropped(result, errors=()):
    printed, articles, envelope = result
    assert len(articles) == 1 and len(envelope["items"]) == 1
    assert "rule" not in articles[0]
    assert printed["rules_dropped"] == 1
    assert envelope["errors"] == list(errors)


def test_merge_keeps_a_suggested_add(env, capsys):
    printed, [article], envelope = Rules(env, capsys).merge(rule())
    assert article["rule"] == {"action": "add", "file": "gardening", "id": None, "text": GOOD}
    assert printed == {"out": str(env.tmp / "newsletters.json"), "rules_dropped": 0}
    assert "rule" not in envelope["items"][0]


def test_merge_keeps_a_suggested_change(env, capsys):
    change = rule(action="change", id="W2")
    printed, [article], _ = Rules(env, capsys).merge(change)
    assert article["rule"] == change and printed["rules_dropped"] == 0


@pytest.mark.parametrize("extra", [{}, {"rule": None}])
def test_merge_counts_no_suggestion_when_there_is_none(env, capsys, extra):
    printed, [article], _ = Rules(env, capsys).merge(None, **extra)
    assert "rule" not in article and printed["rules_dropped"] == 0


def test_merge_takes_only_the_four_keys(env, capsys):
    _, [article], _ = Rules(env, capsys).merge(rule(status="accepted", note="x"))
    assert set(article["rule"]) == {"action", "file", "id", "text"}


@pytest.mark.parametrize("bad", [
    "text", 5, [], {}, rule(action="remove"), rule(action=None), rule(file="other"), rule(file="Gardening"),
    rule(file="../principles/gardening"), rule(file=["gardening"]), rule(text=None), rule(text="Too short."),
    rule(text="Water the seed trays\u200b from below to keep the stems dry."),
    rule(text="Read https://example.com/soil before adding any feed."), rule(id="W1"),
    rule(action="change", id=None), rule(action="change", id="W9"), rule(action="change", id=["W1"]),
    rule(text=EXISTING), rule(text="MULCH THE BEDS, after the first frost!")])
def test_merge_drops_a_bad_suggestion_and_keeps_the_article(env, capsys, bad):
    assert_dropped(Rules(env, capsys).merge(bad))


def test_merge_drops_a_change_of_an_id_that_is_there_twice(env, capsys):
    content = PRINCIPLES + "- **W2. Turn the compost** every month.\n"
    assert_dropped(Rules(env, capsys, content=content).merge(rule(action="change", id="W2")))


def test_merge_drops_a_rule_that_is_known_already(env, capsys):
    rules = Rules(env, capsys)
    assert_dropped(rules.merge(rule(), known=rules.known(GOOD.upper().replace(" ", "  "))))


def test_merge_keeps_one_of_two_equal_suggestions(env, capsys):
    same = GOOD[:-1].upper() + "!"
    printed, articles, _ = Rules(env, capsys, n=3).merge(rule(), rule(text=same), rule(text=OTHER))
    assert [a.get("rule", {}).get("text") for a in articles] == [GOOD, None, OTHER]
    assert printed["rules_dropped"] == 1


def test_merge_counts_only_suggestions_on_kept_articles(env, capsys):
    printed, articles, _ = Rules(env, capsys).merge(rule(file="other"), keep=False)
    assert articles == [] and printed["rules_dropped"] == 0


def test_merge_drops_a_suggestion_for_a_need_that_is_no_topic(env, capsys):
    Rules(env, capsys)
    make_short(env, capsys)
    out = env.tmp / "newsletters.json"
    printed = run_ok(["merge", *env.common(), "--out", str(out), "--articles", str(env.articles_path),
                      "--read", env.read("id00"), "--fit", env.fit("id00", rule=rule())], capsys)
    assert printed["rules_dropped"] == 1 and "rule" not in env.articles()["articles"][0]


@pytest.mark.parametrize("content", [
    None, b"## Rules\n\n- **W1. \xff**\n", PRINCIPLES + "x" * (64 * 1024)],
    ids=["missing", "not utf-8", "too big"])
def test_merge_drops_a_suggestion_for_an_unreadable_file(env, capsys, content):
    assert_dropped(Rules(env, capsys, content=content).merge(rule()))


def test_merge_refuses_the_readme(env, capsys):
    assert_dropped(Rules(env, capsys, stem="readme").merge(rule(file="readme")))


@pytest.mark.parametrize("target", ["outside", "sub", "forbidden"])
def test_merge_refuses_a_file_that_links_out_of_the_folder(env, capsys, _forbidden, target):
    rules = Rules(env, capsys, content=None)
    (rules.folder / "sub").mkdir()
    folders = {"outside": env.tmp, "sub": rules.folder / "sub", "forbidden": _forbidden}
    (folders[target] / "gardening.md").write_text(PRINCIPLES)
    rules.file.symlink_to(folders[target] / "gardening.md")
    assert_dropped(rules.merge(rule()))


def test_merge_drops_suggestions_without_a_principles_setting(env, capsys):
    rules = Rules(env, capsys)
    env.config.write_text(env.config.read_text().split("[principles]")[0])
    assert_dropped(rules.merge(rule()))


def test_merge_without_rules_drops_suggestions_and_says_nothing(env, capsys):
    assert_dropped(Rules(env, capsys).merge(rule(), options=False))


@pytest.mark.parametrize("content", [
    "not json", "[]", '{"schema": "other", "version": 1, "ok": true, "rules": []}',
    '{"schema": "cta.research.rules", "version": 2, "ok": true, "rules": []}',
    '{"schema": "cta.research.rules", "version": 1, "ok": false, "rules": []}',
    '{"schema": "cta.research.rules", "version": 1, "ok": true}',
    '{"schema": "cta.research.rules", "version": 1, "ok": true, "rules": [1]}',
    '{"schema": "cta.research.rules", "version": 1, "ok": true, "rules": [{"text": 1}]}'])
def test_merge_with_a_bad_rules_file_adds_one_error(env, capsys, content):
    rules = Rules(env, capsys)
    assert_dropped(rules.merge(rule(), known=rules.known(content=content)), errors=[UNREAD_RULES])


def test_merge_with_a_missing_rules_file_adds_one_error(env, capsys):
    assert_dropped(Rules(env, capsys).merge(rule(), known=str(env.tmp / "gone.json")), errors=[UNREAD_RULES])
