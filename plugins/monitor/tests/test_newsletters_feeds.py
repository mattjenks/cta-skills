"""Feed reading. No test reaches the network: `fetch_feed`, or the opener below it, is always replaced."""
import email.message
import io
import json
import threading
import urllib.request
import urllib.response
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path

import pytest

import newsletters

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "newsletters"
NOW = "2026-12-25T06:00:00+00:00"
ONE = "https://example.com/feed.xml"
TWO = "https://example.org/feed.xml"


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    def refuse(*_args, **_kwargs):
        raise AssertionError("a test reached the network")

    monkeypatch.setattr(urllib.request.HTTPSHandler, "https_open", refuse)
    monkeypatch.setattr(urllib.request.HTTPHandler, "http_open", refuse)


def run(argv, capsys):
    code = newsletters.main(argv)
    cap = capsys.readouterr()
    return code, cap.out, cap.err


def write_config(tmp_path, body):
    path = tmp_path / "config.toml"
    path.write_text("[monitor.newsletters]\n" + body)
    return path


def two_feeds(tmp_path):
    return write_config(tmp_path, f'feeds = [{{name = "Example Weekly", url = "{ONE}"}},'
                                  f' {{name = "Example Journal", url = "{TWO}"}}]\n')


def serve(monkeypatch, replies):
    """`replies` maps a feed url to bytes, an exception to raise, or a callable."""
    calls = []

    def fake(url):
        calls.append(url)
        reply = replies[url]
        if isinstance(reply, Exception):
            raise reply
        return reply() if callable(reply) else reply

    monkeypatch.setattr(newsletters, "fetch_feed", fake)
    return calls


def rss(*entries):
    items = "".join(
        f"<item><title>{title}</title><link>{link}</link>"
        + (f"<pubDate>{date}</pubDate>" if date is not None else "") + "</item>"
        for title, link, date in entries)
    return f'<?xml version="1.0"?><rss version="2.0"><channel>{items}</channel></rss>'.encode()


def at(days=0, hours=0, seconds=0):
    when = datetime.fromisoformat(NOW) - timedelta(days=days, hours=hours, seconds=seconds)
    return format_datetime(when)


def good(name="good", host="example.org"):
    return rss((f"A {name} entry", f"https://{host}/{name}", at(days=1)))


def collect(tmp_path, capsys, config=None, known=()):
    known_path = tmp_path / "known.json"
    known_path.write_text(json.dumps({"schema": "cta.research.known", "version": 1, "ok": True,
                                      "keys": list(known)}))
    code, out, err = run(["feeds", "--run", str(tmp_path / "run"), "--known", str(known_path),
                          "--config", str(config or two_feeds(tmp_path)), "--now", NOW], capsys)
    assert code == 0, err
    return json.loads(out)


def rows(tmp_path):
    return newsletters.read_json_lines(tmp_path / "run" / "newsletters" / "items.jsonl")


def errors(tmp_path):
    return json.loads((tmp_path / "run" / "newsletters" / "feeds.json").read_text())["errors"]


def titles(tmp_path):
    return sorted(r["title"] for r in rows(tmp_path))


# config


def test_feeds_only_is_enabled(tmp_path):
    got = newsletters.load_settings(two_feeds(tmp_path))
    assert got["enabled"] is True and got["senders"] == []
    assert got["feeds"] == [{"name": "Example Weekly", "url": ONE}, {"name": "Example Journal", "url": TWO}]


def test_senders_only_has_no_feeds(tmp_path):
    got = newsletters.load_settings(write_config(tmp_path, 'senders = ["a@example.com"]\n'))
    assert got["enabled"] is True and got["feeds"] == []


@pytest.mark.parametrize("body", ["", "feeds = []\n"])
def test_no_senders_key_and_no_feeds_is_disabled(tmp_path, body):
    assert newsletters.load_settings(write_config(tmp_path, body)) == {"enabled": False}


def test_empty_senders_and_no_feeds_is_an_error(tmp_path):
    with pytest.raises(newsletters.MonitorError, match="senders is empty"):
        newsletters.load_settings(write_config(tmp_path, "senders = []\n"))


@pytest.mark.parametrize("body", [
    f'feeds = [{{url = "{ONE}"}}]\n',
    f'feeds = [{{name = "  ", url = "{ONE}"}}]\n',
    'feeds = [{name = "A"}]\n',
    'feeds = [{name = "A", url = "http://example.com/feed.xml"}]\n',
    f'feeds = [{{name = "A", url = "{ONE}"}}, {{name = "A", url = "{TWO}"}}]\n',
    f'feeds = ["{ONE}"]\n',
    f'feeds = "{ONE}"\n',
])
def test_bad_feeds_exit_2(tmp_path, capsys, body):
    code, _, err = run(["config", "--config", str(write_config(tmp_path, body))], capsys)
    assert code == 2
    assert "feed" in json.loads(err)["error"]


def test_query_with_no_senders_exits_2(tmp_path, capsys):
    code, _, err = run(["query", "--config", str(two_feeds(tmp_path))], capsys)
    assert code == 2
    assert "senders" in json.loads(err)["error"]


# parsing


def test_rss_parses_title_link_and_date():
    entries, undated = newsletters.parse_feed((FIXTURES / "feed-rss.xml").read_bytes(), ONE)
    assert undated == 0
    assert entries == [
        {"title": "Agent memory in practice", "url": "https://example.com/agent-memory",
         "when": datetime(2026, 12, 21, 8, tzinfo=timezone.utc)},
        {"title": "A short course on evals", "url": "https://example.com/evals-course",
         "when": datetime(2026, 12, 20, 8, tzinfo=timezone.utc)}]


def test_atom_parses_title_link_and_date():
    entries, undated = newsletters.parse_feed((FIXTURES / "feed-atom.xml").read_bytes(), TWO)
    assert undated == 0
    assert entries == [
        {"title": "Tool routing notes", "url": "https://example.org/tool-routing",
         "when": datetime(2026, 12, 22, 9, 30, tzinfo=timezone.utc)},
        {"title": "Context windows", "url": "https://example.org/context-windows",
         "when": datetime(2026, 12, 19, 11, tzinfo=timezone.utc)}]


def test_atom_never_takes_the_self_link():
    raw = (b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>T</title>'
           b'<link rel="self" href="https://example.org/self"/>'
           b'<published>2026-12-22T09:30:00</published></entry></feed>')
    assert newsletters.parse_feed(raw, TWO) == ([], 0)


def test_http_link_on_the_feed_host_becomes_https_and_others_are_dropped():
    raw = rss(("Own", "http://example.com/own", at()), ("Other", "http://example.org/other", at()),
              ("Relative", "/relative", at()))
    entries, _ = newsletters.parse_feed(raw, ONE)
    assert [e["url"] for e in entries] == ["https://example.com/own"]


def test_title_is_cleaned_capped_and_required():
    raw = rss(("x" * 400, "https://example.com/long", at()), ("   ", "https://example.com/blank", at()),
              ("&#x200B;", "https://example.com/hidden", at()))
    entries, _ = newsletters.parse_feed(raw, ONE)
    assert [e["title"] for e in entries] == ["x" * 300]


@pytest.mark.parametrize("link", [
    "https://example.com/" + "a" * 2000,
    "https://example.com/a&#x200B;b",
    "https://[bad/x",
    "https://mail.google.com/mail/u/0/#all/abc",
])
def test_bad_link_is_dropped_and_the_rest_are_kept(link):
    raw = rss(("Bad", link, at()), ("Good", "https://example.com/good", at()))
    entries, undated = newsletters.parse_feed(raw, ONE)
    assert [e["title"] for e in entries] == ["Good"] and undated == 0


@pytest.mark.parametrize("date", ["soon", "9999-12-31T23:59:59-14:00", "Fri, 31 Dec 9999 23:59:59 -1400"])
def test_date_that_cannot_be_read_counts_as_undated(date):
    raw = rss(("Bad", "https://example.com/bad", date))
    assert newsletters.parse_feed(raw, ONE) == ([], 1)
    atom = (f'<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>T</title>'
            f'<link href="https://example.org/t"/><updated>{date}</updated></entry></feed>').encode()
    assert newsletters.parse_feed(atom, TWO) == ([], 1)


def test_date_with_no_zone_is_utc():
    atom = (b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>T</title>'
            b'<link href="https://example.org/t"/><updated>2026-12-22T09:30:00</updated></entry></feed>')
    entries, undated = newsletters.parse_feed(atom, TWO)
    assert undated == 0
    assert entries[0]["when"] == datetime(2026, 12, 22, 9, 30, tzinfo=timezone.utc)


# the feeds command


def test_rows_have_the_item_shape(tmp_path, capsys, monkeypatch):
    serve(monkeypatch, {ONE: (FIXTURES / "feed-rss.xml").read_bytes(), TWO: rss()})
    assert collect(tmp_path, capsys) == {"feeds": 2, "items": 2}
    assert rows(tmp_path)[0] == {
        "id": newsletters.listed_items({"items": [{"title": "t", "url": "https://example.com/agent-memory"}]},
                                       "example.com")[0]["id"],
        "url": "https://example.com/agent-memory", "title": "Agent memory in practice", "blurb": "",
        "source": "Example Weekly", "kind": "teaser", "source_type": "feed",
        "received": "2026-12-21T08:00:00+00:00"}
    assert errors(tmp_path) == []


def test_window(tmp_path, capsys, monkeypatch):
    serve(monkeypatch, {ONE: rss(("Edge", "https://example.com/edge", at(days=30)),
                                 ("Old", "https://example.com/old", at(days=30, seconds=1)),
                                 ("Soon", "https://example.com/soon", at(hours=-24)),
                                 ("Future", "https://example.com/future", at(hours=-24, seconds=-1))),
                        TWO: rss()})
    collect(tmp_path, capsys)
    assert titles(tmp_path) == ["Edge", "Soon"]


def test_cap_keeps_the_newest_10_of_each_feed(tmp_path, capsys, monkeypatch):
    busy = [(f"a{n:02d}", f"https://example.com/a{n}", at(hours=n)) for n in range(15)]
    quiet = [(f"b{n:02d}", f"https://example.com/b{n}", at(days=5, hours=n)) for n in range(11)]
    serve(monkeypatch, {ONE: rss(*busy), TWO: rss(*quiet)})
    assert collect(tmp_path, capsys)["items"] == 20
    assert titles(tmp_path) == [f"a{n:02d}" for n in range(10)] + [f"b{n:02d}" for n in range(10)]


def test_known_and_done_entries_are_left_out(tmp_path, capsys, monkeypatch):
    newsletters.seen_path().parent.mkdir(parents=True)
    newsletters.seen_path().write_text(json.dumps({"version": 1, "items": {
        "https://example.com/done": {"date": "2026-12-20", "tries": 1, "done": True},
        "https://example.com/retry": {"date": "2026-12-20", "tries": 1, "done": False}}}))
    serve(monkeypatch, {ONE: rss(*[(n, f"https://example.com/{n}", at()) for n in ("known", "done", "retry")]),
                        TWO: rss()})
    collect(tmp_path, capsys, known=["https://example.com/known"])
    assert titles(tmp_path) == ["retry"]


def test_seen_path_and_missing_file():
    assert newsletters.seen_path() == newsletters.monitor_newsletters_dir() / "seen.json"
    assert newsletters.load_seen() == {}


@pytest.mark.parametrize("text", ["{", "[]", '{"version": 2, "items": {}}', '{"version": 1, "items": []}',
                                  '{"version": 1, "items": {"k": 3}}'])
def test_corrupt_seen_file_reads_no_feed(tmp_path, capsys, monkeypatch, text):
    newsletters.seen_path().parent.mkdir(parents=True)
    newsletters.seen_path().write_text(text)
    calls = serve(monkeypatch, {})
    assert collect(tmp_path, capsys)["items"] == 0
    assert calls == [] and len(errors(tmp_path)) == 1
    assert newsletters.seen_path().read_text() == text


def dtd(encoding):
    text = (f'<?xml version="1.0" encoding="{encoding}"?><!DOCTYPE rss [<!ENTITY a "b">]>'
            '<rss version="2.0"><channel/></rss>')
    return text.encode(encoding)


@pytest.mark.parametrize("reply", [
    OSError("secret text"),
    urllib.request.HTTPError(ONE, 500, "secret text", None, None),
    b"<rss><channel>",
    b"<!DOCTYPE html><html><body><p>secret text<br></body></html>",
    b'<html xmlns="http://www.w3.org/1999/xhtml"><body>secret text</body></html>',
    b'<?xml version="1.0" encoding="no-such-code"?><rss><channel/></rss>',
    dtd("utf-8"),
    dtd("utf-16"),
], ids=["network", "status", "bad-xml", "html", "xhtml", "encoding", "dtd-utf8", "dtd-utf16"])
def test_one_failed_feed_does_not_stop_the_other(tmp_path, capsys, monkeypatch, reply):
    serve(monkeypatch, {ONE: reply, TWO: good()})
    assert collect(tmp_path, capsys)["items"] == 1
    assert errors(tmp_path) == ["Example Weekly: feed could not be read"]


def test_slow_feed_is_cut_off(tmp_path, capsys, monkeypatch):
    assert newsletters.FEED_TOTAL_SECONDS == 30
    release = threading.Event()
    monkeypatch.setattr(newsletters, "FEED_TOTAL_SECONDS", 0.05)

    def slow():  # a valid feed, late: only the limit can keep it out
        release.wait(2)
        return good("slow", "example.com")

    serve(monkeypatch, {ONE: slow, TWO: good()})
    try:
        assert collect(tmp_path, capsys)["items"] == 1
        assert errors(tmp_path) == ["Example Weekly: feed could not be read"]
    finally:
        release.set()


def test_feed_with_no_dates_is_a_problem(tmp_path, capsys, monkeypatch):
    serve(monkeypatch, {ONE: rss(("A", "https://example.com/a", None), ("B", "https://example.com/b", None)),
                        TWO: good()})
    assert collect(tmp_path, capsys)["items"] == 1
    assert errors(tmp_path) == ["Example Weekly: no entry has a date"]


def test_running_twice_leaves_one_row_per_entry_and_keeps_mail_rows(tmp_path, capsys, monkeypatch):
    out = newsletters.run_dir(str(tmp_path / "run"))
    mail = {"id": "abc", "url": "https://example.com/mail", "title": "From mail", "message_id": "message1"}
    newsletters.write_json_lines(out / "items.jsonl", [mail])
    serve(monkeypatch, {ONE: good("one", "example.com"), TWO: good("one", "example.com")})
    collect(tmp_path, capsys)
    collect(tmp_path, capsys)
    assert titles(tmp_path) == ["A one entry", "From mail"]


# fetch_feed, with the opener below it replaced


class Reply(urllib.response.addinfourl):
    def __init__(self, body, url, code=200, location=None):
        headers = email.message.Message()
        if location:
            headers["Location"] = location
        super().__init__(io.BytesIO(body), headers, url, code)
        self.msg = "reply"


def answer(monkeypatch, *replies):
    requests, queue = [], list(replies)

    def https_open(_handler, request):
        requests.append(request)
        return queue.pop(0)

    monkeypatch.setattr(urllib.request.HTTPSHandler, "https_open", https_open)
    return requests


def test_fetch_feed_returns_the_body(monkeypatch):
    requests = answer(monkeypatch, Reply(b"<rss/>", ONE))
    assert newsletters.fetch_feed(ONE) == b"<rss/>"
    assert requests[0].get_header("User-agent") == "cta-monitor" and requests[0].timeout == 20


@pytest.mark.parametrize("url", ["http://example.com/feed.xml", "file:///etc/hosts",
                                 "https://user@example.com/feed.xml"])
def test_fetch_feed_refuses_a_non_https_url(monkeypatch, url):
    requests = answer(monkeypatch)
    with pytest.raises(ValueError):
        newsletters.fetch_feed(url)
    assert requests == []


@pytest.mark.parametrize("target", ["http://example.com/feed.xml", "ftp://example.com/feed.xml",
                                    "https://example.com:8443/feed.xml"])
def test_fetch_feed_refuses_a_bad_redirect_before_following_it(monkeypatch, target):
    requests = answer(monkeypatch, Reply(b"", ONE, 302, target))
    with pytest.raises(ValueError):
        newsletters.fetch_feed(ONE)
    assert len(requests) == 1


def test_fetch_feed_follows_an_https_redirect(monkeypatch):
    requests = answer(monkeypatch, Reply(b"", ONE, 302, TWO), Reply(b"<rss/>", TWO))
    assert newsletters.fetch_feed(ONE) == b"<rss/>"
    assert len(requests) == 2


@pytest.mark.parametrize("reply", [Reply(b"x" * (5 * 1024 * 1024 + 1), ONE), Reply(b"<rss/>", ONE, 203)],
                         ids=["over-5-MB", "not-200"])
def test_fetch_feed_refuses_a_big_body_and_a_non_200(monkeypatch, reply):
    answer(monkeypatch, reply)
    with pytest.raises(ValueError):
        newsletters.fetch_feed(ONE)


# from the feed to the research database and seen.json


MAIL_SENDER = "Example Letter <letter@example.net>"


class Pipe:
    """One run with one feed and one mail sender; each method is one script command of the skill."""

    def __init__(self, tmp_path, capsys, monkeypatch):
        self.tmp, self.capsys, self.monkeypatch = tmp_path, capsys, monkeypatch
        self.out = newsletters.run_dir(str(tmp_path / "run"))
        kb, self.idx = tmp_path / "kb", tmp_path / "idx"
        (kb / "projects" / "alpha").mkdir(parents=True)
        self.idx.mkdir()
        self.evidence = kb / "projects" / "alpha" / "README.md"
        self.evidence.write_text("alpha\n")
        (self.idx / "needs.json").write_text(json.dumps({"needs": [
            {"id": "n1", "project": "alpha", "kind": "backlog", "text": "Need 1",
             "path": str(self.evidence), "line": 1, "priority": 1}]}))
        self.config = tmp_path / "config.toml"
        self.config.write_text(f'kb = "{kb}"\n[monitor.newsletters]\nsenders = ["letter@example.net"]\n'
                               f'feeds = [{{name = "Example Weekly", url = "{ONE}"}}]\n')

    def ok(self, *argv):
        code, out, err = run(list(argv), self.capsys)
        assert code == 0, err
        return json.loads(out)

    def write(self, name, doc):
        path = self.tmp / name
        path.write_text(doc if isinstance(doc, str) else json.dumps(doc))
        return str(path)

    def feeds(self, *names, reply=None):
        entries = [(f"Title {n}", f"https://example.com/{n}", at(days=1)) for n in names]
        serve(self.monkeypatch, {ONE: reply if reply is not None else rss(*entries)})
        known = self.write("known.json", {"schema": "cta.research.known", "version": 1, "ok": True, "keys": []})
        return self.ok("feeds", "--run", str(self.tmp / "run"), "--known", known, "--config", str(self.config),
                       "--now", NOW)

    def mail(self, title, url):
        meta = self.write("meta.json", {"message_id": "msg-0001", "thread_id": "thr-0001", "from": MAIL_SENDER,
                                        "subject": "Issue", "received": "2026-12-18T06:00:00Z"})
        items = self.write("items.json", {"items": [{"title": title, "url": url, "summary": "Mail text.",
                                                     "kind": "full"}]})
        self.ok("extract", "--run", str(self.tmp / "run"), "--meta", meta, "--items", items,
                "--config", str(self.config))

    def dedupe(self):
        self.ok("dedupe", "--run", str(self.tmp / "run"), "--config", str(self.config))
        return self.candidates()

    def candidates(self):
        return json.loads((self.out / "candidates.json").read_text())["candidates"]

    def ids(self):
        return {c["title"].removeprefix("Title "): c["id"] for c in self.candidates()}

    def enrich(self, *ids, **extra):
        reads = self.write("answer.json", {"schema": "cta.monitor.newsletters.read", "version": 1, "reads": [
            {"id": i, "technique": "t", "prerequisites": "", "repo_url": None, **extra} for i in ids]})
        self.ok("enrich", "--run", str(self.tmp / "run"), "--read", reads)

    def triage(self, scores):
        """`scores` maps a candidate id to its score for the one need."""
        return self.write("triage-1.json", {"schema": "cta.monitor.newsletters.triage", "version": 1, "scores": [
            {"id": i, "needs": [{"need_id": "n1", "score": s}], "reason": "r"} for i, s in scores.items()]})

    def shortlist(self, triage):
        return self.ok("shortlist", "--run", str(self.tmp / "run"), "--index", str(self.idx), "--known",
                       str(self.tmp / "known.json"), "--triage", triage)["shortlist"]

    def read(self, id_, technique="t"):
        """The answer of the skill's read step, which writes read-<id>.json itself."""
        (self.out / f"read-{id_}.json").write_text(json.dumps(
            {"schema": "cta.monitor.newsletters.read", "version": 1, "id": id_, "technique": technique,
             "prerequisites": "", "repo_url": None}))

    def fit(self, id_, **extra):
        return self.write(f"fit-{id_}.json", {
            "schema": "cta.monitor.newsletters.fit", "version": 1, "id": id_, "keep": True,
            "already_built": False, "evidence": [str(self.evidence)], "first_step": "do it", "effort": "small",
            "bullets": ["one", "two"], **extra})

    def merge(self, fits=()):
        reads = [str(p) for p in sorted(self.out.glob("read-*.json"))]
        self.ok("merge", "--run", str(self.tmp / "run"), "--index", str(self.idx), "--config", str(self.config),
                "--out", str(self.tmp / "envelope.json"), "--articles", str(self.out / "articles.json"),
                "--read", *reads, "--fit", *fits)
        return json.loads((self.tmp / "envelope.json").read_text())

    def articles(self):
        return json.loads((self.out / "articles.json").read_text())["articles"]

    def stored(self):
        (self.out / "added.json").write_text('{"ok": true}')

    def seen(self, triage=(), fits=(), now=NOW):
        return run(["seen", "--run", str(self.tmp / "run"), "--triage", *triage, "--fit", *fits, "--now", now],
                   self.capsys)

    def seen_ok(self, triage=(), fits=(), now=NOW):
        code, out, err = self.seen(triage, fits, now)
        assert code == 0, err
        return json.loads(out)


@pytest.fixture
def pipe(tmp_path, capsys, monkeypatch):
    return Pipe(tmp_path, capsys, monkeypatch)


def seen_items():
    return json.loads(newsletters.seen_path().read_text())["items"]


def link(name):
    return f"https://example.com/{name}"


def test_feed_item_end_to_end(pipe):
    pipe.feeds("feed")
    pipe.mail("Title mail", "https://example.org/mail")
    pipe.dedupe()
    teasers = pipe.ok("teasers", "--run", str(pipe.tmp / "run"))
    [group] = teasers["groups"]
    assert [i["source_type"] for i in json.loads(Path(group).read_text())["items"]] == ["feed"]
    ids = pipe.ids()
    pipe.enrich(ids["feed"])
    short = pipe.shortlist(pipe.triage({ids["feed"]: 9, ids["mail"]: 8}))
    assert {s["id"]: s["source_type"] for s in short} == {ids["feed"]: "feed", ids["mail"]: "newsletter"}
    pipe.read(ids["mail"])
    pipe.merge([pipe.fit(ids["feed"]), pipe.fit(ids["mail"])])
    assert {a["url"]: (a["source_type"], a["source"]) for a in pipe.articles()} == {
        link("feed"): ("feed", "Example Weekly"),
        "https://example.org/mail": ("newsletter", "example.net")}


def test_rows_with_no_source_type_are_newsletter(pipe):
    pipe.feeds()
    (pipe.out / "candidates.json").write_text(json.dumps({"candidates": [
        {"id": "old", "url": link("old"), "title": "Old", "blurb": "b", "source": "S", "kind": "teaser"}]}))
    [group] = pipe.ok("teasers", "--run", str(pipe.tmp / "run"))["groups"]
    assert json.loads(Path(group).read_text())["items"][0]["source_type"] == "newsletter"
    [entry] = pipe.shortlist(pipe.triage({"old": 9}))
    assert entry["source_type"] == "newsletter"
    pipe.read("old")
    short = json.loads((pipe.out / "shortlist.json").read_text())
    del short["shortlist"][0]["source_type"]
    (pipe.out / "shortlist.json").write_text(json.dumps(short))
    pipe.merge([pipe.fit("old")])
    assert [a["source_type"] for a in pipe.articles()] == ["newsletter"]


def test_feed_error_reaches_the_envelope(pipe):
    pipe.feeds(reply=OSError("secret text"))
    pipe.dedupe()
    pipe.shortlist(pipe.triage({}))
    doc = pipe.merge()
    assert doc["ok"] is True
    assert doc["errors"] == ["Example Weekly: feed could not be read"]


def scored_run(pipe, names, enriched, scores):
    """Feeds, dedupe, enrich, shortlist and merge; returns the ids by name and the triage reply."""
    pipe.feeds(*names)
    pipe.dedupe()
    ids = pipe.ids()
    pipe.enrich(*[ids[n] for n in enriched])
    triage = pipe.triage({ids[n]: s for n, s in scores.items()})
    pipe.shortlist(triage)
    return ids, triage


def test_seen_decides_by_the_first_rule_that_fits(pipe):
    names = ["kept", "rejected", "read-late", "no-fit", "bad-fit", "no-technique", "unread", "low", "unscored"]
    scores = {"kept": 9, "rejected": 9, "read-late": 9, "no-fit": 9, "bad-fit": 9, "no-technique": 9,
              "unread": 2, "low": 2}
    ids, triage = scored_run(pipe, names, ["kept", "rejected", "no-fit", "bad-fit", "low", "unscored"], scores)
    pipe.read(ids["read-late"])  # still a teaser in candidates.json
    pipe.read(ids["no-technique"], technique=" ")
    fits = [pipe.fit(ids["kept"]), pipe.fit(ids["rejected"], keep=False), pipe.fit(ids["read-late"]),
            pipe.fit(ids["no-technique"]), pipe.fit(ids["bad-fit"], schema="other")]
    broken = pipe.write("triage-2.json", "not json {")
    pipe.merge(fits)
    pipe.stored()
    assert pipe.seen_ok([triage, broken], fits) == {"done": 4, "retry": 5}
    assert {k.rsplit("/", 1)[-1] for k, v in seen_items().items() if v["done"]} == {
        "kept", "rejected", "read-late", "low"}
    assert set(seen_items()) == {link(n) for n in names}
    assert seen_items()[link("unread")] == {"date": "2026-12-25", "tries": 1, "done": False}


@pytest.mark.parametrize("why", ["unread page", "no triage reply", "no fit reply"])
def test_a_retry_is_done_on_the_third_day(pipe, why):
    enriched = [] if why == "unread page" else ["a"]
    ids, triage = scored_run(pipe, ["a"], enriched, {"a": 9 if why == "no fit reply" else 2})
    replies = [] if why == "no triage reply" else [triage]
    pipe.merge()
    pipe.stored()
    for now, tries in [(NOW, 1), ("2026-12-25T12:45:00+00:00", 1), ("2026-12-26T06:00:00+00:00", 2)]:
        assert pipe.seen_ok(replies, now=now) == {"done": 0, "retry": 1}
        assert seen_items()[link("a")] == {"date": now[:10], "tries": tries, "done": False}
    assert pipe.seen_ok(replies, now="2026-12-27T06:00:00+00:00") == {"done": 1, "retry": 0}
    assert seen_items()[link("a")] == {"date": "2026-12-27", "tries": 3, "done": True}


def over_the_limit(pipe, monkeypatch):
    """Three enriched feed items with one score and two places, so one is left waiting. Returns its id, its link
    and the triage reply."""
    monkeypatch.setattr(newsletters, "FIT_CAP", 2)
    names = [f"w{i:02d}" for i in range(3)]
    ids, triage = scored_run(pipe, names, names, dict.fromkeys(names, 9))
    [waiting] = json.loads((pipe.out / "shortlist.json").read_text())["waiting"]
    [name] = [n for n, i in ids.items() if i == waiting]
    return waiting, link(name), triage


def test_waiting_item_is_retried_then_done(pipe, monkeypatch):
    _, key, triage = over_the_limit(pipe, monkeypatch)
    pipe.merge()
    pipe.stored()
    for now, tries in [(NOW, 1), ("2026-12-25T12:45:00+00:00", 1), ("2026-12-26T06:00:00+00:00", 2)]:
        pipe.seen_ok([triage], now=now)
        assert seen_items()[key] == {"date": now[:10], "tries": tries, "done": False}
    pipe.seen_ok([triage], now="2026-12-27T06:00:00+00:00")
    assert seen_items()[key] == {"date": "2026-12-27", "tries": 3, "done": True}


@pytest.mark.parametrize("shape", ["missing", "object", "number", "bad rows"])
def test_waiting_that_is_not_a_list_counts_as_empty(pipe, monkeypatch, shape):
    waiting, key, triage = over_the_limit(pipe, monkeypatch)
    pipe.merge()
    pipe.stored()
    path = pipe.out / "shortlist.json"
    doc = json.loads(path.read_text())
    del doc["waiting"]
    if shape != "missing":
        doc["waiting"] = {"object": {waiting: 1}, "number": 5, "bad rows": [{"a": 1}, ["b"]]}[shape]
    path.write_text(json.dumps(doc))
    pipe.seen_ok([triage])
    assert seen_items()[key]["done"] is True  # a read item that was scored and not shortlisted


def test_seen_uses_the_feed_link(pipe):
    pipe.feeds("a")
    pipe.dedupe()
    [id_] = pipe.ids().values()
    pipe.enrich(id_, final_url="https://example.org/moved")
    triage = pipe.triage({id_: 9})
    pipe.shortlist(triage)
    fits = [pipe.fit(id_)]
    pipe.merge(fits)
    assert [a["url"] for a in pipe.articles()] == ["https://example.org/moved"]
    pipe.stored()
    pipe.seen_ok([triage], fits)
    assert list(seen_items()) == [link("a")]
    assert pipe.feeds("a")["items"] == 0


def test_same_article_in_mail_and_feed(pipe):
    pipe.feeds("a")
    pipe.mail("Title a", link("a") + "?utm_source=letter")
    [cand] = pipe.dedupe()
    triage = pipe.triage({cand["id"]: 9})
    pipe.shortlist(triage)
    pipe.read(cand["id"])
    fits = [pipe.fit(cand["id"])]
    assert len(pipe.merge(fits)["items"]) == 1
    assert len(pipe.articles()) == 1
    pipe.stored()
    assert pipe.seen_ok([triage], fits) == {"done": 1, "retry": 0}
    assert seen_items() == {link("a"): {"date": "2026-12-25", "tries": 1, "done": True}}


def test_mail_items_never_enter_seen(pipe):
    pipe.feeds("feed")
    pipe.mail("Title mail", "https://example.org/mail")
    pipe.dedupe()
    pipe.shortlist(pipe.triage({}))
    pipe.merge()
    assert pipe.seen_ok() == {"done": 0, "retry": 1}
    assert set(seen_items()) == {link("feed")}


@pytest.mark.parametrize("missing", ["added.json", "articles.json"])
def test_seen_writes_nothing_before_the_articles_are_stored(pipe, missing):
    ids, triage = scored_run(pipe, ["a"], ["a"], {"a": 9})
    fits = [pipe.fit(ids["a"])]
    pipe.merge(fits)
    pipe.stored()
    (pipe.out / missing).unlink()
    code, _, err = pipe.seen([triage], fits)
    assert code == 2 and "not stored" in json.loads(err)["error"]
    assert not newsletters.seen_path().exists()


def test_seen_leaves_a_corrupt_file_alone(pipe):
    ids, triage = scored_run(pipe, ["a"], ["a"], {"a": 2})
    pipe.merge()
    newsletters.seen_path().parent.mkdir(parents=True, exist_ok=True)
    newsletters.seen_path().write_text("{")
    code, _, err = pipe.seen([triage])
    assert code == 2 and "seen.json" in json.loads(err)["error"]
    assert newsletters.seen_path().read_text() == "{"


def test_seen_with_no_feed_items_ignores_a_corrupt_file(pipe):
    """`feeds` already reported the file; failing here too would leave the mail unfiled every morning."""
    pipe.feeds()
    pipe.dedupe()
    pipe.shortlist(pipe.triage({}))
    pipe.merge()
    newsletters.seen_path().parent.mkdir(parents=True, exist_ok=True)
    newsletters.seen_path().write_text("{")
    assert pipe.seen_ok() == {"done": 0, "retry": 0}
    assert newsletters.seen_path().read_text() == "{"


def seed_seen(**dates):
    newsletters.seen_path().parent.mkdir(parents=True, exist_ok=True)
    newsletters.seen_path().write_text(json.dumps({"version": 1, "items": {
        link(name): {"date": date, "tries": 1, "done": True} for name, date in dates.items()}}))


def test_seen_drops_keys_older_than_90_days(pipe):
    scored_run(pipe, ["a"], ["a"], {"a": 2})
    pipe.merge()
    seed_seen(edge="2026-09-26", old="2026-09-25")
    pipe.seen_ok([str(pipe.tmp / "triage-1.json")])
    assert set(seen_items()) == {link("edge"), link("a")}


def test_seen_replaces_the_file_in_one_step(pipe, monkeypatch):
    scored_run(pipe, ["a"], ["a"], {"a": 2})
    pipe.merge()
    seed_seen(kept="2026-12-20")
    before = newsletters.seen_path().read_text()
    moves = []

    def fail(src, dst):
        moves.append((Path(src), Path(dst), json.loads(Path(src).read_text())))
        raise OSError("disk")

    monkeypatch.setattr(newsletters.os, "replace", fail)
    with pytest.raises(OSError, match="disk"):
        pipe.seen([str(pipe.tmp / "triage-1.json")])
    [(src, dst, doc)] = moves
    assert dst == newsletters.seen_path() and src.parent == dst.parent and src != dst
    assert set(doc["items"]) == {link("kept"), link("a")}
    assert newsletters.seen_path().read_text() == before


@pytest.mark.parametrize("fault,message", [("now", "--now"), ("shortlist", "shortlist.json")])
def test_seen_exits_2_on_bad_input(pipe, fault, message):
    pipe.feeds()
    pipe.dedupe()
    pipe.shortlist(pipe.triage({}))
    pipe.merge()
    if fault == "shortlist":
        (pipe.out / "shortlist.json").unlink()
    code, _, err = pipe.seen(now="soon" if fault == "now" else NOW)
    assert code == 2 and message in json.loads(err)["error"]
    assert not newsletters.seen_path().exists()
