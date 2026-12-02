import importlib.util
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

import pytest

import digest

CARRIERS = Path(__file__).resolve().parents[2] / "logistics" / "scripts" / "carriers.py"
NOW = "2026-12-02T06:00:00"
MB = 1024 * 1024


def row(**extra):
    base = {"uid": "u1", "recipient": "alex", "store": "Example Store", "carrier": "ups",
            "carrier_name": "UPS", "tracking_number": "1Z999AA10123456784",
            "url": "https://www.ups.com/track?tracknum=1Z999AA10123456784", "status": "in_transit",
            "status_detail": "On the way", "location": "Chicago", "eta": "2026-12-03",
            "eta_source": "carrier", "delivered_at": None, "last_event_at": "2026-12-02T01:00:00",
            "age_hours": 5, "flags": [], "refresh": "kept"}
    return {**base, **extra}


def scan(**extra):
    return {"schema": "cta.logistics.scan", "version": 1, "ok": True, "errors": [], "since": "2026-12-01T00:00:00",
            "mailboxes": [{"label": "main", "read": 3, "captured": 1, "updated": 0, "no_tracking": 2, "skipped": 0,
                           "archived": 0, "trashed": 0, "kept": 3, "reachable": True}], **extra}


def board(en_route=None, arrived=None, **extra):
    return {"schema": "cta.logistics.board", "version": 1, "ok": True, "errors": [], "now": NOW,
            "window_hours": 24, "en_route": [row()] if en_route is None else en_route,
            "arrived": [] if arrived is None else arrived, **extra}


def release(tag="v2.0.0", name="Two", url="https://github.com/acme/widget/releases/tag/v2.0.0"):
    return {"tag": tag, "name": name, "published_at": "2026-12-01T10:00:00Z", "url": url}


def releases(repos=None, **extra):
    repos = [{"repo": "acme/widget", "seeded": False, "new": [release()], "error": None}] if repos is None else repos
    return {"schema": "cta.monitor.releases", "version": 1, "ok": True, "errors": [], "repos": repos, **extra}


def write(tmp_path, name, content):
    path = tmp_path / name
    if content is None:
        return path
    path.write_text(content if isinstance(content, str) else json.dumps(content))
    return path


DEFAULT = object()


def render(tmp_path, capsys, scan_doc=DEFAULT, board_doc=DEFAULT, releases_doc=DEFAULT):
    scan_doc = scan() if scan_doc is DEFAULT else scan_doc
    board_doc = board() if board_doc is DEFAULT else board_doc
    releases_doc = releases() if releases_doc is DEFAULT else releases_doc
    out = tmp_path / "out"
    code = digest.main(["render", "--scan", str(write(tmp_path, "scan.json", scan_doc)),
                        "--board", str(write(tmp_path, "board.json", board_doc)),
                        "--releases", str(write(tmp_path, "releases.json", releases_doc)),
                        "--out", str(out), "--now", NOW])
    result = json.loads(capsys.readouterr().out)
    assert code == 0
    return result, Path(result["html_path"]).read_text(), Path(result["md_path"]).read_text()


def test_sections_and_subject(tmp_path, capsys):
    result, html, md = render(tmp_path, capsys, board_doc=board(
        arrived=[row(uid="u2", status="delivered", delivered_at="2026-12-02T04:00:00", eta=None)]))
    assert result["subject"] == "CTA Digest 2026-12-02 AM: 1 en route, 1 arrived, 1 new releases"
    assert result["problems"] == 0
    assert Path(result["html_path"]).name == "digest.html" and Path(result["md_path"]).name == "digest.md"
    for text in (html, md):
        order = [text.index(h) for h in ("Packages", "En route", "Arrived", "Reference skills", "Problems")]
        assert order == sorted(order)
        for cell in ("For", "Arrives", "Where", "Carrier", "Tracking", "1Z999AA10123456784", "Chicago", "v2.0.0"):
            assert cell in text
    assert '<a href="https://www.ups.com/track?tracknum=1Z999AA10123456784">' in html
    assert "[1Z999AA10123456784](https://www.ups.com/track?tracknum=1Z999AA10123456784)" in md
    assert "<script" not in html and "<img" not in html


def test_pm_and_problem_count_in_subject(tmp_path, capsys):
    out = tmp_path / "out"
    code = digest.main(["render", "--scan", str(tmp_path / "a"), "--board", str(tmp_path / "b"),
                        "--releases", str(tmp_path / "c"), "--out", str(out), "--now", "2026-12-02T12:45:00"])
    result = json.loads(capsys.readouterr().out)
    assert code == 0
    assert result["subject"] == "CTA Digest 2026-12-02 PM: 0 en route, 0 arrived, 0 new releases, 3 problems"
    assert result["problems"] == 3


def test_html_escapes_untrusted_text(tmp_path, capsys):
    evil = '<script>alert(1)</script>"><img src=x onerror=y>'
    _, html, md = render(
        tmp_path, capsys,
        board_doc=board(en_route=[row(store=evil, status_detail=evil, recipient=evil)]),
        releases_doc=releases([{"repo": "acme/widget", "seeded": False, "new": [release(name=evil)], "error": None}]))
    assert "<script>" not in html and "<img" not in html
    assert "&lt;script&gt;" in html and "&quot;&gt;&lt;img" in html
    assert "<script>" not in md and "<img" not in md


@pytest.mark.parametrize("url", [
    "https://evil.example/t",
    "javascript:alert(1)",
    "http://github.com/x",
    "https://www.ups.com@evil.example/t",
    "https://www.ups.com.evil.example/t",
    "https://github.com:8443/x",
    "https://user:pw@github.com/x",
    "https://GITHUB.com.evil.example/x",
])
def test_untrusted_href_not_linked(url, tmp_path, capsys):
    _, html, md = render(
        tmp_path, capsys,
        board_doc=board(en_route=[row(url=url)]),
        releases_doc=releases([{"repo": "acme/widget", "seeded": False, "new": [release(url=url)], "error": None}]))
    assert "href" not in html
    assert "](" not in md
    assert "1Z999AA10123456784" in html and "v2.0.0" in html


def test_allowed_release_link(tmp_path, capsys):
    _, html, _ = render(tmp_path, capsys, board_doc=board(en_route=[]))
    assert 'href="https://github.com/acme/widget/releases/tag/v2.0.0"' in html


def test_allowlist_matches_carriers():
    spec = importlib.util.spec_from_file_location("carriers_for_digest", CARRIERS)
    carriers = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(carriers)
    hosts = {urlsplit(template).hostname for template in carriers.URLS.values()}
    assert set(digest.LINK_HOSTS) == hosts | {"github.com"}


DEEP = "[" * 10000 + "]" * 10000

BAD = {
    "missing": None,
    "empty": "",
    "not-json": '"not json"',
    "prose": "Here is the board you asked for",
    "wrong-schema": {"schema": "cta.other", "version": 1, "ok": True, "errors": []},
    "version-2": {"version": 2},
    "version-string": {"version": "1"},
    "ok-false": {"ok": False, "errors": ["mailbox main unreachable"]},
    "en-route-string": {"en_route": "x"},
    "row-is-list": {"en_route": [[1, 2]]},
    "not-an-object": [],
    "deep": DEEP,
    "huge": " " * (MB + 1),
}


@pytest.mark.parametrize("kind", ["scan", "board", "releases"])
@pytest.mark.parametrize("case", sorted(BAD))
def test_bad_inputs_become_problems(kind, case, tmp_path, capsys):
    good = {"scan": scan(), "board": board(), "releases": releases()}
    bad = BAD[case]
    if isinstance(bad, dict) and case != "wrong-schema":
        bad = {**good[kind], **bad}
    if kind == "releases" and case in ("en-route-string", "row-is-list"):
        bad = {**good[kind], "repos": "x" if case == "en-route-string" else [[1]]}
    if kind == "scan" and case in ("en-route-string", "row-is-list"):
        bad = {**good[kind], "mailboxes": "x" if case == "en-route-string" else [[1]]}
    docs = {f"{kind}_doc": bad}
    result, html, md = render(tmp_path, capsys, **docs)
    assert result["problems"] >= 1
    assert kind in md.split("Problems", 1)[1]
    assert "Problems" in html and "Packages" in html and "Reference skills" in html
    assert result["subject"].endswith("problems") or result["subject"].endswith("problem")


def test_ok_false_lists_errors(tmp_path, capsys):
    _, html, md = render(tmp_path, capsys, scan_doc=scan(ok=False, errors=["mailbox main unreachable"]))
    assert "mailbox main unreachable" in md.split("Problems", 1)[1]


def test_empty_board_and_no_releases_lines(tmp_path, capsys):
    result, html, md = render(tmp_path, capsys, board_doc=board(en_route=[], arrived=[]),
                              releases_doc=releases([]))
    for text in (html, md):
        for heading in ("Packages", "Reference skills", "Problems"):
            assert heading in text
        assert "Nothing en route." in text
        assert "No new releases." in text
    assert result["problems"] == 0
    assert result["subject"] == "CTA Digest 2026-12-02 AM: 0 en route, 0 arrived, 0 new releases"


def test_seeded_repo_not_listed_as_new(tmp_path, capsys):
    result, html, md = render(tmp_path, capsys, releases_doc=releases(
        [{"repo": "acme/seeded", "seeded": True, "new": [], "error": None}]))
    assert "acme/seeded" not in html and "acme/seeded" not in md
    assert "No new releases." in md
    assert "0 new releases" in result["subject"]


def test_repo_error_is_a_problem(tmp_path, capsys):
    result, _, md = render(tmp_path, capsys, releases_doc=releases(
        [{"repo": "acme/widget", "seeded": False, "new": [], "error": "fetch failed"}]))
    assert result["problems"] == 1
    assert "acme/widget" in md.split("Problems", 1)[1] and "fetch failed" in md


def test_collector_errors_survive_a_malformed_body(tmp_path, capsys):
    result, _, md = render(tmp_path, capsys, scan_doc=scan(
        ok=False, errors=["mailbox x unreachable"], mailboxes="nope"))
    problems = md.split("Problems", 1)[1]
    assert "scan: mailbox x unreachable" in problems
    assert "scan: unusable reply" in problems
    assert result["problems"] == 2


def test_failed_repo_is_one_problem_line(tmp_path, capsys):
    # the shape releases.py writes: the message sits in the repo's error and in the top-level errors
    doc = releases([{"repo": "acme/widget", "seeded": False, "new": [], "error": "fetch failed"}],
                   ok=False, errors=["acme/widget: fetch failed"])
    result, _, md = render(tmp_path, capsys, releases_doc=doc)
    assert md.count("fetch failed") == 1
    assert result["problems"] == 1
    assert result["subject"].endswith(", 1 problem")


def test_one_bad_collector_does_not_hide_the_others(tmp_path, capsys):
    result, _, md = render(tmp_path, capsys, board_doc={"schema": "nope"})
    assert result["problems"] == 1
    assert "v2.0.0" in md and "1 new releases" in result["subject"]


def test_script_header():
    first = Path(digest.__file__).read_text().splitlines()[:4]
    assert first[0] == "#!/usr/bin/env -S uv run --script"
    assert "# /// script" in first
