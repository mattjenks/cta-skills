import base64
import json
from pathlib import Path

import newsletters

DDODS = "Daily Dose of DS <avi@dailydoseofds.com>"
TDS = "Towards Data Science <newsletter@email.towardsdatascience.com>"


def write_config(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("[monitor.newsletters]\n"
                    'senders = ["avi@dailydoseofds.com", "newsletter@email.towardsdatascience.com"]\n'
                    '')
    return path


def run(argv, capsys):
    code = newsletters.main(argv)
    cap = capsys.readouterr()
    return code, cap.out, cap.err


def kit(url):
    return "https://fff97757.click.kit-mail3.com/AAAA/BBBB/" + base64.urlsafe_b64encode(url.encode()).decode()


def make_meta(tmp_path, message_id, sender, thread_id=None):
    path = tmp_path / f"{message_id}.json"
    path.write_text(json.dumps({"message_id": message_id, "thread_id": thread_id or f"t-{message_id}",
                                "from": sender, "subject": "Issue", "received": "2026-12-18T22:27:18Z"}))
    return path


def extract_items(tmp_path, capsys, message_id, sender, items):
    path = tmp_path / f"{message_id}.items.json"
    path.write_text(json.dumps({"items": items}))
    return run(["extract", "--run", str(tmp_path / "run"), "--meta", str(make_meta(tmp_path, message_id, sender)),
                "--items", str(path), "--config", str(write_config(tmp_path))], capsys)


def read_rows(tmp_path, name):
    path = tmp_path / "run" / "newsletters" / name
    return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []


def test_items_keep_any_subdomain_after_decode(tmp_path, capsys):
    code, out, err = extract_items(tmp_path, capsys, "msg-dd-0001", DDODS, [
        {"title": "LLM latency", "url": kit("https://blog.dailydoseofds.com/p/latency"),
         "summary": "x", "kind": "full"}])
    assert code == 0, err
    assert [r["url"] for r in read_rows(tmp_path, "items.jsonl")] == ["https://blog.dailydoseofds.com/p/latency"]
    assert [m["message_id"] for m in read_rows(tmp_path, "messages.jsonl")] == ["msg-dd-0001"]


def test_items_keep_configured_host(tmp_path, capsys):
    summary = "Explains ten latency metrics with code. " * 50
    code, out, err = extract_items(tmp_path, capsys, "msg-dd-0002", DDODS, [
        {"title": "LLM latency", "url": kit("https://www.dailydoseofds.com/p/latency/"),
         "summary": summary, "kind": "full"}])
    assert code == 0, err
    assert json.loads(out) == {"message_id": "msg-dd-0002", "items": 1}
    [row] = read_rows(tmp_path, "items.jsonl")
    assert row["url"] == "https://www.dailydoseofds.com/p/latency"
    assert row["kind"] == "full"
    assert row["source"] == "Daily Dose of Data Science"
    assert len(row["blurb"]) == newsletters.SUMMARY_CAP
    assert [m["message_id"] for m in read_rows(tmp_path, "messages.jsonl")] == ["msg-dd-0002"]


def test_items_keep_tds_redirect_link_as_teaser(tmp_path, capsys):
    code, out, err = extract_items(tmp_path, capsys, "msg-tds-001", TDS, [
        {"title": "Protecting your AI crown jewels", "url": "https://links.towardsdatascience.com/s/abc123",
         "summary": "", "kind": "teaser"}])
    assert code == 0, err
    [row] = read_rows(tmp_path, "items.jsonl")
    assert row["url"] == "https://links.towardsdatascience.com/s/abc123"
    assert row["kind"] == "teaser"


def test_items_keep_links_on_any_host(tmp_path, capsys):
    code, _, _ = extract_items(tmp_path, capsys, "msg-dd-0003", DDODS, [
        {"title": "A repo", "url": "https://github.com/owner/repo", "summary": "", "kind": "teaser"},
        {"title": "Elsewhere", "url": kit("https://thenewstack.io/elsewhere/"), "summary": "x", "kind": "full"}])
    assert code == 0
    assert [r["url"] for r in read_rows(tmp_path, "items.jsonl")] == [
        "https://github.com/owner/repo", "https://thenewstack.io/elsewhere"]


def test_items_drop_bad_entries(tmp_path, capsys):
    code, out, _ = extract_items(tmp_path, capsys, "msg-dd-0004", DDODS, [
        {"title": "Userinfo", "url": "https://user@www.dailydoseofds.com/x", "summary": "x", "kind": "teaser"},
        {"title": "Plain http", "url": "http://www.dailydoseofds.com/a", "summary": "x", "kind": "teaser"},
        {"title": "Sponsor: try our course", "url": "https://www.dailydoseofds.com/c", "summary": "x",
         "kind": "full"},
        {"title": "", "url": "https://www.dailydoseofds.com/notitle", "summary": "x", "kind": "full"},
        "not an object",
        {"title": "Good", "url": "https://www.dailydoseofds.com/good", "summary": "x", "kind": "weird"},
        {"title": "Good again", "url": "https://www.dailydoseofds.com/good/", "summary": "y", "kind": "full"}])
    assert code == 0
    rows = read_rows(tmp_path, "items.jsonl")
    assert [r["title"] for r in rows] == ["Good"]
    assert rows[0]["kind"] == "teaser"


def test_items_file_must_hold_items_list(tmp_path, capsys):
    path = tmp_path / "bad.items.json"
    path.write_text(json.dumps({"articles": []}))
    code, _, err = run(["extract", "--run", str(tmp_path / "run"),
                        "--meta", str(make_meta(tmp_path, "msg-dd-0005", DDODS)),
                        "--items", str(path), "--config", str(write_config(tmp_path))], capsys)
    assert code == 2
    assert "items" in json.loads(err)["error"]


def test_file_and_items_are_exclusive(tmp_path, capsys):
    body = tmp_path / "b.txt"
    body.write_text("x")
    items = tmp_path / "i.json"
    items.write_text(json.dumps({"items": []}))
    code, _, _ = run(["extract", "--run", str(tmp_path / "run"),
                      "--meta", str(make_meta(tmp_path, "msg-dd-0006", DDODS)), "--file", str(body),
                      "--items", str(items), "--config", str(write_config(tmp_path))], capsys)
    assert code == 2


def seed_candidates(tmp_path, capsys):
    extract_items(tmp_path, capsys, "msg-tds-002", TDS, [
        {"title": f"TDS article {n}", "url": f"https://links.towardsdatascience.com/s/a{n}", "summary": "",
         "kind": "teaser"} for n in range(7)])
    extract_items(tmp_path, capsys, "msg-dd-0007", DDODS, [
        {"title": "KV cache", "url": "https://www.dailydoseofds.com/p/kv", "summary": "Full text summary.",
         "kind": "full"}])
    code, _, err = run(["dedupe", "--run", str(tmp_path / "run"), "--config", str(write_config(tmp_path))], capsys)
    assert code == 0, err
    return json.loads((tmp_path / "run" / "newsletters" / "candidates.json").read_text())["candidates"]


def test_dedupe_carries_kind(tmp_path, capsys):
    cands = seed_candidates(tmp_path, capsys)
    assert sorted(c["kind"] for c in cands) == ["full"] + ["teaser"] * 7


def test_teasers_groups_of_five(tmp_path, capsys):
    seed_candidates(tmp_path, capsys)
    code, out, err = run(["teasers", "--run", str(tmp_path / "run")], capsys)
    assert code == 0, err
    result = json.loads(out)
    assert result["teasers"] == 7
    groups = [json.loads(Path(p).read_text())["items"] for p in result["groups"]]
    assert [len(g) for g in groups] == [5, 2]
    assert set(groups[0][0]) == {"id", "url", "title", "source_type"}
    assert {i["source_type"] for g in groups for i in g} == {"newsletter"}
    assert [Path(p).name for p in result["groups"]] == ["teaser-1.json", "teaser-2.json"]


def write_reads(tmp_path, reads, name="teaser-1.answer.json"):
    path = tmp_path / name
    path.write_text(json.dumps({"schema": "cta.monitor.newsletters.read", "version": 1, "reads": reads}))
    return path


def test_enrich_fills_teasers_and_writes_read_files(tmp_path, capsys):
    cands = seed_candidates(tmp_path, capsys)
    teaser = next(c for c in cands if c["kind"] == "teaser")
    reads = write_reads(tmp_path, [
        {"id": teaser["id"], "technique": "Three defense principles for model weights.",
         "prerequisites": "None", "repo_url": None,
         "final_url": "https://towardsdatascience.com/protecting-ai-crown-jewels/"},
        {"id": "not-a-candidate", "technique": "x", "prerequisites": "", "repo_url": None}])
    code, out, err = run(["enrich", "--run", str(tmp_path / "run"), "--read", str(reads),
                          "--config", str(write_config(tmp_path))], capsys)
    assert code == 0, err
    assert json.loads(out)["enriched"] == 1
    out_dir = tmp_path / "run" / "newsletters"
    after = {c["id"]: c for c in json.loads((out_dir / "candidates.json").read_text())["candidates"]}
    row = after[teaser["id"]]
    assert row["kind"] == "full"
    assert row["blurb"] == "Three defense principles for model weights."
    assert row["url"] == "https://towardsdatascience.com/protecting-ai-crown-jewels"
    read = json.loads((out_dir / f"read-{teaser['id']}.json").read_text())
    assert read["schema"] == "cta.monitor.newsletters.read" and read["id"] == teaser["id"]
    batch = json.loads((out_dir / "batch-1.json").read_text())["candidates"]
    assert any(c["blurb"] == "Three defense principles for model weights." for c in batch)


def test_enrich_ignores_bad_final_url_and_empty_technique(tmp_path, capsys):
    cands = seed_candidates(tmp_path, capsys)
    t1, t2 = [c for c in cands if c["kind"] == "teaser"][:2]
    reads = write_reads(tmp_path, [
        {"id": t1["id"], "technique": "Real summary.", "prerequisites": "", "repo_url": None,
         "final_url": "http://plain.example.com/a"},
        {"id": t2["id"], "technique": "", "prerequisites": "", "repo_url": None}])
    code, _, _ = run(["enrich", "--run", str(tmp_path / "run"), "--read", str(reads),
                          "--config", str(write_config(tmp_path))], capsys)
    assert code == 0
    out_dir = tmp_path / "run" / "newsletters"
    after = {c["id"]: c for c in json.loads((out_dir / "candidates.json").read_text())["candidates"]}
    assert after[t1["id"]]["url"] == t1["url"] and after[t1["id"]]["kind"] == "full"
    assert after[t2["id"]]["kind"] == "teaser"
    assert not (out_dir / f"read-{t2['id']}.json").exists()


def test_enrich_takes_final_url_on_any_host(tmp_path, capsys):
    cands = seed_candidates(tmp_path, capsys)
    t1 = [c for c in cands if c["kind"] == "teaser"][0]
    reads = write_reads(tmp_path, [
        {"id": t1["id"], "technique": "Real summary.", "prerequisites": "", "repo_url": None,
         "final_url": "https://medium.com/some/article/?utm_source=x"}])
    code, _, _ = run(["enrich", "--run", str(tmp_path / "run"), "--read", str(reads)], capsys)
    assert code == 0
    out_dir = tmp_path / "run" / "newsletters"
    after = {c["id"]: c for c in json.loads((out_dir / "candidates.json").read_text())["candidates"]}
    assert after[t1["id"]]["url"] == "https://medium.com/some/article"


def test_enrich_reports_bad_reply(tmp_path, capsys):
    seed_candidates(tmp_path, capsys)
    bad = tmp_path / "bad.json"
    bad.write_text("not json")
    code, out, _ = run(["enrich", "--run", str(tmp_path / "run"), "--read", str(bad)], capsys)
    assert code == 0
    assert json.loads(out)["errors"] == ["read reply bad: reply is not JSON"]


def test_items_flag_link_reused_under_another_title(tmp_path, capsys):
    code, out, err = extract_items(tmp_path, capsys, "msg-dd-0101", DDODS, [
        {"title": "Beacon: cross-harness agent memory", "url": kit("http://github.com/Asymptote-Labs/agent-beacon"),
         "summary": "", "kind": "teaser"},
        {"title": "Jev, clearly explained", "url": kit("https://github.com/Asymptote-Labs/agent-beacon"),
         "summary": "Explains Jev.", "kind": "full"}])
    assert code == 0, err
    assert json.loads(out)["reused_links"] == ["Jev, clearly explained"]
    assert read_rows(tmp_path, "items.jsonl") == []


def test_items_same_link_same_title_is_not_flagged(tmp_path, capsys):
    url = kit("https://www.dailydoseofds.com/p/jev-clearly-explained")
    code, out, err = extract_items(tmp_path, capsys, "msg-dd-0102", DDODS, [
        {"title": "Jev, clearly explained", "url": url, "summary": "x", "kind": "full"},
        {"title": "Jev, clearly explained", "url": url, "summary": "", "kind": "teaser"}])
    assert code == 0, err
    assert "reused_links" not in json.loads(out)
    assert [r["title"] for r in read_rows(tmp_path, "items.jsonl")] == ["Jev, clearly explained"]


def test_items_link_full_article_without_link_to_its_email(tmp_path, capsys):
    code, out, err = extract_items(tmp_path, capsys, "msg-dd-0103", DDODS, [
        {"title": "Jev, clearly explained", "url": "", "summary": "Explains Jev.", "kind": "full"},
        {"title": "A teaser with no link", "url": "", "summary": "", "kind": "teaser"},
        {"title": "A full article with no summary", "url": "", "summary": "", "kind": "full"}])
    assert code == 0, err
    rows = read_rows(tmp_path, "items.jsonl")
    assert [(r["title"], r["url"]) for r in rows] == [
        ("Jev, clearly explained", "https://mail.google.com/mail/u/0/#all/t-msg-dd-0103")]


def test_items_full_article_without_link_has_same_id_in_twin_emails(tmp_path, capsys):
    item = {"title": "Jev, clearly explained", "url": "", "summary": "Explains Jev.", "kind": "full"}
    extract_items(tmp_path, capsys, "msg-dd-0104", DDODS, [item])
    extract_items(tmp_path, capsys, "msg-dd-0105", DDODS, [item])
    ids = {r["id"] for r in read_rows(tmp_path, "items.jsonl")}
    assert len(ids) == 1


def test_mail_link_rejects_odd_thread_ids():
    assert newsletters.mail_link("1a0c57cfa4ceb674").endswith("#all/1a0c57cfa4ceb674")
    assert newsletters.mail_link("../x") is None and newsletters.mail_link(None) is None


def test_canonical_url_keeps_gmail_thread_only():
    a = newsletters.canonical_url("https://mail.google.com/mail/u/0/#all/aaa")
    b = newsletters.canonical_url("https://mail.google.com/mail/u/0/#all/bbb")
    assert a != b and a.endswith("#all/aaa")
    assert newsletters.canonical_url("https://example.com/p/x#part-2") == "https://example.com/p/x"


def test_items_link_full_article_to_its_email_when_its_link_names_another_page(tmp_path, capsys):
    code, out, err = extract_items(tmp_path, capsys, "msg-dd-0106", DDODS, [
        {"title": "Build a Jev Judge", "kind": "full",
         "url": "https://www.dailydoseofds.com/building-llama-4-from-scratch-with-python/",
         "summary": "Judges agent runs with Jev and records the scores in Opik."},
        {"title": "Beacon shared memory", "kind": "full",
         "url": "https://www.dailydoseofds.com/p/beacon-shared-memory/",
         "summary": "Gives coding agents one shared memory."},
        {"title": "LLMOps crash notes", "kind": "teaser",
         "url": "https://www.dailydoseofds.com/llmops-crash-course-part-1/", "summary": ""}])
    assert code == 0, err
    rows = {r["title"]: r["url"] for r in read_rows(tmp_path, "items.jsonl")}
    assert rows["Build a Jev Judge"] == "https://mail.google.com/mail/u/0/#all/t-msg-dd-0106"
    assert rows["Beacon shared memory"] == "https://www.dailydoseofds.com/p/beacon-shared-memory"
    assert rows["LLMOps crash notes"] == "https://www.dailydoseofds.com/llmops-crash-course-part-1"


def test_page_names_title_wants_half_the_title_words():
    named = newsletters.page_names_title
    assert named(("example.com", "/p/jev-judge-guide"), "Build a Jev judge")
    assert named(("example.com", "/p/agent"), "Agent memory")
    assert not named(("example.com", "/building-llama-4-from-scratch"), "Jev judge")
    assert not named(("example.com", "/p/agents"), "Agent memory")  # whole words only
    assert not named(("example.com", "/p/agent"), "Agent memory schemas")  # 1 of 3 words is under half
    assert not named(("example.com", ""), "Agent memory")
    assert not named(None, "Agent memory")
    assert named(("fandf.co", "/4rt2zfx"), "How about this new")  # no words left to look for


def one_item(tmp_path, capsys, title, url, kind="full"):
    code, _, err = extract_items(tmp_path, capsys, "msg-dd-0200", DDODS, [
        {"title": title, "url": url, "summary": "Explains it.", "kind": kind}])
    assert code == 0, err
    [row] = read_rows(tmp_path, "items.jsonl")
    return row


MAIL_0200 = "https://mail.google.com/mail/u/0/#all/t-msg-dd-0200"
COURSE = "https://www.dailydoseofds.com/ai-agents-with-langgraph-course-part-1-with-implementation"


def test_course_link_becomes_mail_link(tmp_path, capsys):
    row = one_item(tmp_path, capsys, "Agent Framework vs. Agent Harness, clearly explained!", COURSE)
    assert row["url"] == MAIL_0200


def test_matching_page_keeps_its_link(tmp_path, capsys):
    url = "https://www.dailydoseofds.com/p/hands-on-agent-memory-is-only-as-good-as-its-schema"
    assert one_item(tmp_path, capsys, "Schema-guided agent memory", url)["url"] == url


def test_teaser_keeps_its_link(tmp_path, capsys):
    row = one_item(tmp_path, capsys, "Agent Framework vs. Agent Harness, clearly explained!", COURSE, "teaser")
    assert row["url"] == COURSE


def test_full_article_with_a_one_word_repo_link_gets_the_mail_link(tmp_path, capsys):
    row = one_item(tmp_path, capsys, "How LLM routing actually works in production",
                   "https://github.com/katanemo/plano")
    assert (row["url"], row["repo_url"]) == (MAIL_0200, "https://github.com/katanemo/plano")


def test_meta_whitespace_becomes_a_plain_space(tmp_path):
    path = tmp_path / "meta.json"
    path.write_text(json.dumps({"message_id": "msg-dd-0201", "subject": "The\u00a0best\u202fway\tto\nparse"}))
    assert newsletters.read_meta(path)["subject"] == "The best way to parse"
