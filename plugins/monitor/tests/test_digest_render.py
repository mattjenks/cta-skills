import importlib.util
import json
import sys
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
            "age_hours": 5, "flags": []}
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


MISSING = object()


def refresh_doc(browser="builtin", states=()):
    return {"schema": "cta.logistics.refresh", "version": 1, "ok": True, "errors": [], "browser": browser,
            "since": "2026-12-02T05:00:00",
            "rows": [{"uid": f"u{i}", "tracking_number": f"N{i}", "carrier": "ups", "direction": "in", "refresh": s}
                     for i, s in enumerate(states)], "counts": {}}


def render(tmp_path, capsys, scan_doc=DEFAULT, board_doc=DEFAULT, releases_doc=DEFAULT, status_doc=None,
           refresh_doc=None, newsletters_doc=None, research_doc=None, orders_doc=None):
    scan_doc = scan() if scan_doc is DEFAULT else scan_doc
    board_doc = board() if board_doc is DEFAULT else board_doc
    releases_doc = releases() if releases_doc is DEFAULT else releases_doc
    out = tmp_path / "out"
    code = digest.main(["render", "--scan", str(write(tmp_path, "scan.json", scan_doc)),
                        "--board", str(write(tmp_path, "board.json", board_doc)),
                        "--releases", str(write(tmp_path, "releases.json", releases_doc)),
                        "--out", str(out), "--now", NOW]
                       + (["--status", str(write(tmp_path, "status.json", status_doc))] if status_doc is not None else [])
                       + (["--refresh", str(write(tmp_path, "refresh.json",
                                                  None if refresh_doc is MISSING else refresh_doc))]
                          if refresh_doc is not None else [])
                       + (["--newsletters", str(write(tmp_path, "newsletters.json", newsletters_doc))]
                          if newsletters_doc is not None else [])
                       + (["--research", str(write(tmp_path, "research.json",
                                                   None if research_doc is MISSING else research_doc))]
                          if research_doc is not None else [])
                       + (["--orders", str(write(tmp_path, "orders.json",
                                                 None if orders_doc is MISSING else orders_doc))]
                          if orders_doc is not None else []))
    result = json.loads(capsys.readouterr().out)
    assert code == 0
    return result, Path(result["html_path"]).read_text(), Path(result["md_path"]).read_text()


def test_sections_and_subject(tmp_path, capsys):
    result, html, md = render(tmp_path, capsys, board_doc=board(
        arrived=[row(uid="u2", status="delivered", delivered_at="2026-12-02T04:00:00", eta=None)]))
    assert result["subject"] == "CTA daily digest 2026-12-02"
    assert result["problems"] == 1  # status: no reply
    assert Path(result["html_path"]).name == "digest.html" and Path(result["md_path"]).name == "digest.md"
    for text in (html, md):
        order = [text.index(h) for h in ("Packages", "En route", "Arrived", "Reference skills", "Problems")]
        assert order == sorted(order)
        for cell in ("For", "Arrives", "Where", "Carrier", "Tracking", "1Z999AA10123456784", "Chicago", "v2.0.0"):
            assert cell in text
    assert '<a href="https://www.ups.com/track?tracknum=1Z999AA10123456784">' in html
    assert "[1Z999AA10123456784](https://www.ups.com/track?tracknum=1Z999AA10123456784)" in md
    assert "<script" not in html and "<img" not in html


def test_subject_is_name_and_date_only(tmp_path, capsys):
    out = tmp_path / "out"
    code = digest.main(["render", "--scan", str(tmp_path / "a"), "--board", str(tmp_path / "b"),
                        "--releases", str(tmp_path / "c"), "--out", str(out), "--now", "2026-12-02T12:45:00"])
    result = json.loads(capsys.readouterr().out)
    assert code == 0
    assert result["subject"] == "CTA daily digest 2026-12-02"
    assert result["problems"] == 4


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
    assert digest.TRACKING_URLS == carriers.URLS
    for number in ("1Z999AA10123456784", "9235 9903-6974.7308952341", "a/b?c"):
        assert digest.tracking_url("usps", number) == carriers.tracking_url("usps", number)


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
    assert result["subject"] == "CTA daily digest 2026-12-02"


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
    assert result["problems"] == 1  # status: no reply
    assert result["subject"] == "CTA daily digest 2026-12-02"


def test_seeded_repo_not_listed_as_new(tmp_path, capsys):
    result, html, md = render(tmp_path, capsys, releases_doc=releases(
        [{"repo": "acme/seeded", "seeded": True, "new": [], "error": None}]))
    assert "acme/seeded" not in html and "acme/seeded" not in md
    assert "No new releases." in md
    assert result["subject"] == "CTA daily digest 2026-12-02"


def test_repo_error_is_a_problem(tmp_path, capsys):
    result, _, md = render(tmp_path, capsys, releases_doc=releases(
        [{"repo": "acme/widget", "seeded": False, "new": [], "error": "fetch failed"}]))
    assert result["problems"] == 2
    assert "acme/widget" in md.split("Problems", 1)[1] and "fetch failed" in md


def test_collector_errors_survive_a_malformed_body(tmp_path, capsys):
    result, _, md = render(tmp_path, capsys, scan_doc=scan(
        ok=False, errors=["mailbox x unreachable"], mailboxes="nope"))
    problems = md.split("Problems", 1)[1]
    assert "scan: mailbox x unreachable" in problems
    assert "scan: unusable reply" in problems
    assert result["problems"] == 3


def test_failed_repo_is_one_problem_line(tmp_path, capsys):
    # the shape releases.py writes: the message sits in the repo's error and in the top-level errors
    doc = releases([{"repo": "acme/widget", "seeded": False, "new": [], "error": "fetch failed"}],
                   ok=False, errors=["acme/widget: fetch failed"])
    result, _, md = render(tmp_path, capsys, releases_doc=doc)
    assert md.count("fetch failed") == 1
    assert result["problems"] == 2
    assert result["subject"] == "CTA daily digest 2026-12-02"


def test_one_bad_collector_does_not_hide_the_others(tmp_path, capsys):
    result, _, md = render(tmp_path, capsys, board_doc={"schema": "nope"})
    assert result["problems"] == 2
    assert "v2.0.0" in md and result["subject"] == "CTA daily digest 2026-12-02"


def test_script_header():
    first = Path(digest.__file__).read_text().splitlines()[:4]
    assert first[0] == "#!/usr/bin/env -S uv run --script"
    assert "# /// script" in first


# --- purchase lifecycle sections -------------------------------------------------------------------------------

SECTIONS = ("Ordered", "In transit to me", "In transit from me", "Delivered", "Not yet received",
            "Delivery exceptions", "To resolve")


def unit(**extra):
    base = {"store": "Example Store", "order": "EX-1001", "order_number": "EX-1001", "item": "Widget, blue",
            "qty": 2, "status": "IN_TRANSIT", "schema_org": False, "shipment_uid": "u1", "carrier": "ups",
            "tracking_number": "1Z999AA10123456784", "package": "1 of 2", "eta": "2026-12-03",
            "delivered_at": None, "age_hours": 5.0, "units": [1, 2]}
    return {**base, **extra}


def status(**extra):
    base = {"schema": "cta.inventory.status", "version": 1, "ok": True, "errors": [], "now": NOW,
            "window_hours": 48, "logistics": True, "shipment_uids": [], "ordered": [], "to_me": [],
            "delivered": [], "not_received": [], "exceptions": [], "to_resolve": []}
    return {**base, **extra}


def test_sections_order(tmp_path, capsys):
    _, html, md = render(tmp_path, capsys, status_doc=status())
    for text in (html, md):
        order = [text.index(h) for h in (*SECTIONS, "Reference skills", "Problems")]
        assert order == sorted(order)
        assert "Packages" not in text


def test_linked_board_rows_dropped(tmp_path, capsys):
    linked = row(uid="linked", tracking_number="1ZLINKED0000000001", direction="in")
    loose = row(uid="loose", tracking_number="1ZLOOSE00000000002", direction="in")
    gone = row(uid="gone2", tracking_number="1ZLINKEDARR00000003", direction="in", status="delivered",
               delivered_at="2026-12-02T04:00:00")
    free = row(uid="free", tracking_number="1ZFREEARR000000004", direction="in", status="delivered",
               delivered_at="2026-12-02T04:00:00")
    _, html, md = render(tmp_path, capsys, board_doc=board(en_route=[linked, loose], arrived=[gone, free]),
                         status_doc=status(shipment_uids=["linked", "gone2"], to_me=[unit()]))
    for text in (html, md):
        assert "1ZLINKED0000000001" not in text and "1ZLINKEDARR00000003" not in text
        assert "1ZLOOSE00000000002" in text and "1ZFREEARR000000004" in text
        assert "1Z999AA10123456784" in text  # the unit's own shipment


def test_outbound_in_from_me(tmp_path, capsys):
    out_row = row(uid="o1", tracking_number="1ZOUT000000000001", direction="out")
    ret_row = row(uid="r1", tracking_number="1ZRET000000000002", direction="return")
    _, html, md = render(tmp_path, capsys, board_doc=board(en_route=[out_row, ret_row]), status_doc=status())
    for text, start in ((html, "In transit from me"), (md, "In transit from me")):
        mine = text.split(start, 1)[1].split("Delivered", 1)[0]
        assert "1ZOUT000000000001" in mine and "1ZRET000000000002" in mine
        assert "1ZOUT000000000001" not in text.split(start, 1)[0]


def test_render_without_inventory_reply(tmp_path, capsys):
    result, html, md = render(tmp_path, capsys)
    for text in (html, md):
        assert "Packages" in text and "En route" in text
        assert "status: no reply" in text.split("Problems", 1)[1]
        assert "To resolve" not in text
    assert result["problems"] == 1


def test_status_reply_bad_schema_is_problem(tmp_path, capsys):
    result, _, md = render(tmp_path, capsys, status_doc={"schema": "nope", "version": 1})
    assert "status: unusable reply" in md.split("Problems", 1)[1]
    assert "Packages" in md
    assert result["problems"] == 1


def test_subject_counts_awaiting(tmp_path, capsys):
    result, _, _ = render(tmp_path, capsys, board_doc=board(en_route=[row(direction="out")]),
                          status_doc=status(to_me=[unit()], delivered=[unit(status="DELIVERED")],
                                            not_received=[unit(item="Gadget")]))
    assert result["subject"] == "CTA daily digest 2026-12-02"
    assert result["problems"] == 0


def quiet(tmp_path, capsys, doc):
    """Render with no board packages and no releases, so only status rows can produce markup."""
    return render(tmp_path, capsys, board_doc=board(en_route=[]), releases_doc=releases([]), status_doc=doc)


def test_status_row_html_escaped(tmp_path, capsys):
    evil = '<a href="//evil.example">Confirm delivery</a>'
    doc = status(to_me=[unit(item=evil, store=evil, order_number=evil, carrier=evil)],
                 to_resolve=[{"uid": "p1", "store": evil, "order": "EX-1", "order_number": "EX-1", "item": evil,
                              "qty": 1, "reason": evil, "held_status": "CANCELLED", "created_at": NOW}])
    _, html, md = quiet(tmp_path, capsys, doc)
    assert "<a " not in html and "&lt;a href=&quot;//evil.example&quot;&gt;" in html
    assert "<a " not in md and "&lt;a href" in md
    assert "](" not in md and "evil.example" in md


def test_status_row_off_board_links_by_carrier_template(tmp_path, capsys):
    url = "https://www.ups.com/track?tracknum=1Z999AA10123456784"
    delivered = unit(status="DELIVERED", delivered_at="2026-11-30T10:00:00", package=None)
    _, html, md = quiet(tmp_path, capsys, status(delivered=[delivered], not_received=[delivered]))
    assert html.count(f'<a href="{url}">ups 1Z999AA10123456784</a>') == 2
    assert md.count(f"[ups 1Z999AA10123456784]({url})") == 2


@pytest.mark.parametrize("extra", [{"carrier": "evil"}, {"carrier": None}, {"tracking_number": None},
                                   {"carrier": "https://evil.example/"}])
def test_status_row_without_a_known_carrier_never_links(extra, tmp_path, capsys):
    _, html, md = quiet(tmp_path, capsys, status(to_me=[unit(**extra)]))
    assert "<a " not in html and "](" not in md


def test_status_row_tracking_number_is_quoted_into_the_url(tmp_path, capsys):
    _, html, _ = quiet(tmp_path, capsys, status(to_me=[unit(tracking_number='1z9"><b>x', package=None)]))
    assert 'href="https://www.ups.com/track?tracknum=1Z9%22%3E%3CB%3EX"' in html and "<b>" not in html


USPS_URL = "https://tools.usps.com/go/TrackConfirmAction?tLabels=9235990369747308952341"


def usps_unit(**extra):
    return unit(shipment_uid="p1", carrier="usps", tracking_number="9235990369747308952341", package=None, **extra)


def usps_row(**extra):
    return row(**{"uid": "p1", "carrier": "usps", "carrier_name": "USPS",
                  "tracking_number": "9235990369747308952341", "url": USPS_URL, **extra})


def test_status_row_links_to_its_board_package(tmp_path, capsys):
    _, html, md = render(tmp_path, capsys, board_doc=board(en_route=[usps_row()]), releases_doc=releases([]),
                         status_doc=status(shipment_uids=["p1"], to_me=[usps_unit(), usps_unit(item="Gadget")]))
    assert html.count(f'<a href="{USPS_URL}">usps 9235990369747308952341</a>') == 2
    assert md.count(f"[usps 9235990369747308952341]({USPS_URL})") == 2


def test_delivered_status_row_links_to_arrived_package(tmp_path, capsys):
    arrived = usps_row(status="delivered", delivered_at="2026-12-02T04:00:00", eta=None)
    _, html, _ = render(tmp_path, capsys, board_doc=board(en_route=[], arrived=[arrived]), releases_doc=releases([]),
                        status_doc=status(shipment_uids=["p1"], delivered=[usps_unit(status="DELIVERED")]))
    assert f'<a href="{USPS_URL}">' in html.split("Delivered", 1)[1]


def test_status_row_untrusted_board_url_falls_back_to_template(tmp_path, capsys):
    bad = usps_row(url="https://evil.example/track")
    _, html, md = render(tmp_path, capsys, board_doc=board(en_route=[bad]), releases_doc=releases([]),
                         status_doc=status(shipment_uids=["p1"], to_me=[usps_unit()]))
    assert "evil.example" not in html and "evil.example" not in md
    assert f'<a href="{USPS_URL}">' in html


def test_arrived_outbound_rows_under_delivered_tagged(tmp_path, capsys):
    arrived = [row(uid="a1", tracking_number="1ZOUTARR000000001", direction="out", status="delivered",
                   delivered_at="2026-12-02T04:00:00"),
               row(uid="a2", tracking_number="1ZRETARR000000002", direction="return", status="delivered",
                   delivered_at="2026-12-02T04:00:00")]
    result, html, md = render(tmp_path, capsys, board_doc=board(en_route=[], arrived=arrived), status_doc=status())
    for text, lp, rp in ((html, "(", ")"), (md, "\\(", "\\)")):  # Markdown escapes parentheses
        delivered = text.split("Delivered", 1)[1].split("Not yet received", 1)[0]
        assert "1ZOUTARR000000001" in delivered and f"{lp}out{rp}" in delivered
        assert "1ZRETARR000000002" in delivered and f"{lp}return{rp}" in delivered
    assert result["subject"] == "CTA daily digest 2026-12-02"


def test_unknown_direction_is_inbound(tmp_path, capsys):
    odd = row(uid="x1", tracking_number="1ZODD0000000000001", direction="foo")
    bare = row(uid="x2", tracking_number="1ZBARE000000000002")
    _, html, md = render(tmp_path, capsys, board_doc=board(en_route=[odd, bare]), status_doc=status())
    for text in (html, md):
        to_me = text.split("In transit to me", 1)[1].split("In transit from me", 1)[0]
        assert "1ZODD0000000000001" in to_me and "1ZBARE000000000002" in to_me


def test_status_bare_links_inert_in_markdown(tmp_path, capsys):
    doc = status(to_me=[unit(item="https://evil.example", store="www.evil.example")])
    _, _, md = quiet(tmp_path, capsys, doc)
    assert "https://evil.example" not in md and "www.evil.example" not in md
    assert "https\\://evil" in md and "www\\.evil" in md
    # a deliberate board tracking link still works
    _, _, md2 = render(tmp_path, capsys, board_doc=board(en_route=[row(direction="out")]), status_doc=status())
    assert "](https://www.ups.com/track" in md2


def test_untagged_reason_renders(tmp_path, capsys):
    doc = status(to_resolve=[{"uid": "l1", "store": "Example Store", "order": "EX-1001", "order_number": "EX-1001",
                              "item": "Widget, blue", "qty": 2, "reason": "untagged", "held_status": None,
                              "created_at": NOW}])
    _, html, md = quiet(tmp_path, capsys, doc)
    for text in (html, md):
        assert "To resolve" in text and "untagged" in text and "Widget, blue" in text


@pytest.mark.parametrize("recipient,city,state,want", [
    ("Sam Rivera", "Springfield", "IL", "Sam Rivera, Springfield IL"),
    ("Sam Rivera", None, None, "Sam Rivera"),
    (None, "Springfield", "IL", "Springfield IL"),
    ("Sam Rivera", "Springfield", None, "Sam Rivera, Springfield"),
    (None, None, None, ""),
])
def test_to_text(recipient, city, state, want):
    r = row(recipient=recipient, destination_city=city, destination_state=state)
    assert digest.package_row(r, False)["To"] == want


def test_from_me_table_has_to_column(tmp_path, capsys):
    out_row = row(uid="o1", tracking_number="1ZOUT000000000001", direction="out", recipient="Sam Rivera",
                  destination_city="Springfield", destination_state="IL")
    _, html, md = render(tmp_path, capsys, board_doc=board(en_route=[out_row]), status_doc=status())
    mine_html = html.split("In transit from me", 1)[1].split("Delivered", 1)[0]
    mine_md = md.split("In transit from me", 1)[1].split("Delivered", 1)[0]
    assert "To</th>" in mine_html and "For</th>" not in mine_html
    assert "Sam Rivera, Springfield IL" in mine_html and "| To | Arrives |" in mine_md


def test_to_text_is_escaped(tmp_path, capsys):
    out_row = row(uid="o1", direction="out", recipient="<b>x</b>")
    _, html, _ = render(tmp_path, capsys, board_doc=board(en_route=[out_row]), status_doc=status())
    assert "&lt;b&gt;x&lt;/b&gt;" in html and "<b>x</b>" not in html


def problems_of(md):
    return md.split("## Problems", 1)[1]


def test_refresh_none_is_a_problem(tmp_path, capsys):
    result, _, md = render(tmp_path, capsys, refresh_doc=refresh_doc("none", ("blocked",) * 3))
    assert "Carrier refresh: no browser, 3 of 3 rows kept their last status" in problems_of(md)
    assert result["problems"] == 2 and result["subject"] == "CTA daily digest 2026-12-02"


def test_refresh_none_with_no_rows_still_says_so(tmp_path, capsys):
    _, _, md = render(tmp_path, capsys, refresh_doc=refresh_doc("none", ()))
    assert "no browser, 0 of 0 rows kept their last status" in problems_of(md)


def test_refresh_any_blocked_row_is_a_problem_naming_it(tmp_path, capsys):
    # One carrier that always blocks (1 of 2 rows) must not go quiet, as FedEx did for days.
    _, html, _ = render(tmp_path, capsys, refresh_doc=refresh_doc("builtin", ("refreshed", "blocked")))
    assert "Carrier refresh: 1 of 2 rows blocked, kept their last status (UPS N1)" in html


def test_refresh_problem_lists_at_most_five_rows(tmp_path, capsys):
    _, _, md = render(tmp_path, capsys, refresh_doc=refresh_doc("builtin", ("blocked",) * 7))
    line = next(x for x in problems_of(md).splitlines() if "Carrier refresh" in x)
    assert "7 of 7 rows blocked" in line and "N4" in line and "N5" not in line and "and 2 more" in line


def test_blocked_row_says_not_refreshed(tmp_path, capsys):
    stale = row(uid="u1", flags=["late", "stale"], age_hours=96, eta="2026-12-07")
    fresh = row(uid="u0", tracking_number="9400100000000000000000", url=None)
    _, html, md = render(tmp_path, capsys, board_doc=board(en_route=[fresh, stale]),
                         refresh_doc=refresh_doc("builtin", ("refreshed", "blocked")))
    assert "2026-12-07 (late, stale 4d, not refreshed)" in html and html.count("not refreshed") == 1
    assert md.count("not refreshed") == 1


def test_no_browser_marks_every_linked_row(tmp_path, capsys):
    _, html, _ = render(tmp_path, capsys, refresh_doc=refresh_doc("none", ()))
    assert "2026-12-03 (not refreshed)" in html


def test_refreshed_row_is_not_marked(tmp_path, capsys):
    _, _, md = render(tmp_path, capsys, refresh_doc=refresh_doc("builtin", ("refreshed", "refreshed")))
    assert "not refreshed" not in md


def test_never_read_row_says_not_yet_read(tmp_path, capsys):
    unread = row(status="unknown", location=None, eta=None, last_event_at=None, age_hours=None)
    _, html, md = render(tmp_path, capsys, board_doc=board(en_route=[unread]))
    assert "not yet read" in html and "not yet read" in md


def test_read_row_with_no_location_stays_blank(tmp_path, capsys):
    _, _, md = render(tmp_path, capsys, board_doc=board(en_route=[row(location=None)]))
    assert "not yet read" not in md


def test_refresh_all_good_adds_nothing(tmp_path, capsys):
    _, _, md = render(tmp_path, capsys, refresh_doc=refresh_doc("builtin", ("refreshed", "refreshed", "unchanged")))
    assert "Carrier refresh" not in md


def bad_row(value):
    doc = refresh_doc("builtin", ("refreshed",))
    doc["rows"] = value
    return doc


def bad_state():
    return refresh_doc("builtin", ("kept",))


@pytest.mark.parametrize("doc", [
    refresh_doc("firefox", ("refreshed",)),
    bad_row("nope"),
    bad_row([1]),
    bad_state(),
    "not json at all",
    MISSING,
])
def test_refresh_bad_replies_become_problems(doc, tmp_path, capsys):
    result, _, md = render(tmp_path, capsys, refresh_doc=doc)
    assert result["problems"] >= 1 and "refresh:" in problems_of(md)


def test_render_without_refresh_flag_adds_no_problem(tmp_path, capsys):
    result, _, md = render(tmp_path, capsys)
    assert result["problems"] == 1 and "Carrier refresh" not in md


# --- newsletters: the reply now only feeds Problems lines -----------------------------------------------------

def nl_item(**extra):
    base = {"title": "Cache parsed widgets", "project": "alpha",
            "need": {"text": "Speed up widget parsing", "path": "/home/me/kb/projects/alpha/README.md"},
            "bullets": ["Serves the widget parsing backlog item.", "The parser has no cache today."],
            "url": "https://example.com/cache-widgets",
            "repo_url": "https://github.com/example/widget-cache", "source": "Example Weekly"}
    return {**base, **extra}


def nl_doc(items=None, **extra):
    items = [nl_item()] if items is None else items
    return {"schema": "cta.monitor.newsletters", "version": 1, "ok": True, "errors": [], "items": items, **extra}


def test_worth_your_time_is_gone(tmp_path, capsys):
    _, html, md = render(tmp_path, capsys, newsletters_doc=nl_doc())
    for text in (html, md):
        for gone in ("Worth your time", "Helps:", "Cache parsed widgets", "widget parsing", "widget-cache"):
            assert gone not in text


def test_newsletters_error_still_a_problem_line(tmp_path, capsys):
    doc = nl_doc(items=[], ok=False, errors=["newsletters step failed: collect"])
    _, html, md = render(tmp_path, capsys, newsletters_doc=doc)
    assert "- newsletters: newsletters step failed: collect" in problems_of(md)
    assert "newsletters: newsletters step failed: collect" in html


def test_newsletters_bad_reply_problem_line(tmp_path, capsys):
    _, _, md = render(tmp_path, capsys, newsletters_doc="not json")
    lines = [ln for ln in problems_of(md).splitlines() if ln.startswith("- newsletters:")]
    assert len(lines) == 1


def test_other_links_keep_fixed_hosts(tmp_path, capsys):
    assert digest.link_ok("https://github.com/example/widget-cache")
    assert not digest.link_ok("https://example.com/a")
    assert digest.link_ok("https://example.com/a", any_host=True)


# --- research topics -----------------------------------------------------------------------------------------

TODAY = "Today's research topics"
PREVIOUS = "Previous research topics"
OTHER_HTML = "<h3>Other</h3>\n"
OTHER_MD = "### Other\n\n"


def article(title="Cache parsed widgets", url="https://example.com/cache-widgets", n=1):
    return {"id": n, "title": title, "url": url}


def research_doc(today=None, previous=None, **extra):
    today = [article()] if today is None else today
    previous = [article("Fast parsers", "https://example.org/fast", 2)] if previous is None else previous
    return {"schema": "cta.research.digest", "version": 1, "ok": True, "errors": [], "today": today,
            "previous": previous, **extra}


def test_two_sections_in_order(tmp_path, capsys):
    result, html, md = render(tmp_path, capsys, research_doc=research_doc())
    assert result["problems"] == 1  # status: no reply
    for text in (html, md):
        order = [text.index(h) for h in ("Reference skills", TODAY, "Cache parsed widgets", PREVIOUS,
                                         "Fast parsers", "Problems")]
        assert order == sorted(order)
    assert f"<h2>{TODAY}</h2>" in html and f"<h2>{PREVIOUS}</h2>" in html
    assert f"## {TODAY}" in md and f"## {PREVIOUS}" in md


def section_of(text, heading, html_text):
    """The body of one research section, up to the next second-level heading."""
    start, end = (f"<h2>{heading}</h2>", "<h2>") if html_text else (f"## {heading}\n", "\n## ")
    return text.split(start, 1)[1].split(end, 1)[0].strip()


def test_bullet_is_only_the_linked_title(tmp_path, capsys):
    extra = {**article(), "score": 9.5, "need": "Speed up widget parsing", "source": "Example Weekly", "count": 3}
    _, html, md = render(tmp_path, capsys, research_doc=research_doc(today=[extra]))
    assert section_of(html, TODAY, True) == ('<h3>Example Weekly</h3>\n<ul><li>'
                                             '<a href="https://example.com/cache-widgets">Cache parsed widgets</a></li></ul>')
    assert section_of(md, TODAY, False) == ("### Example Weekly\n\n"
                                            "- [Cache parsed widgets](https://example.com/cache-widgets)")


@pytest.mark.parametrize("empty,shown,hidden", [("today", PREVIOUS, TODAY), ("previous", TODAY, PREVIOUS)])
def test_empty_section_left_out(empty, shown, hidden, tmp_path, capsys):
    _, html, md = render(tmp_path, capsys, research_doc=research_doc(**{empty: []}))
    for text in (html, md):
        assert shown in text and hidden not in text


def test_both_empty_no_headings(tmp_path, capsys):
    result, html, md = render(tmp_path, capsys, research_doc=research_doc(today=[], previous=[]))
    assert result["problems"] == 1  # status: no reply
    for text in (html, md):
        assert TODAY not in text and PREVIOUS not in text


def test_missing_research_file_is_a_problem_and_digest_renders(tmp_path, capsys):
    result, html, md = render(tmp_path, capsys, research_doc=MISSING)
    assert "- research: no reply \\(file missing\\)" in problems_of(md)
    assert "research: no reply (file missing)" in html
    assert result["problems"] == 2  # status, research
    for text in (html, md):
        assert TODAY not in text and "Reference skills" in text


def test_title_is_escaped(tmp_path, capsys):
    title = "<script>alert(1)</script> [x](https://evil.example/a)"
    _, html, md = render(tmp_path, capsys, research_doc=research_doc(today=[article(title)], previous=[]))
    assert "<script" not in html and "&lt;script&gt;" in html
    assert "<script" not in md and "&lt;script&gt;" in md
    assert "\\[x\\]\\(https\\://evil.example/a\\)" in md and "](https://evil.example/a)" not in md


def test_http_link_renders_as_text(tmp_path, capsys):
    url = "http://example.com/plain"
    _, html, md = render(tmp_path, capsys, research_doc=research_doc(today=[article("Plain one", url)], previous=[]))
    assert section_of(html, TODAY, True) == OTHER_HTML + "<ul><li>Plain one</li></ul>"
    assert section_of(md, TODAY, False) == OTHER_MD + "- Plain one"


def test_gmail_link_is_kept_whole(tmp_path, capsys):
    url = "https://mail.google.com/mail/u/0/#inbox/FMfcgzQbfxmLkWqNzKxHhTqVbGdPsLrC"
    _, html, md = render(tmp_path, capsys, research_doc=research_doc(today=[article("Mail one", url)], previous=[]))
    assert f'<a href="{url}">Mail one</a>' in html
    assert f"- [Mail one]({url})" in md


def test_parentheses_in_url_are_encoded(tmp_path, capsys):
    url = "https://example.com/wiki/Agent_(software)"
    _, html, md = render(tmp_path, capsys, research_doc=research_doc(today=[article("Agent page", url)], previous=[]))
    assert "- [Agent page](https://example.com/wiki/Agent_%28software%29)" in md
    assert "Agent page</a>" in html


def test_research_has_no_cap(tmp_path, capsys):
    titles = [f"Item-{i:05d}-x" for i in range(8000)]
    items = [article(t, f"https://example.com/{i}/{'p' * 100}", i) for i, t in enumerate(titles)]
    doc = research_doc(today=items, previous=[])
    assert len(json.dumps(doc)) > MB
    result, html, md = render(tmp_path, capsys, research_doc=doc)
    assert result["problems"] == 1  # status: no reply
    assert all(t in html and t in md for t in titles)


def test_other_replies_keep_the_size_limit(tmp_path, capsys):
    _, _, md = render(tmp_path, capsys, newsletters_doc=" " * (MB + 1), research_doc=research_doc())
    assert "- newsletters: reply over 1 MB, not read" in problems_of(md)


def sourced(title, source, n):
    return {**article(title, f"https://example.com/{n}", n), "source": source}


def grouped():
    return [sourced("A1", "Example Weekly", 1), sourced("B1", "Example Labs", 2), sourced("A2", "Example Weekly", 3)]


def assert_grouped(html, md, heading):
    assert section_of(html, heading, True) == (
        '<h3>Example Weekly</h3>\n<ul><li><a href="https://example.com/1">A1</a></li>'
        '<li><a href="https://example.com/3">A2</a></li></ul>\n'
        '<h3>Example Labs</h3>\n<ul><li><a href="https://example.com/2">B1</a></li></ul>')
    assert section_of(md, heading, False) == (
        "### Example Weekly\n\n- [A1](https://example.com/1)\n- [A2](https://example.com/3)\n\n"
        "### Example Labs\n\n- [B1](https://example.com/2)")


def test_topics_grouped_by_source(tmp_path, capsys):
    _, html, md = render(tmp_path, capsys, research_doc=research_doc(today=grouped(), previous=[]))
    assert_grouped(html, md, TODAY)


def test_previous_topics_grouped_too(tmp_path, capsys):
    _, html, md = render(tmp_path, capsys, research_doc=research_doc(today=[], previous=grouped()))
    assert_grouped(html, md, PREVIOUS)


@pytest.mark.parametrize("unsourced", [{"source": None}, {"source": ""}, {"source": " \t "}, {}])
def test_no_source_goes_last_under_other(unsourced, tmp_path, capsys):
    first = {**article("Loose one", "https://example.com/loose", 9), **unsourced}
    _, html, md = render(tmp_path, capsys, research_doc=research_doc(today=[first, *grouped()], previous=[]))
    body_html, body_md = section_of(html, TODAY, True), section_of(md, TODAY, False)
    for body, names in ((body_html, ("<h3>Example Weekly</h3>", "<h3>Example Labs</h3>", "<h3>Other</h3>")),
                        (body_md, ("### Example Weekly", "### Example Labs", "### Other"))):
        order = [body.index(t) for t in (*names, "Loose one")]
        assert order == sorted(order)


def test_source_name_is_escaped(tmp_path, capsys):
    item = sourced("A1", "<b>x</b> [y](https://evil.example)", 1)
    _, html, md = render(tmp_path, capsys, research_doc=research_doc(today=[item], previous=[]))
    assert "<b>" not in html and "<h3>&lt;b&gt;x&lt;/b&gt; [y](https://evil.example)</h3>" in html
    assert "<b>" not in md and "](https://evil.example)" not in md
    assert "### &lt;b&gt;x&lt;/b&gt; \\[y\\]\\(https\\://evil.example\\)" in md


def load_script(name, plugin, file):
    path = Path(__file__).resolve().parents[2] / plugin / "scripts" / file
    sys.path.insert(0, str(path.parent))
    try:
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(str(path.parent))
    return module


@pytest.mark.parametrize("url,stored", [
    ("https://example.com/my page?q=a b", "https://example.com/my%20page?q=a%20b"),
    ("https://mail.google.com/mail/u/0/#label/My Letters/abc",
     "https://mail.google.com/mail/u/0/#label/My%20Letters/abc"),
])
def test_added_link_with_a_space_is_a_link(url, stored, tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("CTA_RESEARCH_DIR", str(tmp_path / "research"))
    monkeypatch.setenv("CTA_CONFIG", str(tmp_path / "no-config.toml"))
    research = load_script("research_for_digest", "research", "research.py")
    articles = write(tmp_path, "articles.json", {"schema": "cta.research.articles", "version": 1, "articles": [
        {"title": "Spaced out", "url": url, "source_type": "newsletter"}]})
    assert research.main(["add", "--file", str(articles)]) == 0
    listed = tmp_path / "listed.json"
    assert research.main(["digest", "--out", str(listed), "--now", NOW]) == 0
    capsys.readouterr()
    _, html, md = render(tmp_path, capsys, research_doc=listed.read_text())
    assert f'<a href="{stored}">Spaced out</a>' in html
    assert f"- [Spaced out]({stored})" in md


def test_research_title_keeps_300_characters(tmp_path, capsys):
    title = "a" * 299 + "Z"  # the longest title `newsletters.py merge` stores
    _, html, md = render(tmp_path, capsys, research_doc=research_doc(today=[article(title)], previous=[]))
    assert f">{title}</a>" in html
    assert f"- [{title}](" in md


# --- the Gmail search line -----------------------------------------------------------------------------------

MAIL_URL = "https://mail.google.com/mail/u/0/#all/abc"


def mail_article(url=MAIL_URL, mail_from="news@example.com", mail_subject="Jev explained", title="Mail one"):
    return {**article(title, url), "mail_from": mail_from, "mail_subject": mail_subject}


def render_mail(tmp_path, capsys, item):
    _, html, md = render(tmp_path, capsys, research_doc=research_doc(today=[item], previous=[]))
    return section_of(html, TODAY, True), section_of(md, TODAY, False)


def test_mail_article_shows_a_search_line(tmp_path, capsys):
    html, md = render_mail(tmp_path, capsys, mail_article())
    assert html == (OTHER_HTML + f'<ul><li><a href="{MAIL_URL}">Mail one</a><br>On iPhone, search Gmail for: '
                    '<code>from:news@example.com subject:&quot;Jev explained&quot;</code></li></ul>')
    assert md == (OTHER_MD + f"- [Mail one]({MAIL_URL})\\\n"
                  '  On iPhone, search Gmail for: `from:news@example.com subject:"Jev explained"`')


def test_search_subject_is_escaped_in_html_and_raw_in_markdown(tmp_path, capsys):
    html, md = render_mail(tmp_path, capsys, mail_article(mail_subject="<b> & more"))
    assert 'subject:&quot;&lt;b&gt; &amp; more&quot;</code>' in html
    assert '`from:news@example.com subject:"<b> & more"`' in md


def test_search_subject_loses_quotes_backticks_and_extra_space(tmp_path, capsys):
    _, md = render_mail(tmp_path, capsys, mail_article(mail_subject='  The "best"\n`new`\tway  '))
    assert md.endswith('`from:news@example.com subject:"The best new way"`')


def test_search_subject_keeps_500_characters(tmp_path, capsys):
    _, md = render_mail(tmp_path, capsys, mail_article(mail_subject="a" * 600))
    assert md.endswith(f'subject:"{"a" * 500}"`')


@pytest.mark.parametrize("over", [
    {"mail_from": None}, {"mail_subject": None}, {"mail_from": ""}, {"mail_subject": ' "` '}, {"mail_from": 5},
    {"mail_subject": 5}, {"mail_subject": ["x"]}, {"mail_from": "Name <news@example.com>"},
    {"mail_from": "a b@example.com"}, {"mail_from": "news@example.com\n"}, {"mail_from": "a`b@example.com"},
    {"url": "https://example.com/p"}, {"url": "https://mail.google.com.example.com/p"}, {"url": "https://["},
    {"url": None},
])
def test_no_search_line_for_missing_or_bad_values(tmp_path, capsys, over):
    result, html, md = render(tmp_path, capsys, research_doc=research_doc(today=[mail_article(**over)], previous=[]))
    assert result["problems"] == 1  # status: no reply
    assert "Mail one" in html and "Mail one" in md
    assert "search Gmail" not in html + md


def test_mail_fields_travel_from_the_articles_file_to_the_digest(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("CTA_RESEARCH_DIR", str(tmp_path / "research"))
    monkeypatch.setenv("CTA_CONFIG", str(tmp_path / "no-config.toml"))
    research = load_script("research_for_digest", "research", "research.py")
    articles = write(tmp_path, "articles.json", {"schema": "cta.research.articles", "version": 1, "articles": [
        {"title": "Mail one", "url": MAIL_URL, "source_type": "newsletter", "mail_from": "news@example.com",
         "mail_subject": "Jev explained"}]})
    assert research.main(["add", "--file", str(articles)]) == 0
    listed = tmp_path / "listed.json"
    assert research.main(["digest", "--out", str(listed), "--now", NOW]) == 0
    capsys.readouterr()
    _, html, md = render(tmp_path, capsys, research_doc=listed.read_text())
    assert '<code>from:news@example.com subject:&quot;Jev explained&quot;</code>' in html
    assert '`from:news@example.com subject:"Jev explained"`' in md


# --- suggested rules -----------------------------------------------------------------------------------------

RULE_TEXT = 'Water the "seed trays" from below (stems stay dry).'
LINK_HTML = '<ul><li><a href="https://example.com/cache-widgets">Cache parsed widgets</a>'
LINK_MD = "- [Cache parsed widgets](https://example.com/cache-widgets)"


def ruled(**over):
    return {**article(), "rule": {"action": "add", "file": "gardening", "id": None, "text": RULE_TEXT, **over}}


def test_suggested_rule_shows_under_its_article(tmp_path, capsys):
    html, md = render_mail(tmp_path, capsys, ruled())
    assert html == (OTHER_HTML + LINK_HTML + "<br>Suggested rule for gardening: Water the &quot;seed trays&quot; "
                    "from below (stems stay dry).</li></ul>")
    assert md == (OTHER_MD + LINK_MD
                  + '\\\n  Suggested rule for gardening: Water the "seed trays" from below \\(stems stay dry\\).')


def test_suggested_change_names_the_rule(tmp_path, capsys):
    html, md = render_mail(tmp_path, capsys, ruled(action="change", id="W2"))
    assert "<br>Suggested change to gardening W2: Water the" in html
    assert "\n  Suggested change to gardening W2: Water the" in md


@pytest.mark.parametrize("over", [
    {"action": "remove"}, {"file": "Gardening"}, {"file": "readme"}, {"file": "a/b"}, {"file": None},
    {"text": "Read https://example.com/soil before adding any feed."}, {"text": "<b>Bold rule text here.</b>"},
    {"text": "Water the seed trays\u202e from below each week."}, {"text": None},
    {"action": "change", "id": None}, {"action": "change", "id": "W 2"}, {"action": "change", "id": 2}])
def test_bad_stored_rule_is_not_shown(over, tmp_path, capsys):
    html, md = render_mail(tmp_path, capsys, ruled(**over))
    assert html == OTHER_HTML + LINK_HTML + "</li></ul>" and md == OTHER_MD + LINK_MD


@pytest.mark.parametrize("value", ["text", 5, [], None])
def test_rule_of_the_wrong_shape_is_not_shown(value, tmp_path, capsys):
    html, md = render_mail(tmp_path, capsys, {**article(), "rule": value})
    assert html == OTHER_HTML + LINK_HTML + "</li></ul>" and md == OTHER_MD + LINK_MD


# --- print orders --------------------------------------------------------------------------------------------

ORDERS = "Print orders"
COUNTS = "8 open orders. 1 has no due date. 0 are waiting on someone else."


def order_row(**extra):
    return {"when": "week", "order": 14, "person": "Dana Lee", "items": ["wall hook (2)", "clip"],
            "due_on": "2027-01-09", "due_estimated": False, "status": "Requested", **extra}


def orders_doc(rows=None, **extra):
    rows = [order_row()] if rows is None else rows
    return {"schema": "cta.orders.digest", "version": 1, "ok": True, "errors": [], "rows": rows, "more": 0,
            "open": 8, "undated": 1, "waiting_on_them": 0, **extra}


def orders_of(text, html_text):
    """The body of the print orders section."""
    start, end = (f"<h2>{ORDERS}</h2>", "<h2>") if html_text else (f"## {ORDERS}\n", "\n## ")
    return text.split(start, 1)[1].split(end, 1)[0].strip()


@pytest.mark.parametrize("status_reply,last", [(None, "Arrived"), ("not json", "Arrived"), (True, "To resolve")])
def test_orders_section_sits_after_packages(status_reply, last, tmp_path, capsys):
    if status_reply is True:
        status_reply = {"schema": "cta.inventory.status", "version": 1, "ok": True, "errors": [], "ordered": [],
                        "to_me": [], "delivered": [], "not_received": [], "exceptions": [], "to_resolve": [],
                        "shipment_uids": []}
    _, html, md = render(tmp_path, capsys, status_doc=status_reply, orders_doc=orders_doc())
    for text in (html, md):
        order = [text.index(h) for h in (last, ORDERS, "Reference skills")]
        assert order == sorted(order)


def test_orders_table_and_count_line(tmp_path, capsys):
    rows = [order_row(when="overdue", order=12, person="Sam Rivera", items=["dragon lamp"], due_on="2027-01-03",
                      status="Printing"),
            order_row(due_estimated=True),
            order_row(when="next", order=9, person="Alex Kim", items=["plant stand"], due_on="2027-02-01",
                      status="Designing")]
    result, html, md = render(tmp_path, capsys, orders_doc=orders_doc(rows))
    assert result["problems"] == 1  # status: no reply
    assert orders_of(md, False) == (
        "| When | Order | For | Item | Due | Status |\n|---|---|---|---|---|---|\n"
        "| Overdue | 12 | Sam Rivera | dragon lamp | 2027-01-03 | Printing |\n"
        "| This week | 14 | Dana Lee | wall hook \\(2\\), clip | 2027-01-09 \\(estimated\\) | Requested |\n"
        f"| Next | 9 | Alex Kim | plant stand | 2027-02-01 | Designing |\n\n{COUNTS}")
    body = orders_of(html, True)
    assert [c.split("</th>")[0].rsplit(">", 1)[1] for c in body.split("<th ")[1:]] == [
        "When", "Order", "For", "Item", "Due", "Status"]
    assert ">2027-01-09 (estimated)</td>" in body and body.endswith(f"<p>{COUNTS}</p>") and "<a " not in body


@pytest.mark.parametrize("counts,line", [
    ((1, 0, 0), "1 open order. 0 have no due date. 0 are waiting on someone else."),
    ((3, 2, 2), "3 open orders. 2 have no due date. 2 are waiting on someone else."),
    ((2, 1, 1), "2 open orders. 1 has no due date. 1 is waiting on someone else."),
])
def test_count_line_wording(counts, line, tmp_path, capsys):
    total, undated, waiting = counts
    doc = orders_doc(open=total, undated=undated, waiting_on_them=waiting)
    _, html, md = render(tmp_path, capsys, orders_doc=doc)
    assert f"<p>{line}</p>" in html and line in md


@pytest.mark.parametrize("more,line", [(2, "2 more are due."), (1, "1 more is due.")])
def test_more_rows_line(more, line, tmp_path, capsys):
    _, html, md = render(tmp_path, capsys, orders_doc=orders_doc(more=more))
    assert f"</table>\n<p>{line}</p>" in html
    assert f"|\n\n{line}\n\n8 open" in md


def test_no_rows_and_no_open_orders(tmp_path, capsys):
    _, html, md = render(tmp_path, capsys, orders_doc=orders_doc([]))
    assert orders_of(md, False) == f"Nothing due.\n\n{COUNTS}"
    assert orders_of(html, True) == f"<p>Nothing due.</p>\n<p>{COUNTS}</p>"
    _, html, md = render(tmp_path, capsys, orders_doc=orders_doc([], open=0, undated=0))
    assert orders_of(md, False) == "No open orders."
    assert orders_of(html, True) == "<p>No open orders.</p>"


def test_order_text_is_escaped(tmp_path, capsys):
    bad = "<script>x</script> a|b [a](https://example.com)"
    _, html, md = render(tmp_path, capsys, orders_doc=orders_doc([order_row(person=bad, items=[bad], status=bad)]))
    body_html, body_md = orders_of(html, True), orders_of(md, False)
    assert "<script" not in body_html and "<a " not in body_html and body_html.count("<td ") == 6
    assert "<script" not in body_md and "](https://example.com)" not in body_md
    assert body_md.splitlines()[2].replace("\\|", "").count("|") == 7


@pytest.mark.parametrize("doc", [
    MISSING,
    orders_doc(schema="cta.orders.other"),
    orders_doc(rows={}),
    orders_doc([order_row(when="later")]),
    orders_doc([order_row(items="hook")]),
    *[orders_doc(**{key: value}) for key in ("open", "undated", "waiting_on_them", "more")
      for value in (True, 1.5, "1", -1, None)],
])
def test_missing_orders_file_is_one_problem(doc, tmp_path, capsys):
    result, html, md = render(tmp_path, capsys, orders_doc=doc)
    lines = [ln for ln in problems_of(md).splitlines() if ln.startswith("- orders:")]
    assert len(lines) == 1 and result["problems"] == 2  # status, orders
    if doc is MISSING:
        assert lines == ["- orders: no reply \\(file missing\\)"]
    assert ORDERS not in html and ORDERS not in md


def test_without_the_flag_nothing_changes(tmp_path, capsys):
    result, html, md = render(tmp_path, capsys)
    assert result["problems"] == 1 and ORDERS not in html and ORDERS not in md


def test_real_orders_file_renders(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("CTA_ORDERS_DIR", str(tmp_path / "orders"))
    orders = load_script("orders_for_digest", "orders", "orders.py")
    db = sys.modules["orders_db"]
    conn = db.connect()
    order = db.write(conn, "print_order", "insert", {
        "type": "sale", "display_name": "Sam Rivera", "asked_on": "2026-12-01", "due_on": "2026-12-03",
        "waiting_on": "me"})
    db.write(conn, "item", "insert", {"order_id": order, "description": "widget", "quantity": 2})
    db.set_status(conn, order, "requested", "2026-12-01")
    conn.commit()
    conn.close()
    path = tmp_path / "real.json"
    assert orders.main(["digest", "--out", str(path)]) == 0
    capsys.readouterr()
    result, _, md = render(tmp_path, capsys, orders_doc=path.read_text())
    assert result["problems"] == 1  # status: no reply
    assert "| Overdue | 1 | Sam Rivera | widget \\(2\\) | 2026-12-03 | Requested |" in md
    assert "1 open order. 0 have no due date." in md
