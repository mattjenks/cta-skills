"""Post reading from X. No test reaches the network or runs a tool: `fetch_x` or the opener below it is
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
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

import newsletters
from test_newsletters_feeds import Pipe

NOW = "2026-12-25T06:00:00+00:00"
TODAY = "2026-12-25"
TOKEN = "T" * 40
SEARCH = "https://api.x.com/2/tweets/search/recent"
SEARCH_PATH = "/2/tweets/search/recent"
USERS_PATH = "/2/users/by"
ALEX, SAM, OTHER = "1000001", "1000002", "1000009"
ACCOUNTS = {"alexexample": (ALEX, "alexexample"), "samexample": (SAM, "samexample")}
IDS = {"alexexample": ALEX, "samexample": SAM}
NOT_FOUND_SAM = "X: account not found: Sam Example"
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


def post(n=1, author=ALEX, text="A post about agents", **over):
    id_ = snowflake(ago(hours=1), n)
    row = {"id": id_, "author_id": author, "created_at": "2026-12-25T05:00:00.000Z",
           "edit_history_post_ids": [id_], "text": text}
    row.update(over)
    return {k: v for k, v in row.items() if v is not None}


def answer_token(monkeypatch, value=TOKEN + "\n", code=0):
    calls = []

    def fake(command, **options):
        calls.append((command, options))
        return subprocess.CompletedProcess(command, code, value, "")

    monkeypatch.setattr(subprocess, "run", fake)
    return calls


def users(params, accounts):
    """A `/2/users/by` reply in X's shape: the found accounts in `data`, one `errors` entry per other handle."""
    data, problems = [], []
    for handle in params["usernames"].split(","):
        account = accounts.get(handle.lower())
        if account:
            data.append({"id": account[0], "name": "Display Name", "username": account[1]})
        else:
            problems.append({"value": handle, "title": "Not Found Error", "detail": "secret text",
                             "parameter": "usernames", "resource_type": "user"})
    return {**({"data": data} if data else {}), **({"errors": problems} if problems else {})}


class Calls(list):
    """The params of each main search. `lookups` holds those of each account lookup, `threads` those of each
    search for threads."""

    def __init__(self):
        super().__init__()
        self.lookups = []
        self.threads = []


def serve(monkeypatch, *replies, accounts=ACCOUNTS, lookup=None, threads=()):
    """Each search reply is a dict, or an exception to raise. A lookup is answered from `accounts`, or with
    `lookup` when it is given. A search for threads is answered from `threads`, then with no replies."""
    calls, queue, thread_queue = Calls(), list(replies), list(threads)

    def fake(token, path, params):
        assert token == TOKEN
        if path == USERS_PATH:
            calls.lookups.append(params)
            reply = users(params, accounts) if lookup is None else lookup
        elif "expansions" in params:
            assert path == SEARCH_PATH
            calls.threads.append(params)
            reply = thread_queue.pop(0) if thread_queue else found()
        else:
            assert path == SEARCH_PATH
            calls.append(params)
            reply = queue.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(newsletters, "fetch_x", fake)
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
    assert params["post.fields"] == "author_id,created_at,note_post"
    assert "expansions" not in params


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
    calls = serve(monkeypatch, found(post()))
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
    assert newsletters.posts_state() == {"version": 1, "newest": None, "day": "", "read": 0, "ids": {}}
    save_state(read=3)
    path = newsletters.monitor_newsletters_dir() / "posts.json"
    assert json.loads(path.read_text()) == {"version": 1, "newest": None, "day": TODAY, "read": 3}
    assert newsletters.posts_state()["ids"] == {}  # a file without ids


def test_count_is_saved_before_the_request_and_corrected_after(tmp_path, capsys, monkeypatch):
    save_state(read=15)
    answer_token(monkeypatch)
    during = []

    def fake(_token, path, params):
        if path == USERS_PATH:
            return users(params, ACCOUNTS)
        if "expansions" in params:
            return found()
        during.append((params["max_results"], newsletters.posts_state()["read"]))
        return found(post(1), post(2), post(3))

    monkeypatch.setattr(newsletters, "fetch_x", fake)
    assert posts(tmp_path, capsys) == {"people": 2, "read": 3, "items": 3}
    assert during == [("45", 60)]
    assert newsletters.posts_state() == {"version": 1, "newest": None, "day": TODAY, "read": 18, "ids": IDS}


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
    serve(monkeypatch, found(post(1, author=SAM)))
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
    ({"text": "short", "note_post": {"text": "the whole long post", "entities": {"urls": []}}},
     "the whole long post"),
    ({"text": "short", "note_post": {}}, "short"),
    ({"text": "x" * 13000}, "x" * 12000),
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
    post(7, author=OTHER),
    {**post(7), "author_id": None},
    {**post(7), "author_id": [ALEX]},
    post(7, created_at="soon"),
    {**post(7), "created_at": None},
    post(7, text="   "),
    {**post(7), "text": None},
    "not a post",
], ids=["letters", "20-digits", "newline", "number", "no-id", "other-author", "no-author", "author-list",
        "bad-date",
        "no-date", "blank", "no-text", "not-an-object"])
def test_unusable_post_is_dropped_and_the_others_stay(tmp_path, capsys, monkeypatch, bad):
    answer_token(monkeypatch)
    serve(monkeypatch, found(bad, post(1), bad))
    assert posts(tmp_path, capsys) == {"people": 2, "read": 3, "items": 1}
    assert [r["post_id"] for r in rows(tmp_path)] == [post(1)["id"]]
    assert errors(tmp_path) == [UNUSABLE]


def test_every_post_dropped_gives_no_newest(tmp_path, capsys, monkeypatch):
    answer_token(monkeypatch)
    serve(monkeypatch, found(post(1, author=OTHER)))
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
    ("posts.json", '{"version": 1, "newest": null, "day": "", "read": 0, "ids": []}'),
    ("posts.json", '{"version": 1, "newest": null, "day": "", "read": 0, "ids": {"a": "x"}}'),
    ("posts.json", '{"version": 1, "newest": null, "day": "", "read": 0, "ids": {"a": 5}}'),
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
    got = newsletters.fetch_x(TOKEN, SEARCH_PATH, {"query": "(from:a) -is:reply"})
    assert got == {"meta": {"result_count": 0}}
    parts = urlsplit(requests[0].full_url)
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == SEARCH
    assert parse_qs(parts.query) == {"query": ["(from:a) -is:reply"]}
    assert requests[0].get_header("Authorization") == f"Bearer {TOKEN}"
    assert TOKEN not in requests[0].full_url and requests[0].timeout == 20


@pytest.mark.parametrize("target", ["https://example.com/", "https://api.x.com/other"])
def test_no_redirect(monkeypatch, target):
    requests = wire(monkeypatch, Reply(b"", 302, target))
    with pytest.raises(urllib.error.HTTPError) as caught:
        newsletters.fetch_x(TOKEN, SEARCH_PATH, {})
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
        newsletters.fetch_x(TOKEN, SEARCH_PATH, {})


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
            newsletters.fetch_x(TOKEN, SEARCH_PATH, {})
    finally:
        release.set()


def test_lookup_goes_to_x_with_the_token(monkeypatch):
    requests = wire(monkeypatch, Reply(b'{"data": []}'))
    newsletters.fetch_x(TOKEN, USERS_PATH, {"usernames": "a,b"})
    parts = urlsplit(requests[0].full_url)
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == "https://api.x.com/2/users/by"
    assert parse_qs(parts.query) == {"usernames": ["a,b"]}
    assert requests[0].get_header("Authorization") == f"Bearer {TOKEN}"


# account ids


def test_first_run_looks_up_every_handle_and_the_second_none(tmp_path, capsys, monkeypatch):
    answer_token(monkeypatch)
    calls = serve(monkeypatch, found(), found())
    posts(tmp_path, capsys)
    assert calls.lookups == [{"usernames": "alexexample,samexample"}]
    assert newsletters.posts_state()["ids"] == IDS
    posts(tmp_path, capsys)
    assert len(calls.lookups) == 1 and len(calls) == 2


def test_ids_are_saved_before_the_search(tmp_path, capsys, monkeypatch):
    answer_token(monkeypatch)
    calls = serve(monkeypatch, http_error(500))
    posts(tmp_path, capsys)
    assert len(calls.lookups) == 1 and newsletters.posts_state()["ids"] == IDS


def test_new_person_is_the_only_one_looked_up(tmp_path, capsys, monkeypatch):
    save_state(ids={"alexexample": ALEX})
    answer_token(monkeypatch)
    calls = serve(monkeypatch, found(post(1, author=SAM)))
    assert posts(tmp_path, capsys)["items"] == 1
    assert calls.lookups == [{"usernames": "samexample"}]
    assert newsletters.posts_state()["ids"] == IDS


def test_handle_case_may_differ_from_x(tmp_path, capsys, monkeypatch):
    answer_token(monkeypatch)
    accounts = {"samexample": (SAM, "SAMexample")}
    calls = serve(monkeypatch, found(post(1, author=SAM)), found(), accounts=accounts)
    config = write_config(tmp_path, people=[("Sam Example", "SamExample")])
    posts(tmp_path, capsys, config)
    assert rows(tmp_path)[0]["source"] == "Sam Example" and errors(tmp_path) == []
    assert newsletters.posts_state()["ids"] == {"samexample": SAM}
    posts(tmp_path, capsys, config)
    assert len(calls.lookups) == 1


def test_one_account_not_found(tmp_path, capsys, monkeypatch):
    answer_token(monkeypatch)
    calls = serve(monkeypatch, found(post(1)), accounts={"alexexample": ACCOUNTS["alexexample"]})
    assert posts(tmp_path, capsys) == {"people": 2, "read": 1, "items": 1}
    assert errors(tmp_path) == [NOT_FOUND_SAM]
    assert calls[0]["query"] == "(from:alexexample) -is:retweet -is:reply"
    assert newsletters.posts_state()["ids"] == {"alexexample": ALEX}


def test_not_found_line_stays_when_the_search_fails(tmp_path, capsys, monkeypatch):
    answer_token(monkeypatch)
    serve(monkeypatch, http_error(500), accounts={"alexexample": ACCOUNTS["alexexample"]})
    posts(tmp_path, capsys)
    assert errors(tmp_path) == [NOT_FOUND_SAM, "X: posts not read (HTTP 500)"]


def test_no_account_found_makes_no_search(tmp_path, capsys, monkeypatch):
    answer_token(monkeypatch)
    calls = serve(monkeypatch, accounts={})
    assert posts(tmp_path, capsys) == {"people": 2, "read": 0, "items": 0}
    assert calls == [] and errors(tmp_path) == ["X: account not found: Alex Example", NOT_FOUND_SAM]
    assert report(tmp_path)["newest"] is None
    assert newsletters.posts_state()["read"] == 0


@pytest.mark.parametrize("reply, line", [
    (http_error(403), "X: posts not read (HTTP 403)"),
    (OSError("secret text"), "X: posts not read"),
    (ValueError("secret text"), "X: posts not read"),
    ({"data": "secret text"}, "X: posts not read"),
    ({"title": "secret text"}, "X: posts not read"),
], ids=["403", "network", "unreadable", "data-not-a-list", "no-data-no-errors"])
def test_failed_lookup_stops_the_step(tmp_path, capsys, monkeypatch, reply, line):
    kept = mail_and_feed_rows(tmp_path)
    save_state(read=5)
    answer_token(monkeypatch)
    calls = serve(monkeypatch, lookup=reply)
    assert posts(tmp_path, capsys) == {"people": 2, "read": 0, "items": 0}
    assert calls == [] and errors(tmp_path) == [line] and rows(tmp_path) == kept
    assert newsletters.posts_state()["read"] == 5 and newsletters.posts_state()["ids"] == {}


def test_removed_person_is_not_matched(tmp_path, capsys, monkeypatch):
    save_state(ids=IDS)
    answer_token(monkeypatch)
    calls = serve(monkeypatch, found(post(1, author=SAM), post(2)))
    assert posts(tmp_path, capsys, write_config(tmp_path, people=PEOPLE[:1]))["items"] == 1
    assert calls.lookups == [] and errors(tmp_path) == [UNUSABLE]
    assert rows(tmp_path)[0]["source"] == "Alex Example"


# newest


def test_newest_counts_posts_already_known_or_done(tmp_path, capsys, monkeypatch):
    urls = [f"https://x.com/alexexample/status/{post(n)['id']}" for n in (1, 2)]
    newsletters.seen_path().parent.mkdir(parents=True)
    newsletters.seen_path().write_text(json.dumps({"version": 1, "items": {
        urls[1]: {"date": "2026-12-24", "tries": 1, "done": True}}}))
    answer_token(monkeypatch)
    serve(monkeypatch, found(post(2), post(1)))
    assert posts(tmp_path, capsys, known=[urls[0]])["items"] == 0
    assert report(tmp_path)["newest"] == post(2)["id"]


def test_newest_counts_a_dropped_post(tmp_path, capsys, monkeypatch):
    answer_token(monkeypatch)
    serve(monkeypatch, found(post(9, author=OTHER), post(1)))
    posts(tmp_path, capsys)
    assert report(tmp_path)["newest"] == post(9)["id"]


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
    serve(monkeypatch, found(post(1)), http_error(500), http_error(500))
    posts(tmp_path, capsys)
    if stop == "cap":
        save_state(read=60)
    elif stop == "token":
        answer_token(monkeypatch, code=44)
    posts(tmp_path, capsys)
    assert rows(tmp_path) == kept
    assert report(tmp_path)["clean"] is True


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
    serve(monkeypatch, found(post(1, text="UNIQUE WORDS"), post(2, author=OTHER, text="UNIQUE WORDS")))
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


def test_lookup_id_that_is_not_digits_is_not_saved(tmp_path, capsys, monkeypatch):
    answer_token(monkeypatch)
    serve(monkeypatch, found(), accounts={**ACCOUNTS, "samexample": ("abc", "samexample")})
    posts(tmp_path, capsys)
    assert newsletters.posts_state()["ids"] == {"alexexample": ALEX}
    assert errors(tmp_path) == [NOT_FOUND_SAM]


# posts through the whole run

MARK = "MARKERTEXT"
CLEAN_FAILED = "X: old post text could not be removed"


class PostPipe(Pipe):
    """The feed and mail pipe with one configured person."""

    def __init__(self, tmp_path, capsys, monkeypatch):
        super().__init__(tmp_path, capsys, monkeypatch)
        with self.config.open("a") as fh:
            fh.write(people_toml(PEOPLE[:1]))
        answer_token(monkeypatch)

    def posts(self, *found_posts, **meta):
        serve(self.monkeypatch, found(*found_posts, **meta))
        return posts(self.tmp, self.capsys, self.config)

    def post_ids(self):
        """Candidate id by post id."""
        by_url = {c["url"].rsplit("/", 1)[-1]: c["id"] for c in self.candidates() if c["source_type"] == "post"}
        return by_url

    def scores(self, scores, reason="Worth a look"):
        return self.write("triage-1.json", {"schema": "cta.monitor.newsletters.triage", "version": 1, "scores": [
            {"id": i, "needs": [{"need_id": "n1", "score": s}], "reason": reason} for i, s in scores.items()]})

    def picked(self, *found_posts, reason="Worth a look"):
        """Posts read, deduped and all shortlisted. Returns candidate ids in the given order, and the triage."""
        self.posts(*found_posts)
        self.dedupe()
        ids = [self.post_ids()[p["id"]] for p in found_posts]
        triage = self.scores({i: 9 for i in ids}, reason)
        self.shortlist(triage)
        return ids, triage

    def settle(self, triage, fits=()):
        self.merge(fits)
        self.stored()
        return self.seen_ok([triage], fits)

    def holding(self):
        """The run files that hold post text."""
        return sorted(p.name for p in self.out.rglob("*") if p.is_file() and MARK in p.read_text())


@pytest.fixture
def pipe(tmp_path, capsys, monkeypatch):
    return PostPipe(tmp_path, capsys, monkeypatch)


def newest_saved():
    return newsletters.posts_state()["newest"]


def test_shortlist_writes_the_read_file_from_the_blurb(pipe):
    pipe.posts(post(1, text=MARK))
    pipe.dedupe()
    [id_] = pipe.post_ids().values()
    code, out, err = run(["shortlist", "--run", str(pipe.tmp / "run"), "--index", str(pipe.idx), "--known",
                          str(pipe.tmp / "known.json"), "--triage", pipe.scores({id_: 9})], pipe.capsys)
    assert code == 0, err
    assert "Post by Alex Example" in out and MARK not in out + err
    read = json.loads((pipe.out / f"read-{id_}.json").read_text())
    assert read["technique"] == MARK and read["id"] == id_ and read["repo_url"] is None


@pytest.mark.parametrize("reason, title", [("Worth a look", "Worth a look"), ("", "Post by Alex Example"),
                                           ("  ", "Post by Alex Example")])
def test_merge_titles_a_post_with_the_triage_reason(pipe, reason, title):
    pipe.posts(post(1, text=MARK), next_token="more")
    pipe.dedupe()
    [id_] = pipe.post_ids().values()
    pipe.shortlist(pipe.scores({id_: 9}, reason))
    envelope = pipe.merge([pipe.fit(id_)])
    assert [i["title"] for i in envelope["items"]] == [title]
    assert envelope["errors"] == [MORE]
    [article] = pipe.articles()
    assert (article["title"], article["source_type"], article["source"]) == (title, "post", "Alex Example")
    assert MARK not in (pipe.out / "articles.json").read_text() + json.dumps(envelope)


def test_seen_twice_gives_the_same_seen_file_and_place(pipe):
    first, second = post(1, text=MARK), post(2, text=MARK)
    ids, triage = pipe.picked(first, second)
    fits = [pipe.fit(ids[0])]
    assert pipe.settle(triage, fits) == {"done": 1, "retry": 1}
    before = (newsletters.seen_path().read_text(), newsletters.posts_state())
    assert before[1]["newest"] == str(int(second["id"]) - 1)
    assert pipe.seen_ok([triage], fits) == {"done": 1, "retry": 1}
    assert (newsletters.seen_path().read_text(), newsletters.posts_state()) == before


def test_place_moves_to_newest_when_nothing_is_left_to_retry(pipe):
    first, second = post(1), post(2)
    ids, triage = pipe.picked(first, second)
    assert pipe.settle(triage, [pipe.fit(i) for i in ids]) == {"done": 2, "retry": 0}
    assert newest_saved() == second["id"]
    assert newsletters.posts_state()["ids"] == {"alexexample": ALEX}


def test_place_moves_to_below_the_lowest_post_to_retry(pipe):
    first, second, third = post(1), post(2), post(3)
    ids, triage = pipe.picked(third, second, first)
    assert pipe.settle(triage, [pipe.fit(ids[2])]) == {"done": 1, "retry": 2}
    assert newest_saved() == str(int(second["id"]) - 1)


@pytest.mark.parametrize("fitted", [True, False])
def test_place_never_moves_back(pipe, fitted):
    ids, triage = pipe.picked(post(1))
    later = str(int(post(1)["id"]) + 100)
    newsletters.write_posts_state({**newsletters.posts_state(), "newest": later})
    pipe.settle(triage, [pipe.fit(ids[0])] if fitted else [])
    assert newest_saved() == later


def test_place_is_compared_as_a_number(pipe):
    ids, triage = pipe.picked(post(1))
    newsletters.write_posts_state({**newsletters.posts_state(), "newest": "9"})
    pipe.settle(triage, [pipe.fit(ids[0])])
    assert newest_saved() == post(1)["id"]


def test_place_moves_when_every_post_was_already_done(pipe):
    newsletters.seen_path().parent.mkdir(parents=True, exist_ok=True)
    key = f"https://x.com/alexexample/status/{post(1)['id']}"
    newsletters.seen_path().write_text(json.dumps(
        {"version": 1, "items": {key: {"date": TODAY, "tries": 1, "done": True}}}))
    assert pipe.posts(post(1))["items"] == 0
    pipe.dedupe()
    triage = pipe.scores({})
    pipe.shortlist(triage)
    pipe.settle(triage)
    assert newest_saved() == post(1)["id"]


def test_place_stays_when_the_articles_are_not_stored(pipe):
    ids, triage = pipe.picked(post(1, text=MARK))
    fits = [pipe.fit(ids[0])]
    pipe.merge(fits)
    code, _, _ = pipe.seen([triage], fits)
    assert code == 2 and newest_saved() is None
    assert not newsletters.seen_path().exists() and pipe.holding()


def one_waiting(pipe):
    """Eleven posts with one score, so one is left waiting. Returns the found posts, its candidate id, its
    post id, the fits of the other ten and the triage reply."""
    found_posts = [post(n, text=MARK) for n in range(1, 12)]
    ids, triage = pipe.picked(*found_posts)
    [waiting] = json.loads((pipe.out / "shortlist.json").read_text())["waiting"]
    post_id = found_posts[ids.index(waiting)]["id"]
    return found_posts, waiting, post_id, [pipe.fit(i) for i in ids if i != waiting], triage


def test_waiting_post_gets_no_read_file(pipe):
    _, waiting, _, _, _ = one_waiting(pipe)
    assert not (pipe.out / f"read-{waiting}.json").exists()
    assert len(list(pipe.out.glob("read-*.json"))) == 10


def test_waiting_post_holds_the_saved_place(pipe):
    _, _, post_id, fits, triage = one_waiting(pipe)
    assert pipe.settle(triage, fits) == {"done": 10, "retry": 1}
    assert newest_saved() == str(int(post_id) - 1)


def test_place_moves_on_after_the_third_day(pipe):
    found_posts, _, post_id, fits, triage = one_waiting(pipe)
    pipe.settle(triage, fits)
    pipe.seen_ok([triage], fits, now="2026-12-26T06:00:00+00:00")
    assert newest_saved() == str(int(post_id) - 1)
    assert pipe.seen_ok([triage], fits, now="2026-12-27T06:00:00+00:00") == {"done": 11, "retry": 0}
    assert newest_saved() == found_posts[-1]["id"]


def test_null_newest_does_not_open_the_state_file(pipe, monkeypatch):
    pipe.posts()
    pipe.dedupe()
    triage = pipe.scores({})
    pipe.shortlist(triage)
    pipe.merge()

    def refuse(*_args):
        raise AssertionError("the state file was opened")

    monkeypatch.setattr(newsletters, "posts_state", refuse)
    monkeypatch.setattr(newsletters, "write_posts_state", refuse)
    pipe.seen_ok([triage])


def test_seen_settles_then_moves_the_place_then_scrubs(pipe, monkeypatch):
    ids, triage = pipe.picked(post(1))
    fits = [pipe.fit(ids[0])]
    pipe.merge(fits)
    pipe.stored()
    order = []
    for name in ("write_seen", "write_posts_state", "scrub_posts"):
        real = getattr(newsletters, name)
        monkeypatch.setattr(newsletters, name,
                            lambda *a, name=name, real=real: (order.append(name), real(*a)))
    pipe.seen_ok([triage], fits)
    assert order == ["write_seen", "write_posts_state", "scrub_posts"]


@pytest.mark.parametrize("broken", ["read", "write"])
def test_state_file_failure_still_exits_0_and_scrubs(pipe, monkeypatch, broken):
    ids, triage = pipe.picked(post(1, text=MARK))
    if broken == "read":
        newsletters.posts_state_path().write_text("{")
    else:
        def fail(_state):
            raise OSError("disk full")

        monkeypatch.setattr(newsletters, "write_posts_state", fail)
    assert pipe.settle(triage, [pipe.fit(ids[0])]) == {"done": 1, "retry": 0}
    assert seen_keys() and pipe.holding() == []
    if broken == "read":
        assert newsletters.posts_state_path().read_text() == "{"


def seen_keys():
    return list(newsletters.load_seen())


def test_failed_scrub_exits_0_and_stays_not_clean(pipe, monkeypatch):
    ids, triage = pipe.picked(post(1, text=MARK))
    real = newsletters.replace_file

    def fail(path, text):
        if path.name == "candidates.json":
            raise OSError("disk full")
        real(path, text)

    monkeypatch.setattr(newsletters, "replace_file", fail)
    assert pipe.settle(triage, [pipe.fit(ids[0])]) == {"done": 1, "retry": 0}
    assert seen_keys() and newest_saved() == post(1)["id"]
    assert report(pipe.tmp)["clean"] is False and pipe.holding()
    monkeypatch.setattr(newsletters, "replace_file", real)
    newsletters.scrub_posts(pipe.out)
    assert report(pipe.tmp)["clean"] is True and pipe.holding() == []


def test_no_post_text_is_left_after_seen(pipe):
    pipe.posts(post(1, text=MARK + " one"), post(2, text=MARK + " two"))
    pipe.feeds("feed")
    pipe.mail("Title mail", "https://example.org/mail")
    pipe.dedupe()
    posted = pipe.post_ids()
    others = {c["source_type"]: c["id"] for c in pipe.candidates() if c["source_type"] != "post"}
    pipe.enrich(others["feed"])
    triage = pipe.scores({**{i: 9 for i in posted.values()}, **{i: 8 for i in others.values()}})
    pipe.shortlist(triage)
    pipe.read(others["newsletter"])
    batches = sorted(pipe.out.glob("batch-*.json"))
    assert {"items.jsonl", "candidates.json", batches[0].name} <= set(pipe.holding())
    fits = [pipe.fit(i) for i in (*posted.values(), *others.values())]
    pipe.merge(fits)
    pipe.stored()

    def kept():
        files = [pipe.out / "candidates.json", *batches]
        found_rows = [r for f in files for r in json.loads(f.read_text())["candidates"]] + rows(pipe.tmp)
        return [r for r in found_rows if r.get("source_type") != "post"], len(found_rows)

    before = kept()
    reads = {i: (pipe.out / f"read-{i}.json").read_text() for i in others.values()}
    pipe.seen_ok([triage], fits)
    assert pipe.holding() == []
    assert kept() == before
    assert {i: (pipe.out / f"read-{i}.json").read_text() for i in others.values()} == reads
    assert not any((pipe.out / f"read-{i}.json").exists() for i in posted.values())
    assert [r["blurb"] for r in rows(pipe.tmp) if r.get("source_type") == "post"] == ["", ""]
    assert report(pipe.tmp)["clean"] is True and report(pipe.tmp)["newest"] == post(2)["id"]


def test_rerun_with_the_cap_reached_leaves_no_post_text(pipe):
    pipe.picked(post(1, text=MARK))
    assert pipe.holding()
    save_state(read=60)
    pipe.posts()
    assert pipe.holding() == [] and report(pipe.tmp)["clean"] is True and errors(pipe.tmp) == [LIMIT]


def test_failed_removal_in_the_own_folder_stops_the_read(pipe, monkeypatch):
    [id_], _ = pipe.picked(post(1, text=MARK))
    before = (pipe.out / "items.jsonl").read_text()
    real = Path.unlink

    def stuck(path, *args, **kwargs):
        if path.name == f"read-{id_}.json":
            raise OSError("not permitted")
        real(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", stuck)
    token_reads = answer_token(monkeypatch)
    calls = serve(monkeypatch)
    assert posts(pipe.tmp, pipe.capsys, pipe.config) == {"people": 1, "read": 0, "items": 0}
    assert calls == [] and calls.lookups == [] and token_reads == []
    assert report(pipe.tmp) == {"errors": [CLEAN_FAILED], "newest": None, "clean": False}
    assert (pipe.out / "items.jsonl").read_text() == before

    monkeypatch.setattr(Path, "unlink", real)
    pipe.dedupe()
    answer_token(monkeypatch)
    pipe.posts()
    assert pipe.holding() == [] and report(pipe.tmp)["clean"] is True


def test_damaged_seen_file_with_only_mail_still_exits_0(pipe):
    pipe.posts()
    pipe.mail("Title mail", "https://example.org/mail")
    pipe.dedupe()
    triage = pipe.scores({})
    pipe.shortlist(triage)
    pipe.merge()
    pipe.stored()
    newsletters.seen_path().parent.mkdir(parents=True, exist_ok=True)
    newsletters.seen_path().write_text("{")
    assert pipe.seen_ok([triage]) == {"done": 0, "retry": 0}


# removing post text


def old_run(name, clean=False):
    """An earlier run folder that stopped before `seen`, with every file that can hold post text."""
    out = newsletters.monitor_newsletters_dir().parent / "runs" / name / "newsletters"
    out.mkdir(parents=True)
    row = {"id": "aaaaaaaaaaaa", "source_type": "post", "blurb": MARK}
    newsletters.write_json_lines(out / "items.jsonl", [row])
    newsletters.write_candidates(out, [row])
    (out / "read-aaaaaaaaaaaa.json").write_text(json.dumps({"technique": MARK}))
    newsletters.write_json_file(out / "posts.json", {"errors": ["old"], "newest": "5", "clean": clean})
    return out


def holds(out):
    return any(MARK in p.read_text() for p in out.rglob("*") if p.is_file())


def clean_of(out):
    return json.loads((out / "posts.json").read_text())


def test_posts_removes_the_text_of_old_runs_with_no_people(tmp_path, capsys, monkeypatch):
    dead, done = old_run("2026-12-24-0600"), old_run("2026-12-23-0600", clean=True)
    config = write_config(tmp_path, 'senders = ["a@example.com"]\n', people=[])
    posts(tmp_path, capsys, config)
    assert not holds(dead) and not (dead / "read-aaaaaaaaaaaa.json").exists()
    assert clean_of(dead) == {"errors": ["old"], "newest": "5", "clean": True}
    assert holds(done) and errors(tmp_path) == []


def test_one_old_run_that_cannot_be_cleaned_does_not_stop_the_others(tmp_path, capsys, monkeypatch):
    stuck, stuck_too, dead = old_run("a"), old_run("b"), old_run("c")
    for out in (stuck, stuck_too):
        (out / "read-aaaaaaaaaaaa.json").unlink()
        (out / "read-aaaaaaaaaaaa.json").mkdir()  # cannot be unlinked
    answer_token(monkeypatch)
    calls = serve(monkeypatch, found(post(1)))
    assert posts(tmp_path, capsys)["items"] == 1
    assert len(calls) == 1 and [r["post_id"] for r in rows(tmp_path)] == [post(1)["id"]]
    assert errors(tmp_path) == [CLEAN_FAILED]
    assert not holds(dead) and clean_of(stuck)["clean"] is False


def test_scrub_is_safe_to_repeat(tmp_path):
    out = old_run("a")
    newsletters.scrub_posts(out)
    first = {p.name: p.read_text() for p in out.iterdir()}
    newsletters.scrub_posts(out)
    assert {p.name: p.read_text() for p in out.iterdir()} == first
    assert not holds(out)


@pytest.mark.parametrize("missing", ["items.jsonl", "candidates.json"])
def test_scrub_with_a_file_missing(tmp_path, missing):
    out = old_run("a")
    (out / missing).unlink()
    newsletters.scrub_posts(out)
    assert not holds(out) and not (out / missing).exists() and clean_of(out)["clean"] is True


@pytest.mark.parametrize("name", ["items.jsonl", "candidates.json", "batch-1.json"])
def test_scrub_removes_text_cut_off_by_a_stopped_write(tmp_path, name):
    out = old_run("a")
    (out / name).write_text((out / name).read_text().split(MARK)[0] + MARK)
    newsletters.scrub_posts(out)
    assert not holds(out) and clean_of(out)["clean"] is True


def test_stopped_scrub_leaves_clean_false(tmp_path, monkeypatch):
    out = old_run("a")
    real = newsletters.replace_file

    def stop(path, text):
        if path.name.startswith("batch-"):
            raise KeyboardInterrupt
        real(path, text)

    monkeypatch.setattr(newsletters, "replace_file", stop)
    with pytest.raises(KeyboardInterrupt):
        newsletters.scrub_posts(out)
    assert holds(out) and clean_of(out)["clean"] is False


# Final review: a quiet week and a state file that cannot be written.


def test_quiet_week_adds_no_line(tmp_path, capsys, monkeypatch):
    save_state(newest=snowflake(ago(days=8)))
    answer_token(monkeypatch)
    serve(monkeypatch, found())
    posts(tmp_path, capsys)
    assert errors(tmp_path) == []


@pytest.mark.parametrize("good_writes", [0, 1, 2])
def test_unwritable_state_file_is_one_line(tmp_path, capsys, monkeypatch, good_writes):
    answer_token(monkeypatch)
    serve(monkeypatch, found(post()))
    real, writes = newsletters.write_posts_state, []

    def write(state):
        writes.append(state)
        if len(writes) > good_writes:
            raise OSError("disk full")
        real(state)

    monkeypatch.setattr(newsletters, "write_posts_state", write)
    posts(tmp_path, capsys)
    assert errors(tmp_path) == ["X: posts not read (cannot write posts.json)"]
    assert rows(tmp_path) == []
    assert report(tmp_path)["newest"] is None
    assert len(writes) == good_writes + 1



# threads

ROOT = post(1, text="first")
NO_ROOM = "X: daily post limit reached, threads not read"
FAILED = "X: threads not read"
CUT = "X: some threads may be cut short by the daily limit"
TOO_LONG = "X: threads not read for some people (the search is too long)"


def reply(n, parent, author=ALEX, text=None, root=ROOT, **over):
    """The author's post number `n`, answering `parent` in the conversation of `root`."""
    fields = {"conversation_id": root["id"], "referenced_posts": [{"type": "replied_to", "id": parent["id"]}]}
    return post(n, author, f"part {n}" if text is None else text, **{**fields, **over})


def threaded(tmp_path, capsys, monkeypatch, *replies, firsts=(ROOT,), included=None, config=None, **meta):
    """One run that finds `firsts`, then `replies` to them. Returns the calls."""
    answer_token(monkeypatch)
    answer = found(*replies, **meta)
    if included is not None:
        answer["includes"] = {"posts": included}
    calls = serve(monkeypatch, found(*firsts), threads=[answer])
    posts(tmp_path, capsys, config)
    return calls


def blurbs(tmp_path):
    return [r["blurb"] for r in rows(tmp_path)]


def test_thread_joins_the_first_post(tmp_path, capsys, monkeypatch):
    second = reply(2, ROOT)
    threaded(tmp_path, capsys, monkeypatch, reply(4, ROOT), reply(3, second), second)
    assert blurbs(tmp_path) == ["first part 2 part 3 part 4"]
    assert len(rows(tmp_path)) == 1 and rows(tmp_path)[0]["post_id"] == ROOT["id"]
    assert errors(tmp_path) == []


def test_thread_search(tmp_path, capsys, monkeypatch):
    other = post(2, author=SAM, text="other")
    calls = threaded(tmp_path, capsys, monkeypatch, firsts=(other, ROOT))
    [params] = calls.threads
    assert params == {"query": "(from:alexexample to:alexexample) OR (from:samexample to:samexample)",
                      "max_results": "19", "sort_order": "recency", "start_time": calls[0]["start_time"],
                      "post.fields": "author_id,conversation_id,created_at,note_post",
                      "expansions": "referenced_posts"}


def test_thread_search_asks_only_for_authors_of_new_rows(tmp_path, capsys, monkeypatch):
    saved = snowflake(ago(hours=2))
    save_state(newest=saved)
    calls = threaded(tmp_path, capsys, monkeypatch, firsts=(post(1, author=SAM),))
    assert calls.threads[0]["query"] == "(from:samexample to:samexample)"
    assert calls.threads[0]["since_id"] == saved and "start_time" not in calls.threads[0]


@pytest.mark.parametrize("known", [False, True])
def test_no_thread_search_when_no_row_is_new(tmp_path, capsys, monkeypatch, known):
    answer_token(monkeypatch)
    calls = serve(monkeypatch, found(ROOT) if known else found())
    posts(tmp_path, capsys, known=[f"https://x.com/alexexample/status/{ROOT['id']}"] if known else [])
    assert calls.threads == []


@pytest.mark.parametrize("left_out", [
    reply(3, ROOT, conversation_id="999"),
    reply(3, ROOT, author=SAM),
    reply(3, post(9, author=OTHER)),
    reply(3, ROOT, referenced_posts=None),
    reply(3, ROOT, referenced_posts=[{"type": "quoted", "id": ROOT["id"]}]),
    reply(3, ROOT, referenced_posts="secret text"),
    reply(3, ROOT, referenced_posts=["secret text", {"type": "replied_to", "id": ["1"]}]),
    reply(3, ROOT, text=7),
    reply(3, ROOT, author_id=[ALEX]),
    reply(3, ROOT, conversation_id={}),
    reply(3, ROOT, id=None),
    reply(3, ROOT, id="x1"),
    "secret text",
], ids=["conversation", "author", "no-parent-here", "no-reference", "quoted-only", "references-not-a-list",
        "bad-reference", "text", "author-type", "conversation-type", "no-id", "id-shape", "not-a-dict"])
def test_reply_left_out(tmp_path, capsys, monkeypatch, left_out):
    threaded(tmp_path, capsys, monkeypatch, reply(2, ROOT), left_out)
    assert blurbs(tmp_path) == ["first part 2"] and errors(tmp_path) == []


def test_answer_to_another_person_and_what_follows_it_are_left_out(tmp_path, capsys, monkeypatch):
    theirs = reply(3, ROOT, author=OTHER)
    answer = reply(4, theirs)
    threaded(tmp_path, capsys, monkeypatch, reply(2, ROOT), reply(5, answer), included=[answer])
    assert blurbs(tmp_path) == ["first part 2"]


def test_parent_that_only_the_expansion_returned(tmp_path, capsys, monkeypatch):
    second = reply(2, ROOT)
    threaded(tmp_path, capsys, monkeypatch, reply(3, second), included=[ROOT, second])
    assert blurbs(tmp_path) == ["first part 2 part 3"]


@pytest.mark.parametrize("includes", ["secret text", {"posts": "secret text"}, {"posts": [7]}])
def test_damaged_includes_keep_the_replies(tmp_path, capsys, monkeypatch, includes):
    answer_token(monkeypatch)
    serve(monkeypatch, found(ROOT), threads=[{**found(reply(2, ROOT)), "includes": includes}])
    posts(tmp_path, capsys)
    assert blurbs(tmp_path) == ["first part 2"]


def test_each_thread_goes_to_its_own_post(tmp_path, capsys, monkeypatch):
    other = post(2, author=SAM, text="other")
    threaded(tmp_path, capsys, monkeypatch, reply(3, ROOT), reply(4, other, author=SAM, root=other),
             firsts=(other, ROOT))
    assert blurbs(tmp_path) == ["other part 4", "first part 3"]


def test_at_most_25_replies_join(tmp_path, capsys, monkeypatch):
    threaded(tmp_path, capsys, monkeypatch, *(reply(n, ROOT) for n in range(27, 1, -1)))
    assert blurbs(tmp_path) == [" ".join(["first", *(f"part {n}" for n in range(2, 27))])]


def test_thread_text_is_cut_at_12000_characters(tmp_path, capsys, monkeypatch):
    long = reply(2, ROOT, text="short", note_post={"text": "a &amp;\n\n" + "x" * 5000})
    threaded(tmp_path, capsys, monkeypatch, long, reply(3, long, text="y" * 8000))
    [blurb] = blurbs(tmp_path)
    assert len(blurb) == 12000 and blurb.startswith("first a & xxx") and blurb.endswith("yyy")


@pytest.mark.parametrize("read, asked", [(29, "10"), (30, None)])
def test_thread_search_needs_30_left(tmp_path, capsys, monkeypatch, read, asked):
    save_state(read=read)
    calls = threaded(tmp_path, capsys, monkeypatch)
    assert [p["max_results"] for p in calls.threads] == ([asked] if asked else [])
    assert errors(tmp_path) == ([] if asked else [NO_ROOM]) and blurbs(tmp_path) == ["first"]


def thread_count(tmp_path, capsys, monkeypatch, answer):
    """The day's count before and after the search for threads."""
    answer_token(monkeypatch)
    during = []

    def fake(_token, path, params):
        if path == USERS_PATH:
            return users(params, ACCOUNTS)
        if "expansions" not in params:
            return found(ROOT)
        during.append(newsletters.posts_state()["read"])
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(newsletters, "fetch_x", fake)
    printed = posts(tmp_path, capsys)
    return during, newsletters.posts_state()["read"], printed["read"]


def test_thread_count_is_saved_at_its_highest_then_corrected(tmp_path, capsys, monkeypatch):
    second = reply(2, ROOT)
    answer = {**found(second, reply(3, second)), "includes": {"posts": [ROOT, second]}}
    # 1 first post, then at most 19 replies and two posts for each; 3 different posts came back
    assert thread_count(tmp_path, capsys, monkeypatch, answer) == ([58], 4, 4)


@pytest.mark.parametrize("answer, count, line", [
    (found(), 1, None),
    (http_error(429), 1, FAILED + " (HTTP 429)"),
    ({"errors": [{"title": "secret text"}]}, 1, FAILED),
    (TimeoutError("secret text"), 58, FAILED),
    (ValueError("secret text"), 58, FAILED),
    ({"data": "secret text"}, 58, FAILED),
], ids=["empty", "status", "errors-only", "timeout", "unreadable", "data-not-a-list"])
def test_failed_thread_search_keeps_the_first_posts(tmp_path, capsys, monkeypatch, answer, count, line):
    during, after, _ = thread_count(tmp_path, capsys, monkeypatch, answer)
    assert during == [58] and after == count
    assert errors(tmp_path) == ([line] if line else []) and blurbs(tmp_path) == ["first"]
    assert report(tmp_path)["newest"] == ROOT["id"]


def test_thread_search_over_512_characters(tmp_path, capsys, monkeypatch):
    handles = [f"person_{n:08}" for n in range(12)]
    accounts = {h: (str(2000000 + n), h) for n, h in enumerate(handles)}
    firsts = [post(n + 1, author=accounts[h][0]) for n, h in enumerate(handles)]
    answer_token(monkeypatch)
    calls = serve(monkeypatch, found(*reversed(firsts)), accounts=accounts)
    posts(tmp_path, capsys, write_config(tmp_path, people=[(h, h) for h in handles]))
    query = calls.threads[0]["query"]
    fitted = [h for h in handles if f"from:{h} " in query]
    assert len(query) <= 512 and fitted == handles[:len(fitted)] and 0 < len(fitted) < 12
    assert len(query) + len(f" OR (from:{handles[len(fitted)]} to:{handles[len(fitted)]})") > 512
    assert errors(tmp_path) == [TOO_LONG]


def test_no_thread_text_is_left_after_seen(pipe):
    serve(pipe.monkeypatch, found(ROOT), threads=[found(reply(2, ROOT, text=MARK))])
    posts(pipe.tmp, pipe.capsys, pipe.config)
    pipe.dedupe()
    [id_] = pipe.post_ids().values()
    triage = pipe.scores({id_: 9})
    pipe.shortlist(triage)
    assert {"items.jsonl", "candidates.json", f"read-{id_}.json"} <= set(pipe.holding())
    pipe.settle(triage, [pipe.fit(id_)])
    assert pipe.holding() == []


# threads over more than one page

CUT_SHORT = "X: some threads may be cut short"
LONG_ENTITY = "&#" + "1" * 5000 + ";"


def chain(*numbers):
    """The author's replies `numbers`, each answering the one before, the first answering the first post."""
    out, parent = {}, ROOT
    for n in numbers:
        out[n] = parent = reply(n, parent)
    return out


def paged(tmp_path, capsys, monkeypatch, *pages, config=None):
    """One run that finds the first post, then these pages of replies. Returns the calls, with the day's count
    at each search for threads in `calls.counts`."""
    answer_token(monkeypatch)
    calls, queue = Calls(), list(pages)
    calls.counts = []

    def fake(_token, path, params):
        if path == USERS_PATH:
            return users(params, ACCOUNTS)
        if "expansions" not in params:
            return found(ROOT)
        calls.threads.append(params)
        calls.counts.append(newsletters.posts_state()["read"])
        answer = queue.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(newsletters, "fetch_x", fake)
    calls.printed = posts(tmp_path, capsys, config)
    return calls


def page(*replies, token=None, included=()):
    answer = found(*replies, **({} if token is None else {"next_token": token}))
    return {**answer, "includes": {"posts": list(included)}} if included else answer


@pytest.mark.parametrize("cap", [31, 60, 99, 100])
@pytest.mark.parametrize("timeout_on", [None, 1, 2])
def test_replies_that_quote_never_pass_the_cap(tmp_path, capsys, monkeypatch, cap, timeout_on):
    answer_token(monkeypatch)
    made = []

    def fake(_token, path, params):
        if path == USERS_PATH:
            return users(params, ACCOUNTS)
        if "expansions" not in params:
            return found(ROOT)
        made.append(int(params["max_results"]))
        if len(made) == timeout_on:
            raise TimeoutError("slow")
        replies, extra = [], []
        for n in range(made[-1]):
            base = 100 * len(made) + n
            parent, quoted = post(1000 + base), post(5000 + base, author=OTHER)
            replies.append(reply(base, parent, referenced_posts=[
                {"type": "replied_to", "id": parent["id"]}, {"type": "quoted", "id": quoted["id"]}]))
            extra += [parent, quoted]
        return page(*replies, token=f"t{len(made)}", included=extra)

    monkeypatch.setattr(newsletters, "fetch_x", fake)
    posts(tmp_path, capsys, write_config(tmp_path, f"posts_per_day = {cap}\n"))
    assert made and newsletters.posts_state()["read"] <= cap


@pytest.mark.parametrize("count", [2, 3])
def test_thread_over_pages(tmp_path, capsys, monkeypatch, count):
    replies = chain(*range(2, 2 + count))
    newest_first = [replies[n] for n in sorted(replies, reverse=True)]
    pages = [page(r, token=None if i == count - 1 else f"t{i}", included=[ROOT])
             for i, r in enumerate(newest_first)]
    calls = paged(tmp_path, capsys, monkeypatch, *pages)
    assert blurbs(tmp_path) == [" ".join(["first", *(f"part {n}" for n in replies)])]
    assert len(calls.threads) == count and errors(tmp_path) == []
    assert calls.printed["read"] == newsletters.posts_state()["read"] == 2 + count


def test_next_page_parameters_and_counts(tmp_path, capsys, monkeypatch):
    r = chain(2, 3, 4)
    calls = paged(tmp_path, capsys, monkeypatch, page(r[4], r[3], token="Ab_-9", included=[ROOT]),
                  page(r[2], r[3]))
    first, second = calls.threads
    assert second == {**first, "next_token": "Ab_-9", "max_results": "18"}
    # 1 + 3 * 19, then 1 + 3 read on page 1 + 3 * 18; 4 different posts over both pages
    assert calls.counts == [58, 58] and newsletters.posts_state()["read"] == 5


def test_count_after_the_first_of_two_pages(tmp_path, capsys, monkeypatch):
    r = chain(2)
    calls = paged(tmp_path, capsys, monkeypatch, page(r[2], token="t1"),
                  page(*(reply(n, ROOT) for n in range(3, 13))))
    assert calls.counts == [58, 1 + 1 + 3 * 19]
    assert newsletters.posts_state()["read"] == 12


def test_a_page_left_when_under_30_remain_is_reported(tmp_path, capsys, monkeypatch):
    save_state(read=29)
    calls = paged(tmp_path, capsys, monkeypatch, page(reply(2, ROOT), token="t1"))
    assert len(calls.threads) == 1 and errors(tmp_path) == [CUT] and blurbs(tmp_path) == ["first part 2"]


@pytest.mark.parametrize("answer, suffix, high", [
    (http_error(503), " (HTTP 503)", False),
    (TimeoutError("secret text"), "", True),
    ({"data": "secret text"}, "", True),
    ({"errors": [{"title": "secret text"}]}, "", False),
], ids=["status", "timeout", "data-not-a-list", "errors-only"])
def test_failed_second_page_keeps_the_replies_read(tmp_path, capsys, monkeypatch, answer, suffix, high):
    r = chain(2, 3)
    calls = paged(tmp_path, capsys, monkeypatch, page(r[3], r[2], token="t1"), answer)
    assert blurbs(tmp_path) == ["first part 2 part 3"] and errors(tmp_path) == [CUT_SHORT + suffix]
    assert newsletters.posts_state()["read"] == (calls.counts[1] if high else 3)
    assert calls.counts[1] > 3


@pytest.mark.parametrize("token", ["", "a b", "x" * 201, 7, ["t"], "t1\n"])
def test_bad_next_token_ends_the_pages(tmp_path, capsys, monkeypatch, token):
    answer = found(reply(2, ROOT), next_token=token)
    calls = paged(tmp_path, capsys, monkeypatch, answer)
    assert len(calls.threads) == 1 and errors(tmp_path) == [CUT] and blurbs(tmp_path) == ["first part 2"]


def test_next_token_of_200_characters_is_followed(tmp_path, capsys, monkeypatch):
    calls = paged(tmp_path, capsys, monkeypatch, page(reply(2, ROOT), token="x" * 200), page(reply(3, ROOT)))
    assert len(calls.threads) == 2 and errors(tmp_path) == []


def test_repeated_token_ends_the_pages(tmp_path, capsys, monkeypatch):
    calls = paged(tmp_path, capsys, monkeypatch, page(reply(2, ROOT), token="t1"),
                  page(reply(3, ROOT), token="t1"))
    assert len(calls.threads) == 2 and errors(tmp_path) == [CUT]
    assert blurbs(tmp_path) == ["first part 2 part 3"]


@pytest.mark.parametrize("second", [page(token="t2"), page(reply(2, ROOT), token="t2")],
                         ids=["no-posts", "only-posts-already-returned"])
def test_page_with_nothing_new_ends_the_pages(tmp_path, capsys, monkeypatch, second):
    calls = paged(tmp_path, capsys, monkeypatch, page(reply(2, ROOT), token="t1"), second)
    assert len(calls.threads) == 2 and errors(tmp_path) == [CUT] and blurbs(tmp_path) == ["first part 2"]


# a failed state write, a very long entity, two parents


@pytest.mark.parametrize("failing, correction, searches", [
    (4, False, 0), (5, False, 1), (6, False, 1), (7, False, 2), (7, True, 2),
], ids=["before-page-1", "after-page-1", "before-page-2", "after-page-2", "after-a-refused-page-2"])
def test_failed_state_write_in_the_thread_step_keeps_the_first_posts(tmp_path, capsys, monkeypatch, failing,
                                                                     correction, searches):
    # the writes: the ids, the count before and after the main search, then before and after each page
    real, writes = newsletters.write_posts_state, []

    def write(state):
        writes.append(state)
        if len(writes) == failing:
            raise OSError("disk full")
        real(state)

    monkeypatch.setattr(newsletters, "write_posts_state", write)
    r = chain(2, 3)
    second = http_error(503) if correction else page(r[2])
    calls = paged(tmp_path, capsys, monkeypatch, page(r[3], token="t1"), second)
    assert len(writes) >= failing and len(calls.threads) == searches
    assert errors(tmp_path) == [FAILED] and blurbs(tmp_path) == ["first"]
    assert report(tmp_path)["newest"] == ROOT["id"]


def test_very_long_entity_drops_the_post(tmp_path, capsys, monkeypatch):
    answer_token(monkeypatch)
    serve(monkeypatch, found(post(2, text=LONG_ENTITY), ROOT))
    posts(tmp_path, capsys)
    assert blurbs(tmp_path) == ["first"] and errors(tmp_path) == [UNUSABLE]


def test_very_long_entity_drops_the_reply(tmp_path, capsys, monkeypatch):
    threaded(tmp_path, capsys, monkeypatch, reply(2, ROOT, text=LONG_ENTITY), reply(3, ROOT))
    assert blurbs(tmp_path) == ["first part 3"] and errors(tmp_path) == []


@pytest.mark.parametrize("second", ["root", "another"])
def test_reply_with_two_parents_is_left_out(tmp_path, capsys, monkeypatch, second):
    other = ROOT["id"] if second == "root" else post(9, author=OTHER)["id"]
    two = reply(3, ROOT, referenced_posts=[{"type": "replied_to", "id": ROOT["id"]},
                                           {"type": "replied_to", "id": other}])
    threaded(tmp_path, capsys, monkeypatch, reply(2, ROOT), two)
    assert blurbs(tmp_path) == ["first part 2"]
