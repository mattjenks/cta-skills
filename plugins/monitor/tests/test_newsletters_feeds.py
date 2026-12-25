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


def test_cap_keeps_the_newest_40_over_two_feeds(tmp_path, capsys, monkeypatch):
    entries = [(f"{n:02d}", f"https://example.com/{n}", at(hours=n)) for n in range(45)]
    serve(monkeypatch, {ONE: rss(*entries[::2]), TWO: rss(*entries[1::2])})
    assert collect(tmp_path, capsys)["items"] == 40
    assert titles(tmp_path) == [f"{n:02d}" for n in range(40)]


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
