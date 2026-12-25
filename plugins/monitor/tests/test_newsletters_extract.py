import base64
import json
import re
from pathlib import Path

import pytest

import newsletters

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "newsletters"
TDS_SENDER = "Daily <daily@email.towardsdatascience.com>"
DDODS_SENDER = "Digest <digest@dailydoseofds.com>"
DOMAINS = ["towardsdatascience.com", "dailydoseofds.com"]


def write_config(tmp_path, body=None):
    if body is None:
        body = (
            "[monitor.newsletters]\n"
            'senders = ["daily@email.towardsdatascience.com", "digest@dailydoseofds.com"]\n'
            ''
        )
    path = tmp_path / "config.toml"
    path.write_text(body)
    return path


def run(argv, capsys):
    code = newsletters.main(argv)
    cap = capsys.readouterr()
    return code, cap.out, cap.err


def run_ok(argv, capsys):
    code, out, _ = run(argv, capsys)
    assert code == 0
    return json.loads(out)


def b64(url):
    return base64.urlsafe_b64encode(url.encode()).decode()


def kit(url):
    return f"https://fff.click.kit-mail3.com/AAAA/BBBB/{b64(url)}"


def make_meta(tmp_path, name, sender, subject="Daily issue", message_id="msg-0001",
              received="2026-12-18T06:00:00Z"):
    path = tmp_path / f"{name}.meta.json"
    path.write_text(json.dumps({"message_id": message_id, "thread_id": "thr-0001", "from": sender,
                                "subject": subject, "received": received}))
    return path


def do_extract(tmp_path, capsys, body_path, meta_path, config):
    return run(["extract", "--run", str(tmp_path / "run"), "--file", str(body_path),
                "--meta", str(meta_path), "--config", str(config)], capsys)


def extract_text(tmp_path, capsys, text, sender, **meta):
    body = tmp_path / "body.txt"
    body.write_text(text)
    code, out, err = do_extract(tmp_path, capsys, body, make_meta(tmp_path, "m", sender, **meta),
                                write_config(tmp_path))
    return code, out, err


def read_items(tmp_path):
    path = tmp_path / "run" / "newsletters" / "items.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def extract_fixture(tmp_path, capsys, fixture, sender, **meta):
    code, out, err = do_extract(tmp_path, capsys, FIXTURES / fixture,
                                make_meta(tmp_path, fixture, sender, **meta), write_config(tmp_path))
    assert code == 0, err
    return read_items(tmp_path)


def test_config_disabled_without_section(tmp_path, capsys):
    config = write_config(tmp_path, "[monitor]\nwatch = []\n")
    assert run_ok(["config", "--config", str(config)], capsys) == {"enabled": False}


def test_config_defaults(tmp_path, capsys):
    config = write_config(tmp_path, '[monitor.newsletters]\nsenders = ["a@x.com"]\n')
    got = run_ok(["config", "--config", str(config)], capsys)
    assert got["enabled"] is True
    assert got["senders"] == ["a@x.com"]
    assert got["label"] == "cta/newsletters/processed"
    assert got["repos"] == [] and "domains" not in got


def test_config_ignores_old_domains_key(tmp_path, capsys):
    config = write_config(tmp_path, '[monitor.newsletters]\nsenders = ["a@x.com"]\ndomains = ["x.com"]\n')
    got = run_ok(["config", "--config", str(config)], capsys)
    assert got["enabled"] is True and "domains" not in got


def test_config_ignores_old_max_items_key(tmp_path, capsys):
    config = write_config(tmp_path, '[monitor.newsletters]\nsenders = ["a@x.com"]\nmax_items = 0\n')
    got = run_ok(["config", "--config", str(config)], capsys)
    assert got["enabled"] is True and "max_items" not in got


@pytest.mark.parametrize("extra", [
    'senders = ["no-at-sign"]',
])
def test_config_rejects_bad_values(tmp_path, capsys, extra):
    lines = ['[monitor.newsletters]', 'senders = ["a@x.com"]'] + [extra]
    if extra.startswith("senders"):
        lines = ['[monitor.newsletters]', extra]
    config = write_config(tmp_path, "\n".join(lines) + "\n")
    code, out, err = run(["config", "--config", str(config)], capsys)
    assert code == 2
    assert "error" in json.loads(err)


def test_query_is_inbox_only(tmp_path, capsys):
    config = write_config(tmp_path, '[monitor.newsletters]\nsenders = ["a@x.com", "b@y.com"]\n')
    assert run_ok(["query", "--config", str(config)], capsys) == {
        "query": "in:inbox {from:a@x.com from:b@y.com}"}


def test_extract_tds_items(tmp_path, capsys):
    items = extract_fixture(tmp_path, capsys, "tds-body.txt", TDS_SENDER)
    assert len(items) == 6
    for item in items:
        assert item["url"].startswith("https://")
        assert "utm_" not in item["url"]
        assert item["title"].strip()
        assert item["source"] == "Towards Data Science"
        assert item["message_id"] == "msg-0001"
    urls = [i["url"] for i in items]
    assert all(u.startswith("https://towardsdatascience.com/") for u in urls[:4])
    assert any("thenewstack.io" in u for u in urls) and any("codecut" in u for u in urls)
    for banned in ("roadmap.sh", "introducing-shipai"):
        assert banned not in " ".join(urls)
    assert items[0]["title"] == "Protecting Your AI Crown Jewels: 3 Defense Principles"


def test_extract_ddods_items_decoded(tmp_path, capsys):
    items = extract_fixture(tmp_path, capsys, "ddods-body.txt", DDODS_SENDER)
    assert [i["title"] for i in items] == [
        "Agent loop vs. Harness vs. Factory!", "6 automatic optimization methods for LLM systems"]
    assert items[0]["url"] == (
        "https://www.dailydoseofds.com/ai-agents-with-langgraph-course-part-3-with-implementation")
    for item in items:
        assert "kit-mail" not in item["url"]
        assert item["url"].startswith("https://www.dailydoseofds.com/")
        assert "thanks to" not in item["blurb"].lower()
        assert len(item["blurb"]) <= 300
    titles = " ".join(i["title"] for i in items)
    assert "Succeed" not in titles and "off-topic" not in titles


def tds_block(url, title="A Title"):
    return f"{title}\n<{url}>\n\nby Someone\n\nRead Article →\n<{url}>\n"


@pytest.mark.parametrize("url", [
    "https://user@towardsdatascience.com/x",
    "https://towardsdatascience.com:8443/x",
    "http://towardsdatascience.com/x",
])
def test_extract_rejects_unsafe_links(tmp_path, capsys, url):
    code, out, err = extract_text(tmp_path, capsys, tds_block(url), TDS_SENDER)
    assert code == 0, err
    assert json.loads(out)["items"] == 0
    assert read_items(tmp_path) == []


@pytest.mark.parametrize("url", [
    "https://github.com/owner/repo",
    "https://thenewstack.io/some-article",
    "https://email.towardsdatascience.com/c/x",
])
def test_extract_keeps_any_https_host(tmp_path, capsys, url):
    code, out, err = extract_text(tmp_path, capsys, tds_block(url), TDS_SENDER)
    assert code == 0, err
    assert [i["url"] for i in read_items(tmp_path)] == [url]


def test_extract_keeps_www_subdomain(tmp_path, capsys):
    url = "https://www.towardsdatascience.com/x-y/?utm_source=a#frag"
    code, out, err = extract_text(tmp_path, capsys, tds_block(url), TDS_SENDER)
    assert code == 0, err
    assert [i["url"] for i in read_items(tmp_path)] == ["https://www.towardsdatascience.com/x-y"]


def test_canonical_url():
    assert newsletters.canonical_url("https://Example.COM/a/?utm_x=1&k=v#f") == "https://example.com/a?k=v"


def test_fixtures_hold_no_tokens():
    url_re = re.compile(r"https?://[^\s)>]+")
    for path in FIXTURES.glob("*.txt"):
        for url in url_re.findall(path.read_text()):
            host = re.sub(r"^https?://", "", url).split("/")[0]
            if host != "example.com":
                assert "unsubscribe" not in url.lower(), url
            segments = [s for s in url.split("?")[0].split("/")[3:] if s]
            for pos, seg in enumerate(segments):
                if "kit-mail" in host and pos == len(segments) - 1:
                    continue
                assert not (len(seg) >= 20 and re.fullmatch(r"[A-Za-z0-9_]+", seg)), (path.name, seg)


@pytest.mark.parametrize("segment", ["not*base64!!", b64("javascript:alert(1)"), b64("http://www.dailydoseofds.com/a"),
                                     b64("https://u@www.dailydoseofds.com/a"),
                                     b64("https://www.dailydoseofds.com:99/a"), ""])
def test_decode_tracking_rejects(segment):
    assert newsletters.decode_tracking(f"https://fff.click.kit-mail3.com/AAAA/BBBB/{segment}") is None


def test_decode_tracking_ignores_other_hosts():
    assert newsletters.decode_tracking(f"https://click.example.com/AAAA/{b64('https://x.com/a')}") is None
    assert newsletters.decode_tracking(kit("https://x.com/a")) == "https://x.com/a"


def test_kitmail_bad_segments_dropped(tmp_path, capsys):
    bad = ["https://fff.click.kit-mail3.com/AAAA/BBBB/!!!notbase64",
           kit("javascript:alert(1)"), kit("http://www.dailydoseofds.com/a"),
           kit("https://other.example.org/a")]
    rule = "-" * 40
    text = "".join(f"{rule}\nTitle {n} ( {u} )\n{rule}\n\nBody.\n\n" for n, u in enumerate(bad))
    code, out, err = extract_text(tmp_path, capsys, text, DDODS_SENDER)
    assert code == 0, err
    assert [i["url"] for i in read_items(tmp_path)] == ["https://other.example.org/a"]


def test_extract_refuses_unconfigured_sender(tmp_path, capsys):
    code, out, err = extract_text(tmp_path, capsys, tds_block("https://towardsdatascience.com/x"),
                                  "Eve <eve@evil.example.com>")
    assert code == 2
    assert "error" in json.loads(err)
    assert not (tmp_path / "run" / "newsletters" / "messages.jsonl").exists()
    assert read_items(tmp_path) == []


@pytest.mark.parametrize("message_id", ["short", "has space here", "x" * 65, "../../etc/passwd", ""])
def test_extract_refuses_bad_message_id(tmp_path, capsys, message_id):
    code, out, err = extract_text(tmp_path, capsys, tds_block("https://towardsdatascience.com/x"),
                                  TDS_SENDER, message_id=message_id)
    assert code == 2
    assert not (tmp_path / "run" / "newsletters" / "messages.jsonl").exists()


def test_extract_writes_message_record(tmp_path, capsys):
    extract_fixture(tmp_path, capsys, "tds-body.txt", TDS_SENDER, subject="Plus: SQL")
    lines = (tmp_path / "run" / "newsletters" / "messages.jsonl").read_text().splitlines()
    assert [json.loads(l) for l in lines] == [{
        "message_id": "msg-0001", "thread_id": "thr-0001", "from": TDS_SENDER, "subject": "Plus: SQL",
        "received": "2026-12-18T06:00:00Z"}]
    item = read_items(tmp_path)[0]
    assert set(item) == {"id", "url", "title", "blurb", "source", "message_id", "received"}
    import hashlib
    assert item["id"] == hashlib.sha256(item["url"].encode()).hexdigest()[:12]


def extract_twin(tmp_path, capsys, message_id, received, subject="Re: Daily  Dose"):
    body = FIXTURES / "ddods-body.txt"
    meta = make_meta(tmp_path, message_id, DDODS_SENDER, subject=subject, message_id=message_id,
                     received=received)
    code, out, err = do_extract(tmp_path, capsys, body, meta, write_config(tmp_path))
    assert code == 0, err


def test_dedupe_writes_batches(tmp_path, capsys):
    run_dir = newsletters.run_dir(str(tmp_path / "run"))
    rows = [{"id": f"{n:012x}", "url": f"https://www.x.com/{n}", "title": f"T{n}", "blurb": "",
             "source": "S", "message_id": "msg-0001", "received": "2026-12-18T06:00:00Z"}
            for n in range(45)]
    (run_dir / "items.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    (run_dir / "messages.jsonl").write_text("")
    got = run_ok(["dedupe", "--run", str(tmp_path / "run"), "--config", str(write_config(tmp_path))], capsys)
    assert len(got["batches"]) == 3
    sizes = [len(json.loads(Path(b).read_text())["candidates"]) for b in got["batches"]]
    assert sizes == [20, 20, 5]
    assert [Path(b).name for b in got["batches"]] == ["batch-1.json", "batch-2.json", "batch-3.json"]
    cands = json.loads(Path(got["candidates_path"]).read_text())["candidates"]
    assert len(cands) == 45
    assert set(cands[0]) == {"id", "url", "title", "blurb", "source", "kind", "repo_url", "source_type"}
    assert {c["source_type"] for c in cands} == {"newsletter"}


def test_dedupe_merges_twin_issues(tmp_path, capsys):
    extract_twin(tmp_path, capsys, "msg-aaaa1", "2026-12-18T06:00:00Z", "Daily Dose")
    extract_twin(tmp_path, capsys, "msg-bbbb2", "2026-12-18T06:10:00Z", "Re: Daily  Dose")
    got = run_ok(["dedupe", "--run", str(tmp_path / "run"), "--config", str(write_config(tmp_path))], capsys)
    cands = json.loads(Path(got["candidates_path"]).read_text())["candidates"]
    assert len(cands) == 2
    ids = [json.loads(l)["message_id"] for l in
           (tmp_path / "run" / "newsletters" / "messages.jsonl").read_text().splitlines()]
    assert ids == ["msg-aaaa1", "msg-bbbb2"]


def test_dedupe_same_url_across_issues(tmp_path, capsys):
    extract_twin(tmp_path, capsys, "msg-aaaa1", "2026-12-18T06:00:00Z", "Monday issue")
    extract_twin(tmp_path, capsys, "msg-bbbb2", "2026-12-19T06:00:00Z", "Tuesday issue")
    got = run_ok(["dedupe", "--run", str(tmp_path / "run"), "--config", str(write_config(tmp_path))], capsys)
    assert len(json.loads(Path(got["candidates_path"]).read_text())["candidates"]) == 2


def extract_body(tmp_path, capsys, text, message_id, received, subject):
    body = tmp_path / f"{message_id}.txt"
    body.write_text(text)
    meta = make_meta(tmp_path, message_id, DDODS_SENDER, subject=subject, message_id=message_id,
                     received=received)
    code, out, err = do_extract(tmp_path, capsys, body, meta, write_config(tmp_path))
    assert code == 0, err


def dd_item(slug):
    rule = "-" * 40
    return f"{rule}\nTitle {slug} ( {kit('https://www.dailydoseofds.com/' + slug + '/')} )\n{rule}\n\nText.\n\n"


def dedupe_urls(tmp_path, capsys):
    got = run_ok(["dedupe", "--run", str(tmp_path / "run"), "--config", str(write_config(tmp_path))], capsys)
    return [c["url"] for c in json.loads(Path(got["candidates_path"]).read_text())["candidates"]]


def test_dedupe_twin_extra_item_dropped(tmp_path, capsys):
    extract_body(tmp_path, capsys, dd_item("one"), "msg-aaaa1", "2026-12-18T06:00:00Z", "Daily Dose")
    extract_body(tmp_path, capsys, dd_item("one") + dd_item("extra"), "msg-bbbb2",
                 "2026-12-18T06:10:00Z", "Re: Daily Dose")
    assert dedupe_urls(tmp_path, capsys) == ["https://www.dailydoseofds.com/one"]
    lines = (tmp_path / "run" / "newsletters" / "messages.jsonl").read_text().splitlines()
    assert len(lines) == 2


def test_dedupe_same_subject_over_24h_not_twins(tmp_path, capsys):
    extract_body(tmp_path, capsys, dd_item("one"), "msg-aaaa1", "2026-12-18T06:00:00Z", "Daily Dose")
    extract_body(tmp_path, capsys, dd_item("two"), "msg-bbbb2", "2026-12-19T07:00:00Z", "Daily Dose")
    assert sorted(dedupe_urls(tmp_path, capsys)) == [
        "https://www.dailydoseofds.com/one", "https://www.dailydoseofds.com/two"]


def test_normalize_subject():
    assert newsletters.normalize_subject("Re:  Agent   Loop") == newsletters.normalize_subject("agent loop")
    assert newsletters.normalize_subject("Fwd: X") == "x"


def test_extract_needs_no_domains_setting(tmp_path, capsys):
    config = write_config(tmp_path, '[monitor.newsletters]\nsenders = ["daily@email.towardsdatascience.com"]\n')
    meta = make_meta(tmp_path, "m", TDS_SENDER)
    code, out, err = do_extract(tmp_path, capsys, FIXTURES / "tds-body.txt", meta, config)
    assert code == 0, err
    assert json.loads(out)["items"] > 0


def test_argparse_error_is_json(tmp_path, capsys):
    code, out, err = run(["dedupe"], capsys)
    assert code == 2
    assert "error" in json.loads(err)
