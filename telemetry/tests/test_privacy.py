"""The collector masks contact details and drops replies and tool inputs before anything is stored."""
import http.client
import json
import os
import re
import subprocess
import time
import urllib.error
import uuid
from collections import Counter
from pathlib import Path

import pytest

import smoke_test

CONFIG = Path(__file__).resolve().parents[1] / "otelcol.yaml"
IMAGE = "otel/opentelemetry-collector-contrib:0.120.0"
PROMPT_FIELDS = ("prompt", "prompt_text", "user_prompt")
PRIVATE_FIELDS = (
    "system_prompt", "system_prompt_preview", "user_system_prompt", "system_reminders",
    "new_context", "response", "response.model_output", "tool_input", "full_command",
    "bash_command", "file_path", "content", "output", "diff", "body", "body_ref",
    "hook_definitions", "error", "exception.message", "exception.stacktrace", "user.email",
)
# (text sent, text stored)
ROWS = [
    ("Dana Lee wants a dragon, text her at (555) 010-0142 or dana@example.com",
     "Dana Lee wants a dragon, text her at [phone] or [email]"),
    ("ship to 42 Maple Hill Road, Springfield, VA 22150 by Friday", "ship to [address] by Friday"),
    ("ship to 42 maple hill rd by Friday", "ship to [address] by Friday"),
    ("send to 7 Oak Ct, Apt 4 then print", "send to [address] then print"),
    ("call +44 20 7946 0958 or 555-0100", "call [phone] or [phone]"),
    ("print 3 at 0.2 mm layer, order 20261231, spool 24 weighs 612 g",) * 2,
    ("make 3 prints the same way, in place, 2026-12-31, 120 x 80 x 40 mm",) * 2,
]


def _load_yaml(path: Path):
    code = "import json,sys,yaml;print(json.dumps(yaml.safe_load(open(sys.argv[1]))))"
    out = subprocess.run(
        ["uv", "run", "--quiet", "--with", "pyyaml", "python", "-c", code, str(path)],
        capture_output=True, text=True, check=True,
    )
    return json.loads(out.stdout)


@pytest.fixture(scope="module")
def config():
    return _load_yaml(CONFIG)


def _statements(config, signal):
    """{context: statements} of the private filter for "log_statements" or "trace_statements"."""
    groups = config["processors"]["transform/private"][signal]
    return {g["context"]: g["statements"] for g in groups}


def _contexts(config):
    return {**_statements(config, "log_statements"), **_statements(config, "trace_statements")}


def _deleted(statements, name) -> bool:
    patterns = []
    for s in statements:
        m = re.match(r'delete_matching_keys\(\w+\.attributes, "(.*)"\)$', s)
        if m:  # undo the collector's $$ and then the string escape
            patterns.append(m[1].replace("$$", "$").replace("\\\\", "\\"))
    return any(re.search(p, name) for p in patterns)


def test_private_filter_is_first_in_logs_and_traces(config):
    for name in ("logs", "traces"):
        assert config["service"]["pipelines"][name]["processors"][0] == "transform/private"


def test_reply_tool_and_command_fields_are_deleted(config):
    for context, statements in _contexts(config).items():
        for name in PRIVATE_FIELDS:
            assert _deleted(statements, name), (context, name)
        for name in ("prompt.id", "prompt_length", "skill.name", "user.id"):
            assert not _deleted(statements, name), (context, name)


def test_metrics_lose_the_account_address_before_anything_else(config):
    assert config["service"]["pipelines"]["metrics"]["processors"][0] == "transform/private"
    statements = _statements(config, "metric_statements")["datapoint"]
    assert _deleted(statements, "user.email")
    assert not _deleted(statements, "user.id")


def test_each_prompt_field_is_masked_in_logs_and_spans(config):
    contexts = _contexts(config)
    for context in ("log", "span"):
        per_field = []
        for field in PROMPT_FIELDS:
            target = f'{context}.attributes["{field}"]'
            masks = [s for s in contexts[context] if s.startswith(f"replace_pattern({target}, ")]
            assert [re.search(r'"(\[\w+\])"\) where', s)[1] for s in masks] == [
                "[email]", "[phone]", "[address]", "[address]"], (context, field)
            assert all(s.endswith(f"where IsString({target})") for s in masks)
            assert not _deleted(contexts[context], field)
            per_field.append([s.replace(target, "X") for s in masks])
        assert per_field[0] == per_field[1] == per_field[2]
    for field in PROMPT_FIELDS:
        assert _deleted(contexts["spanevent"], field)


def test_tool_parameters_are_deleted_before_they_are_put_back(config):
    statements = _contexts(config)["log"]

    def at(prefix):
        return next(i for i, s in enumerate(statements) if s.startswith(prefix))

    assert (at('set(log.cache["p"], ParseJSON(')
            < at('delete_key(log.attributes, "tool_parameters")')
            < at('keep_keys(log.cache["p"], ')
            < at('set(log.attributes["tool_parameters"], log.cache["p"])'))
    for context in ("span", "spanevent"):
        assert _deleted(_contexts(config)[context], "tool_parameters")


def _attrs(values):
    return [{"key": k, "value": {"stringValue": v}} for k, v in values.items()]


def _docker(*args, **kw):
    return subprocess.run(["docker", *args], capture_output=True, text=True, check=True, **kw)


@pytest.mark.skipif(not os.environ.get("CTA_TEST_DOCKER"), reason="needs Docker")
def test_collector_masks_and_drops(config):
    """Run the real filter in a throwaway collector and read what its debug exporter prints."""
    pipeline = {"receivers": ["otlp"], "processors": ["transform/private"], "exporters": ["debug"]}
    throwaway = {
        "receivers": {"otlp": {"protocols": {"http": {"endpoint": "0.0.0.0:4318"}}}},
        "processors": {"transform/private": config["processors"]["transform/private"]},
        "exporters": {"debug": {"verbosity": "detailed"}},
        "service": {"pipelines": {"logs": pipeline, "traces": pipeline, "metrics": pipeline}},
    }
    private = {f: "Zelda Quill" for f in ("response", "tool_input", "full_command",
                                          "file_path", "error")}
    private["tool_parameters"] = json.dumps(
        {"skill_name": "orders:add", "full_command": "Zelda Quill"})
    account = {"user.email": "zelda.quill@example.com", "user.id": "made-up-user-id"}
    records = [{field: sent} for sent, _ in ROWS for field in PROMPT_FIELDS] + [{**private, **account}]
    now = str(time.time_ns())
    spans = [{
        "traceId": uuid.uuid4().hex, "spanId": uuid.uuid4().hex[:16], "name": "privacy",
        "startTimeUnixNano": now, "endTimeUnixNano": now, "attributes": _attrs(r),
    } for r in records]
    spans[-1]["status"] = {"code": 2, "message": "Zelda Quill"}
    spans[-1]["events"] = [{"name": "privacy", "timeUnixNano": now, "attributes": _attrs({
        "exception.message": "Zelda Quill", **account, **{f: "Zelda Quill" for f in PROMPT_FIELDS}})}]
    bodies = {
        "/v1/logs": {"resourceLogs": [{"scopeLogs": [{"logRecords": [
            {"timeUnixNano": now, "attributes": _attrs(r)} for r in records]}]}]},
        "/v1/traces": {"resourceSpans": [{"scopeSpans": [{"spans": spans}]}]},
        "/v1/metrics": {"resourceMetrics": [{"scopeMetrics": [{"metrics": [{
            "name": "cta.privacy.count", "sum": {
                "aggregationTemporality": 1, "isMonotonic": True,
                "dataPoints": [{"startTimeUnixNano": now, "timeUnixNano": now, "asInt": "1",
                                "attributes": _attrs(account)}]}}]}]}]},
    }
    name = f"cta-privacy-test-{uuid.uuid4().hex[:12]}"
    _docker("run", "-d", "--name", name, "-p", "127.0.0.1::4318", "-e", "CFG", IMAGE,
            "--config", "env:CFG", env={**os.environ, "CFG": json.dumps(throwaway)})
    try:
        port = int(_docker("port", name, "4318/tcp").stdout.split()[0].rsplit(":", 1)[1])
        for path, body in bodies.items():
            deadline = time.time() + 60
            while True:
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                try:
                    conn.request("POST", path, json.dumps(body),
                                 {"Content-Type": "application/json"})
                    assert conn.getresponse().status == 200
                    break
                except (http.client.HTTPException, OSError):
                    if time.time() > deadline:
                        pytest.fail(_docker("logs", name).stderr[-4000:])
                    time.sleep(0.5)
                finally:
                    conn.close()
        expected = Counter(f"-> {field}: Str({stored})"
                           for _, stored in ROWS for field in PROMPT_FIELDS
                           for _signal in ("log", "span"))
        deadline = time.time() + 30
        while True:
            out = _docker("logs", name).stderr
            lines = Counter(line.strip() for line in out.splitlines())
            if not expected - lines and "orders:add" in out and "cta.privacy.count" in out:
                break
            if time.time() > deadline:
                break
            time.sleep(0.5)
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)
    assert not expected - lines, expected - lines
    assert "Zelda Quill" not in out
    assert "orders:add" in out
    assert "zelda.quill@example.com" not in out
    assert "-> user.email" not in out
    assert "cta.privacy.count" in out
    assert lines["-> user.id: Str(made-up-user-id)"] == 4  # log, span, span event, data point


class Stores:
    """Fake collector, Loki, Prometheus, Tempo and archive; `leak` appears in one of them."""

    def __init__(self, archive: Path, where="", leak="", trace=True):
        self.archive, self.where, self.leak, self.trace = archive, where, leak, trace
        self.marker = ""
        self.sent = {}

    def post(self, path, body):
        self.sent[path] = json.dumps(body)
        if path == "/v1/metrics":
            return
        if path == "/v1/logs":
            self.marker = re.search(r"smoke-\d+", self.sent[path])[0]
        if path == "/v1/traces" and not self.trace:
            return
        leak = self.leak if self.where == "archive" else ""
        with (self.archive / "otel.jsonl").open("a") as f:
            key = {"/v1/logs": "resourceLogs", "/v1/traces": "resourceSpans"}[path]
            f.write(json.dumps({key: [self.marker, leak]}) + "\n")

    def get_json(self, url):
        if "/api/traces/" in url:
            if not self.trace:
                raise urllib.error.URLError("not found")
            return {"batches": [self.marker, self.leak if self.where == "tempo" else ""]}
        stream = self.leak if self.where == "loki" and "query_range" in url else ""
        return {"data": {"result": [{"stream": {"marker": self.marker, "prompt": stream}}]}}


def _smoke(monkeypatch, tmp_path, **kw):
    archive = tmp_path / uuid.uuid4().hex
    archive.mkdir()
    stores = Stores(archive, **kw)
    monkeypatch.setattr(smoke_test, "ARCHIVE", archive)
    monkeypatch.setattr(smoke_test, "post", stores.post)
    monkeypatch.setattr(smoke_test, "get_json", stores.get_json)
    monkeypatch.setattr(smoke_test, "TIMEOUT_S", 0.2)
    monkeypatch.setattr(smoke_test.time, "sleep", lambda s: None)
    return smoke_test.main(), stores


def test_smoke_fails_when_text_is_stored(monkeypatch, tmp_path, capsys):
    rc, stores = _smoke(monkeypatch, tmp_path)
    assert rc == 0
    for path in ("/v1/logs", "/v1/traces"):
        assert "010-0142" in stores.sent[path] and "Zelda Quill" in stores.sent[path]
    for where in ("loki", "tempo", "archive"):
        for leak in ("call (555) 010-0142", "Zelda Quill"):
            capsys.readouterr()
            assert _smoke(monkeypatch, tmp_path, where=where, leak=leak)[0] == 1, (where, leak)
            assert "FAIL: private text stored" in capsys.readouterr().out


def test_smoke_fails_when_the_trace_never_lands(monkeypatch, tmp_path, capsys):
    assert _smoke(monkeypatch, tmp_path, trace=False)[0] == 1
    assert "trace not in Tempo" in capsys.readouterr().out
