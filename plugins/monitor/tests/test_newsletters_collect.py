import json
import subprocess
import sys
from pathlib import Path

import newsletters

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "newsletters.py"
SENDER = "Daily Dose of DS <avi@dailydoseofds.com>"
BODY = "Hello\n\nNothing to see.\n"


def write_config(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("[monitor.newsletters]\n"
                    'senders = ["avi@dailydoseofds.com"]\n'
                    'domains = ["dailydoseofds.com"]\n')
    return path


def run(argv, capsys):
    code = newsletters.main(argv)
    cap = capsys.readouterr()
    return code, cap.out, cap.err


def write_threads(tmp_path, ids):
    path = tmp_path / "threads.json"
    path.write_text(json.dumps({"thread_ids": ids}))
    return path


def plan(tmp_path, capsys, ids):
    return run(["plan", "--run", str(tmp_path / "run"), "--threads", str(write_threads(tmp_path, ids))], capsys)


def test_plan_splits_threads_into_groups_of_five(tmp_path, capsys):
    ids = [f"thread{n:04d}" for n in range(12)]
    code, out, err = plan(tmp_path, capsys, ids)
    assert code == 0, err
    result = json.loads(out)
    assert result["threads"] == 12
    assert len(result["groups"]) == 3
    sizes = [len(json.loads(Path(p).read_text())["thread_ids"]) for p in result["groups"]]
    assert sizes == [5, 5, 2]
    assert [Path(p).name for p in result["groups"]] == ["fetch-1.json", "fetch-2.json", "fetch-3.json"]


def test_plan_keeps_every_thread_with_no_cap(tmp_path, capsys):
    ids = [f"thread{n:04d}" for n in range(80)]
    code, out, _ = plan(tmp_path, capsys, ids)
    assert code == 0
    groups = json.loads(out)["groups"]
    assert len(groups) == 16
    planned = [t for p in groups for t in json.loads(Path(p).read_text())["thread_ids"]]
    assert planned == ids


def test_plan_drops_repeated_ids(tmp_path, capsys):
    code, out, _ = plan(tmp_path, capsys, ["thread0001", "thread0002", "thread0001"])
    assert code == 0
    assert json.loads(out)["threads"] == 2


def test_plan_empty_list(tmp_path, capsys):
    code, out, _ = plan(tmp_path, capsys, [])
    assert code == 0
    assert json.loads(out) == {"threads": 0, "groups": []}


def test_plan_removes_old_groups(tmp_path, capsys):
    plan(tmp_path, capsys, [f"thread{n:04d}" for n in range(12)])
    code, out, _ = plan(tmp_path, capsys, ["thread0001"])
    assert code == 0
    names = sorted(p.name for p in (tmp_path / "run" / "newsletters").glob("fetch-*.json"))
    assert names == ["fetch-1.json"]


def test_plan_rejects_bad_id(tmp_path, capsys):
    code, _, err = plan(tmp_path, capsys, ["ok-thread-1", "bad id; rm"])
    assert code == 2
    assert "thread id" in json.loads(err)["error"]


def make_meta(tmp_path, message_id, thread_id="thread0001", received="2026-12-18T22:27:18Z"):
    path = tmp_path / f"{message_id}.json"
    path.write_text(json.dumps({"message_id": message_id, "thread_id": thread_id, "from": SENDER,
                                "subject": "Issue", "received": received}))
    return path


def extract(tmp_path, capsys, config, meta, body=None):
    argv = ["extract", "--run", str(tmp_path / "run"), "--meta", str(meta), "--config", str(config)]
    if body is not None:
        path = tmp_path / "body.txt"
        path.write_text(body)
        argv += ["--file", str(path)]
    return run(argv, capsys)


def messages(tmp_path):
    path = tmp_path / "run" / "newsletters" / "messages.jsonl"
    return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []


def test_extract_without_items_asks_for_them(tmp_path, capsys):
    config = write_config(tmp_path)
    code, out, _ = extract(tmp_path, capsys, config, make_meta(tmp_path, "msg-first"))
    assert code == 0
    assert json.loads(out) == {"message_id": "msg-first", "need_items": True}
    assert messages(tmp_path) == []


def test_extract_records_twin_without_body(tmp_path, capsys):
    config = write_config(tmp_path)
    assert extract(tmp_path, capsys, config, make_meta(tmp_path, "msg-first"), BODY)[0] == 0
    code, out, _ = extract(tmp_path, capsys, config,
                           make_meta(tmp_path, "msg-twin", received="2026-12-18T22:27:25Z"))
    assert code == 0
    assert json.loads(out) == {"message_id": "msg-twin", "twin": True, "items": 0}
    assert [m["message_id"] for m in messages(tmp_path)] == ["msg-first", "msg-twin"]


def test_extract_not_twin_after_ten_minutes(tmp_path, capsys):
    config = write_config(tmp_path)
    extract(tmp_path, capsys, config, make_meta(tmp_path, "msg-first"), BODY)
    code, out, _ = extract(tmp_path, capsys, config,
                           make_meta(tmp_path, "msg-later", received="2026-12-18T22:40:00Z"))
    assert code == 0
    assert json.loads(out)["need_items"] is True


def test_extract_not_twin_in_other_thread(tmp_path, capsys):
    config = write_config(tmp_path)
    extract(tmp_path, capsys, config, make_meta(tmp_path, "msg-first"), BODY)
    code, out, _ = extract(tmp_path, capsys, config,
                           make_meta(tmp_path, "msg-other", thread_id="thread0002",
                                     received="2026-12-18T22:27:25Z"))
    assert code == 0
    assert json.loads(out)["need_items"] is True


def test_parallel_extracts_keep_every_message(tmp_path):
    config = write_config(tmp_path)
    run_dir = tmp_path / "run"
    body = tmp_path / "body.txt"
    body.write_text(BODY)
    procs = []
    for n in range(12):
        meta = make_meta(tmp_path, f"msg-par-{n:02d}", thread_id=f"thread{n:04d}")
        procs.append(subprocess.Popen(
            [sys.executable, str(SCRIPT), "extract", "--run", str(run_dir), "--file", str(body),
             "--meta", str(meta), "--config", str(config)],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE))
    for proc in procs:
        assert proc.wait(timeout=60) == 0, proc.stderr.read()
    assert sorted(m["message_id"] for m in messages(tmp_path)) == [f"msg-par-{n:02d}" for n in range(12)]
