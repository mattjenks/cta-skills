"""Post reading from X. No test reaches the network or runs a tool: `fetch_posts` or the opener below it is
replaced, and any subprocess call that a test did not replace fails."""
import email.message
import io
import json
import subprocess
import threading
import urllib.error
import urllib.request
import urllib.response
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

import pytest

import newsletters

NOW = "2026-12-25T06:00:00+00:00"
TODAY = "2026-12-25"
TOKEN = "T" * 40
SEARCH = "https://api.x.com/2/tweets/search/recent"
PEOPLE = [("Alex Example", "alexexample"), ("Sam Example", "samexample")]
LIMIT = "X: daily post limit reached, no posts read"
UNUSABLE = "X: some posts could not be used"
OLDER = "X: posts older than 7 days were skipped"
MORE = "X: more posts were waiting than the daily limit allows, the oldest were skipped"


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    def refuse(*_args, **_kwargs):
        raise AssertionError("a test reached the network")

    monkeypatch.setattr(urllib.request.HTTPSHandler, "https_open", refuse)
    monkeypatch.setattr(urllib.request.HTTPHandler, "http_open", refuse)


@pytest.fixture(autouse=True)
def _no_subprocess(monkeypatch):
    def refuse(*_args, **_kwargs):
        raise AssertionError("a test started a process")

    monkeypatch.setattr(subprocess, "run", refuse)
    monkeypatch.setattr(subprocess, "Popen", refuse)


def run(argv, capsys):
    code = newsletters.main(argv)
    cap = capsys.readouterr()
    return code, cap.out, cap.err


def people_toml(people=PEOPLE):
    return "".join(f'[[monitor.newsletters.people]]\nname = {json.dumps(n)}\nhandle = {json.dumps(h)}\n'
                   for n, h in people)


def write_config(tmp_path, body="", people=PEOPLE):
    path = tmp_path / "config.toml"
    path.write_text("[monitor.newsletters]\n" + body + people_toml(people))
    return path


def snowflake(when, extra=0):
    """A post id made at `when`."""
    millis = int(when.timestamp() * 1000)
    return str(((millis - 1288834974657) << 22) + extra)


def ago(**delta):
    return datetime.fromisoformat(NOW) - timedelta(**delta)


def post(n=1, username="alexexample", text="A post about agents", **over):
    row = {"id": snowflake(ago(hours=1), n), "username": username, "created_at": "2026-12-25T05:00:00.000Z",
           "text": text}
    row.update(over)
    return {k: v for k, v in row.items() if v is not None}


def answer_token(monkeypatch, value=TOKEN + "\n", code=0):
    calls = []

    def fake(command, **options):
        calls.append((command, options))
        return subprocess.CompletedProcess(command, code, value, "")

    monkeypatch.setattr(subprocess, "run", fake)
    return calls


def serve(monkeypatch, *replies):
    """Each reply is a dict, or an exception to raise. Records the params of each request."""
    calls, queue = [], list(replies)

    def fake(token, params):
        assert token == TOKEN
        calls.append(params)
        reply = queue.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(newsletters, "fetch_posts", fake)
    return calls


def found(*posts, **meta):
    return {"data": list(posts), "meta": {"result_count": len(posts), **meta}}


def http_error(code=401):
    return urllib.error.HTTPError(SEARCH, code, "secret text", None, None)


def posts(tmp_path, capsys, config=None, known=(), now=NOW):
    known_path = tmp_path / "known.json"
    known_path.write_text(json.dumps({"schema": "cta.research.known", "version": 1, "ok": True,
                                      "keys": list(known)}))
    code, out, err = run(["posts", "--run", str(tmp_path / "run"), "--known", str(known_path),
                          "--config", str(config or write_config(tmp_path)), "--now", now], capsys)
    assert code == 0, err
    assert err == ""
    return json.loads(out)


def out_dir(tmp_path):
    return tmp_path / "run" / "newsletters"


def rows(tmp_path):
    return newsletters.read_json_lines(out_dir(tmp_path) / "items.jsonl")


def report(tmp_path):
    return json.loads((out_dir(tmp_path) / "posts.json").read_text())


def errors(tmp_path):
    return report(tmp_path)["errors"]


def save_state(**over):
    state = {"version": 1, "newest": None, "day": TODAY, "read": 0}
    state.update(over)
    newsletters.write_posts_state(state)


# config


def test_people_config(tmp_path):
    got = newsletters.load_settings(write_config(tmp_path, people=[("Alex Example", "@alexexample")]))
    assert got["people"] == [{"name": "Alex Example", "handle": "alexexample"}]
    assert got["enabled"] is True and got["senders"] == [] and got["feeds"] == []
    assert got["posts_per_day"] == 60


def test_person_may_share_a_feed_name(tmp_path):
    config = write_config(tmp_path, 'feeds = [{name = "Alex Example", url = "https://example.com/f"}]\n')
    assert newsletters.load_settings(config)["people"][0]["name"] == "Alex Example"


def test_setup_without_people_has_an_empty_list(tmp_path):
    config = write_config(tmp_path, 'senders = ["a@example.com"]\n', people=[])
    assert newsletters.load_settings(config)["people"] == []


@pytest.mark.parametrize("people", [
    [("", "alexexample")],
    [("  ", "alexexample")],
    [("Alex Example", "alexexample"), ("Alex Example", "samexample")],
    [("Alex Example", "alexexample"), ("Sam Example", "AlexExample")],
    [("Alex Example", "")],
    [("Alex Example", "@@alexexample")],
    [("Alex Example", "alex example")],
    [("Alex Example", "a" * 16)],
    [("Alex Example", "alexexample\n")],
    [("Alex Example", "alex) OR from:x")],
    [("Alex Example", "alexéxample")],
    [(f"Person {n}", f"person{n:09d}") for n in range(30)],
], ids=["no-name", "blank-name", "name-twice", "handle-twice", "no-handle", "two-at", "space", "long",
        "newline", "operator", "not-ascii", "query-over-512"])
def test_bad_people_exit_2(tmp_path, capsys, people):
    code, _, err = run(["config", "--config", str(write_config(tmp_path, people=people))], capsys)
    assert code == 2
    assert "people" in json.loads(err)["error"]


@pytest.mark.parametrize("body", ['people = "x"\n', 'people = ["x"]\n',
                                  'people = [{name = "Alex Example"}]\n',
                                  'people = [{handle = "alexexample"}]\n'])
def test_wrong_shape_of_people_exits_2(tmp_path, capsys, body):
    code, _, err = run(["config", "--config", str(write_config(tmp_path, body, people=[]))], capsys)
    assert code == 2
    assert "people" in json.loads(err)["error"]


@pytest.mark.parametrize("value", [10, 100])
def test_posts_per_day_is_read(tmp_path, value):
    config = write_config(tmp_path, f"posts_per_day = {value}\n")
    assert newsletters.load_settings(config)["posts_per_day"] == value


@pytest.mark.parametrize("value", ["9", "101", "true", "20.0", '"20"'])
def test_bad_posts_per_day_exits_2(tmp_path, capsys, value):
    config = write_config(tmp_path, f"posts_per_day = {value}\n")
    code, _, err = run(["config", "--config", str(config)], capsys)
    assert code == 2
    assert "posts_per_day" in json.loads(err)["error"]


# token


def test_token_command(monkeypatch):
    calls = answer_token(monkeypatch)
    assert newsletters.read_x_token() == TOKEN
    command, options = calls[0]
    assert command == ["/usr/bin/security", "find-generic" + "-password", "-s", "cta-" + "x", "-a", "bearer",
                       "-w"]
    assert options["timeout"] == 10 and options["capture_output"] is True
    assert not options.get("shell")


@pytest.mark.parametrize("value", ["", "\n", "T" * 19, "T" * 513, " " + TOKEN, TOKEN + " ", TOKEN + "\n\n",
                                   TOKEN[:20] + "\n" + TOKEN[20:], TOKEN + "é"])
def test_token_of_the_wrong_shape_is_refused(monkeypatch, value):
    answer_token(monkeypatch, value)
    with pytest.raises(newsletters.MonitorError) as caught:
        newsletters.read_x_token()
    assert str(caught.value) == "no usable token"


@pytest.mark.parametrize("value", ["T" * 20, "T" * 512, "Ab1%._~+/=-" + "T" * 20])
def test_token_of_the_right_shape_is_read(monkeypatch, value):
    answer_token(monkeypatch, value + "\n")
    assert newsletters.read_x_token() == value


@pytest.mark.parametrize("failure", [44, subprocess.TimeoutExpired("security", 10, output=TOKEN),
                                     OSError(TOKEN)], ids=["status", "timeout", "no-tool"])
def test_token_read_failure_never_holds_the_value(monkeypatch, failure):
    if isinstance(failure, int):
        answer_token(monkeypatch, code=failure)
    else:
        def fail(*_args, **_kwargs):
            raise failure

        monkeypatch.setattr(subprocess, "run", fail)
    with pytest.raises(newsletters.MonitorError) as caught:
        newsletters.read_x_token()
    assert str(caught.value) == "no usable token"
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None or caught.value.__suppress_context__


# request


def test_query(tmp_path, capsys, monkeypatch):
    answer_token(monkeypatch)
    calls = serve(monkeypatch, found())
    posts(tmp_path, capsys)
    params = calls[0]
    assert params["query"] == "(from:alexexample OR from:samexample) -is:retweet -is:reply"
    assert params["max_results"] == "60"
    assert params["sort_order"] == "recency"
    assert params["post.fields"] == "created_at,note_post"
    assert params["expansions"] == "username"


def test_query_with_one_person_keeps_the_brackets(tmp_path, capsys, monkeypatch):
    answer_token(monkeypatch)
    calls = serve(monkeypatch, found())
    posts(tmp_path, capsys, write_config(tmp_path, people=PEOPLE[:1]))
    assert calls[0]["query"] == "(from:alexexample) -is:retweet -is:reply"


# place


def test_first_run_reads_7_days(tmp_path, capsys, monkeypatch):
    answer_token(monkeypatch)
    calls = serve(monkeypatch, found())
    posts(tmp_path, capsys)
    assert calls[0]["start_time"] == "2026-12-18T06:01:00Z" and "since_id" not in calls[0]
    assert errors(tmp_path) == []


def test_later_run_sends_since_id(tmp_path, capsys, monkeypatch):
    saved = snowflake(ago(days=6))
    save_state(newest=saved)
    answer_token(monkeypatch)
    calls = serve(monkeypatch, found())
    posts(tmp_path, capsys)
    assert calls[0]["since_id"] == saved and "start_time" not in calls[0]
    assert errors(tmp_path) == []


def test_saved_id_older_than_the_window_is_not_sent(tmp_path, capsys, monkeypatch):
    save_state(newest=snowflake(ago(days=7)))
    answer_token(monkeypatch)
    calls = serve(monkeypatch, found())
    posts(tmp_path, capsys)
    assert calls[0]["start_time"] == "2026-12-18T06:01:00Z" and "since_id" not in calls[0]
    assert errors(tmp_path) == [OLDER]


def test_posts_leaves_the_saved_place_alone(tmp_path, capsys, monkeypatch):
    saved = snowflake(ago(days=1))
    save_state(newest=saved)
    answer_token(monkeypatch)
    serve(monkeypatch, found(post()), found())
    posts(tmp_path, capsys)
    assert newsletters.posts_state()["newest"] == saved
    posts(tmp_path, capsys)
    assert newsletters.posts_state()["newest"] == saved
    assert report(tmp_path)["newest"] is None and errors(tmp_path) == []


def test_run_file_holds_the_newest_id(tmp_path, capsys, monkeypatch):
    answer_token(monkeypatch)
    serve(monkeypatch, found(post(2), post(9), post(5)))
    posts(tmp_path, capsys)
    assert report(tmp_path)["newest"] == post(9)["id"]


# cap


def test_state_path_and_missing_file():
    assert newsletters.posts_state() == {"version": 1, "newest": None, "day": "", "read": 0}
    save_state(read=3)
    path = newsletters.monitor_newsletters_dir() / "posts.json"
    assert json.loads(path.read_text()) == {"version": 1, "newest": None, "day": TODAY, "read": 3}


def test_count_is_saved_before_the_request_and_corrected_after(tmp_path, capsys, monkeypatch):
    save_state(read=15)
    answer_token(monkeypatch)
    during = []

    def fake(_token, params):
        during.append((params["max_results"], newsletters.posts_state()["read"]))
        return found(post(1), post(2), post(3))

    monkeypatch.setattr(newsletters, "fetch_posts", fake)
    assert posts(tmp_path, capsys) == {"people": 2, "read": 3, "items": 3}
    assert during == [("45", 60)]
    assert newsletters.posts_state() == {"version": 1, "newest": None, "day": TODAY, "read": 18}


def test_a_new_day_starts_at_zero_by_utc(tmp_path, capsys, monkeypatch):
    save_state(day="2026-12-24", read=60)
    answer_token(monkeypatch)
    calls = serve(monkeypatch, found(post()))
    posts(tmp_path, capsys, now="2026-12-24T20:00:00-05:00")
    assert calls[0]["max_results"] == "60"
    assert newsletters.posts_state()["day"] == TODAY and newsletters.posts_state()["read"] == 1


@pytest.mark.parametrize("reply, count", [
    (http_error(429), 0),
    ({"errors": [{"title": "secret text"}]}, 0),
    (found(), 0),
    (TimeoutError("slow"), 60),
    (ValueError("secret text"), 60),
    ({"data": "secret text"}, 60),
], ids=["status", "errors-only", "empty", "timeout", "unreadable", "data-not-a-list"])
def test_count_after_each_kind_of_reply(tmp_path, capsys, monkeypatch, reply, count):
    answer_token(monkeypatch)
    serve(monkeypatch, reply)
    posts(tmp_path, capsys)
    assert newsletters.posts_state()["read"] == count


@pytest.mark.parametrize("read", [51, 60, 200])
def test_under_10_left_makes_no_request(tmp_path, capsys, monkeypatch, read):
    save_state(read=read)
    calls = serve(monkeypatch)  # the token is not read either: `_no_subprocess` would fail
    assert posts(tmp_path, capsys) == {"people": 2, "read": 0, "items": 0}
    assert calls == [] and errors(tmp_path) == [LIMIT]
    assert newsletters.posts_state()["read"] == read


def test_10_left_makes_a_request(tmp_path, capsys, monkeypatch):
    save_state(read=50)
    answer_token(monkeypatch)
    calls = serve(monkeypatch, found())
    posts(tmp_path, capsys)
    assert calls[0]["max_results"] == "10"


def test_next_token_is_reported(tmp_path, capsys, monkeypatch):
    answer_token(monkeypatch)
    serve(monkeypatch, found(post(), next_token="abc"))
    posts(tmp_path, capsys)
    assert errors(tmp_path) == [MORE]


# rows


def test_rows_have_the_item_shape(tmp_path, capsys, monkeypatch):
    answer_token(monkeypatch)
    serve(monkeypatch, found(post(1, username="SAMEXAMPLE")))
    config = write_config(tmp_path, people=[("Sam Example", "SamExample")])
    assert posts(tmp_path, capsys, config) == {"people": 1, "read": 1, "items": 1}
    id_ = post(1)["id"]
    url = f"https://x.com/SamExample/status/{id_}"
    row = rows(tmp_path)[0]
    assert row == {
        "id": newsletters.listed_items({"items": [{"title": "t", "url": url}]}, "x.com")[0]["id"],
        "url": url, "title": "Post by Sam Example", "blurb": "A post about agents", "source": "Sam Example",
        "kind": "full", "source_type": "post", "post_id": id_, "received": "2026-12-25T05:00:00+00:00"}
    assert errors(tmp_path) == []


@pytest.mark.parametrize("over, blurb", [
    ({"text": "First line\nsecond\n\n  line"}, "First line second line"),
    ({"text": "A &lt;tag&gt; &amp; more"}, "A <tag> & more"),
    ({"text": "short", "note_post": {"text": "the whole long post"}}, "the whole long post"),
    ({"text": "short", "note_post": {}}, "short"),
    ({"text": "x" * 2000}, "x" * 1500),
], ids=["lines", "entities", "note", "empty-note", "cap"])
def test_blurb(tmp_path, capsys, monkeypatch, over, blurb):
    answer_token(monkeypatch)
    serve(monkeypatch, found(post(**over)))
    posts(tmp_path, capsys)
    assert rows(tmp_path)[0]["blurb"] == blurb


@pytest.mark.parametrize("bad", [
    post(7, id="12a"),
    post(7, id="1" * 20),
    post(7, id="123\n"),
    {**post(7), "id": 123},
    {k: v for k, v in post(7).items() if k != "id"},
    post(7, username="otherexample"),
    {**post(7), "username": None},
    post(7, created_at="soon"),
    {**post(7), "created_at": None},
    post(7, text="   "),
    {**post(7), "text": None},
    "not a post",
], ids=["letters", "20-digits", "newline", "number", "no-id", "other-author", "no-author", "bad-date",
        "no-date", "blank", "no-text", "not-an-object"])
def test_unusable_post_is_dropped_and_the_others_stay(tmp_path, capsys, monkeypatch, bad):
    answer_token(monkeypatch)
    serve(monkeypatch, found(bad, post(1), bad))
    assert posts(tmp_path, capsys) == {"people": 2, "read": 3, "items": 1}
    assert [r["post_id"] for r in rows(tmp_path)] == [post(1)["id"]]
    assert errors(tmp_path) == [UNUSABLE]


def test_every_post_dropped_gives_no_newest(tmp_path, capsys, monkeypatch):
    answer_token(monkeypatch)
    serve(monkeypatch, found(post(1, username="otherexample")))
    posts(tmp_path, capsys)
    assert report(tmp_path) == {"errors": [UNUSABLE], "newest": None, "clean": True}


# skips


def test_known_and_done_posts_are_left_out(tmp_path, capsys, monkeypatch):
    urls = [f"https://x.com/alexexample/status/{post(n)['id']}" for n in (1, 2, 3, 4)]
    newsletters.seen_path().parent.mkdir(parents=True)
    newsletters.seen_path().write_text(json.dumps({"version": 1, "items": {
        urls[1]: {"date": "2026-12-24", "tries": 1, "done": True},
        urls[2]: {"date": "2026-12-24", "tries": 1, "done": False}}}))
    answer_token(monkeypatch)
    serve(monkeypatch, found(*[post(n) for n in (1, 2, 3, 4)]))
    assert posts(tmp_path, capsys, known=[urls[0]]) == {"people": 2, "read": 4, "items": 2}
    assert [r["url"] for r in rows(tmp_path)] == urls[2:]
    assert errors(tmp_path) == []


# failures


def mail_and_feed_rows(tmp_path):
    out = newsletters.run_dir(str(tmp_path / "run"))
    kept = [{"id": "a", "title": "From mail", "message_id": "message1"},
            {"id": "b", "title": "From a feed", "source_type": "feed"}]
    newsletters.write_json_lines(out / "items.jsonl", kept)
    return kept


@pytest.mark.parametrize("reply, line", [
    (http_error(401), "X: posts not read (HTTP 401)"),
    (http_error(302), "X: posts not read (HTTP 302)"),
    (OSError("secret text"), "X: posts not read"),
    (RuntimeError("secret text"), "X: posts not read"),
    ({"errors": [{"title": "secret text"}]}, "X: posts not read"),
], ids=["401", "302", "network", "other", "errors-only"])
def test_failed_request(tmp_path, capsys, monkeypatch, reply, line):
    kept = mail_and_feed_rows(tmp_path)
    save_state(newest=snowflake(ago(days=30)))  # the skipped-posts line needs a reply
    answer_token(monkeypatch)
    serve(monkeypatch, reply)
    assert posts(tmp_path, capsys) == {"people": 2, "read": 0, "items": 0}
    assert errors(tmp_path) == [line]
    assert rows(tmp_path) == kept


def test_token_error(tmp_path, capsys, monkeypatch):
    kept = mail_and_feed_rows(tmp_path)
    answer_token(monkeypatch, code=44)
    calls = serve(monkeypatch)
    posts(tmp_path, capsys)
    assert calls == [] and errors(tmp_path) == ["X: posts not read (no usable token)"]
    assert rows(tmp_path) == kept
    assert newsletters.posts_state()["read"] == 0


@pytest.mark.parametrize("name, text", [
    ("seen.json", "{"),
    ("seen.json", '{"version": 2, "items": {}}'),
    ("posts.json", "{"),
    ("posts.json", "[]"),
    ("posts.json", '{"version": 2, "newest": null, "day": "2026-12-25", "read": 0}'),
    ("posts.json", '{"version": 1, "newest": "abc", "day": "2026-12-25", "read": 0}'),
    ("posts.json", '{"version": 1, "newest": null, "day": "2026-12-25", "read": -60}'),
    ("posts.json", '{"version": 1, "newest": null, "day": "2026-12-25", "read": true}'),
    ("posts.json", '{"version": 1, "newest": null, "read": 0}'),
])
def test_damaged_file_stops_the_read_and_is_kept(tmp_path, capsys, monkeypatch, name, text):
    kept = mail_and_feed_rows(tmp_path)
    path = newsletters.monitor_newsletters_dir() / name
    path.parent.mkdir(parents=True)
    path.write_text(text)
    calls = serve(monkeypatch)
    posts(tmp_path, capsys)
    assert calls == [] and errors(tmp_path) == [f"X: posts not read (cannot read {name})"]
    assert path.read_text() == text and rows(tmp_path) == kept


# the opener, with https_open replaced


class Reply(urllib.response.addinfourl):
    def __init__(self, body, code=200, location=None):
        headers = email.message.Message()
        if location:
            headers["Location"] = location
        super().__init__(io.BytesIO(body), headers, SEARCH, code)
        self.msg = "reply"


def wire(monkeypatch, *replies):
    requests, queue = [], list(replies)

    def https_open(_handler, request):
        requests.append(request)
        reply = queue.pop(0)
        return reply() if callable(reply) else reply

    monkeypatch.setattr(urllib.request.HTTPSHandler, "https_open", https_open)
    return requests


def test_request_goes_to_x_with_the_token(monkeypatch):
    requests = wire(monkeypatch, Reply(b'{"meta": {"result_count": 0}}'))
    assert newsletters.fetch_posts(TOKEN, {"query": "(from:a) -is:reply"}) == {"meta": {"result_count": 0}}
    parts = urlsplit(requests[0].full_url)
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == SEARCH
    assert parse_qs(parts.query) == {"query": ["(from:a) -is:reply"]}
    assert requests[0].get_header("Authorization") == f"Bearer {TOKEN}"
    assert TOKEN not in requests[0].full_url and requests[0].timeout == 20


@pytest.mark.parametrize("target", ["https://example.com/", "https://api.x.com/other"])
def test_no_redirect(monkeypatch, target):
    requests = wire(monkeypatch, Reply(b"", 302, target))
    with pytest.raises(urllib.error.HTTPError) as caught:
        newsletters.fetch_posts(TOKEN, {})
    assert caught.value.code == 302 and len(requests) == 1


@pytest.mark.parametrize("reply", [
    Reply(b'{"a": "' + b"x" * (5 * 1024 * 1024) + b'"}'),
    Reply(b"[]"),
    Reply(b"<html>"),
    Reply(b"{}", 203),
], ids=["over-5-MB", "not-an-object", "not-json", "not-200"])
def test_bad_body_is_an_error(monkeypatch, reply):
    wire(monkeypatch, reply)
    with pytest.raises(ValueError):
        newsletters.fetch_posts(TOKEN, {})


def test_slow_reply_is_cut_off(monkeypatch):
    assert newsletters.FEED_TOTAL_SECONDS == 30
    release = threading.Event()
    monkeypatch.setattr(newsletters, "FEED_TOTAL_SECONDS", 0.05)

    def slow():
        release.wait(2)
        return Reply(b"{}")

    wire(monkeypatch, slow)
    try:
        with pytest.raises(TimeoutError, match="reply took too long"):
            newsletters.fetch_posts(TOKEN, {})
    finally:
        release.set()


# rerun


def test_running_twice_replaces_its_own_rows(tmp_path, capsys, monkeypatch):
    kept = mail_and_feed_rows(tmp_path)
    answer_token(monkeypatch)
    serve(monkeypatch, found(post(1)), found(post(2)))
    posts(tmp_path, capsys)
    posts(tmp_path, capsys)
    got = rows(tmp_path)
    assert got[:2] == kept and [r["post_id"] for r in got[2:]] == [post(2)["id"]]


@pytest.mark.parametrize("stop", ["cap", "token", "error"])
def test_stopped_rerun_leaves_no_post_row(tmp_path, capsys, monkeypatch, stop):
    kept = mail_and_feed_rows(tmp_path)
    answer_token(monkeypatch)
    serve(monkeypatch, found(post(1)), http_error(500))
    posts(tmp_path, capsys)
    if stop == "cap":
        save_state(read=60)
    elif stop == "token":
        answer_token(monkeypatch, code=44)
    posts(tmp_path, capsys)
    assert rows(tmp_path) == kept
    # an earlier step may have copied the post text to other run files
    assert report(tmp_path)["clean"] is False


# marker


def test_marker_is_on_disk_before_the_first_post_row(tmp_path, capsys, monkeypatch):
    answer_token(monkeypatch)
    serve(monkeypatch, found(post(1)))
    real, seen = newsletters.write_json_lines, []

    def spy(path, data):
        seen.append(report(tmp_path)["clean"])
        real(path, data)

    monkeypatch.setattr(newsletters, "write_json_lines", spy)
    posts(tmp_path, capsys)
    assert seen == [False] and report(tmp_path)["clean"] is False


def test_failed_items_write_leaves_clean_false(tmp_path, capsys, monkeypatch):
    answer_token(monkeypatch)
    serve(monkeypatch, found(post(1)))

    def fail(_path, _rows):
        raise OSError("disk full")

    monkeypatch.setattr(newsletters, "write_json_lines", fail)
    with pytest.raises(OSError):
        posts(tmp_path, capsys)
    assert report(tmp_path)["clean"] is False


def test_run_with_no_posts_is_clean(tmp_path, capsys, monkeypatch):
    answer_token(monkeypatch)
    serve(monkeypatch, found(), found())
    posts(tmp_path, capsys)
    posts(tmp_path, capsys)
    assert report(tmp_path) == {"errors": [], "newest": None, "clean": True}


def test_no_post_text_on_stdout_or_stderr(tmp_path, capsys, monkeypatch):
    answer_token(monkeypatch)
    serve(monkeypatch, found(post(1, text="UNIQUE WORDS"), post(2, username="x", text="UNIQUE WORDS")))
    known = tmp_path / "known.json"
    known.write_text(json.dumps({"schema": "cta.research.known", "version": 1, "ok": True, "keys": []}))
    code, out, err = run(["posts", "--run", str(tmp_path / "run"), "--known", str(known),
                          "--config", str(write_config(tmp_path)), "--now", NOW], capsys)
    assert code == 0 and "UNIQUE" not in out + err and TOKEN not in out + err


# no people, bad arguments


def test_no_people_reads_nothing(tmp_path, capsys, monkeypatch):
    calls = serve(monkeypatch)
    config = write_config(tmp_path, 'senders = ["a@example.com"]\n', people=[])
    assert posts(tmp_path, capsys, config) == {"people": 0, "read": 0, "items": 0}
    assert calls == [] and report(tmp_path) == {"errors": [], "newest": None, "clean": True}


@pytest.mark.parametrize("extra", [["--now", "soon"], ["--known", "missing.json"]])
def test_bad_arguments_exit_2(tmp_path, capsys, extra):
    known = tmp_path / "known.json"
    known.write_text(json.dumps({"schema": "cta.research.known", "version": 1, "ok": True, "keys": []}))
    code, _, _ = run(["posts", "--run", str(tmp_path / "run"), "--known", str(known),
                      "--config", str(write_config(tmp_path)), *extra], capsys)
    assert code == 2
