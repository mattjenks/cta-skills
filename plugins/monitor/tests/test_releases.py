import json
import tomllib

import pytest

import releases


def rel(rid, tag="v1.0.0", name="One", url="https://github.com/acme/widget/releases/tag/v1.0.0", **extra):
    return {"id": rid, "tag_name": tag, "name": name, "published_at": "2026-12-01T10:00:00Z",
            "html_url": url, "draft": False, "prerelease": False, **extra}


@pytest.fixture
def paths(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text('[monitor]\nwatch = ["acme/widget"]\n')
    return config, tmp_path / "state.json"


def run_check(paths, capsys, *extra):
    config, state = paths
    code = releases.main(["check", "--config", str(config), "--state", str(state), *extra])
    out = capsys.readouterr().out
    return code, json.loads(out)


def no_fetch(url):
    raise AssertionError(f"network call: {url}")


BAD_REPOS = ["../x", "a/b?c", "https://github.com/a/b", "a", "a/b\n", "x/..", "x/."]


@pytest.mark.parametrize("bad", BAD_REPOS)
def test_invalid_repo_refused_before_fetch(bad, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(releases, "fetch", no_fetch)
    config = tmp_path / "config.toml"
    state = tmp_path / "state.json"
    # watch add refuses it and writes nothing
    assert releases.main(["watch", "add", bad, "--config", str(config)]) == 2
    assert not config.exists()
    # a bad entry already in the config is reported, never fetched
    config.write_text(f"[monitor]\nwatch = [{json.dumps(bad)}]\n")
    code, doc = run_check((config, state), capsys)
    assert code == 0
    assert doc["ok"] is False
    assert doc["repos"][0]["error"]
    assert not state.exists()


def test_first_run_seeds_silently(paths, monkeypatch, capsys):
    monkeypatch.setattr(releases, "fetch", lambda url: [rel(1), rel(2, tag="v0.9.0")])
    code, doc = run_check(paths, capsys)
    assert code == 0
    assert doc["schema"] == "cta.monitor.releases" and doc["version"] == 1
    assert doc["ok"] is True and doc["errors"] == []
    assert doc["repos"] == [{"repo": "acme/widget", "seeded": True, "new": [], "error": None}]
    assert sorted(json.loads(paths[1].read_text())["acme/widget"]) == [1, 2]


def test_new_release_reported_once(paths, monkeypatch, capsys):
    monkeypatch.setattr(releases, "fetch", lambda url: [rel(1)])
    run_check(paths, capsys)
    monkeypatch.setattr(releases, "fetch", lambda url: [rel(2, tag="v1.1.0", name="Two"), rel(1)])
    _, doc = run_check(paths, capsys)
    repo = doc["repos"][0]
    assert repo["seeded"] is False
    assert [r["tag"] for r in repo["new"]] == ["v1.1.0"]
    assert set(repo["new"][0]) == {"tag", "name", "published_at", "url"}
    _, again = run_check(paths, capsys)
    assert again["repos"][0]["new"] == []


def test_fetch_url_is_the_releases_endpoint(paths, monkeypatch, capsys):
    seen = []
    monkeypatch.setattr(releases, "fetch", lambda url: seen.append(url) or [])
    run_check(paths, capsys)
    assert seen == ["https://api.github.com/repos/acme/widget/releases?per_page=30"]


def test_draft_and_prerelease_skipped(paths, monkeypatch, capsys):
    monkeypatch.setattr(releases, "fetch", lambda url: [rel(1)])
    run_check(paths, capsys)
    monkeypatch.setattr(releases, "fetch", lambda url: [
        rel(2, tag="d", draft=True), rel(3, tag="p", prerelease=True), rel(4, tag="ok"), rel(1)])
    _, doc = run_check(paths, capsys)
    assert [r["tag"] for r in doc["repos"][0]["new"]] == ["ok"]


def test_release_text_cleaned_and_capped(paths, monkeypatch, capsys):
    monkeypatch.setattr(releases, "fetch", lambda url: [])
    run_check(paths, capsys)
    monkeypatch.setattr(releases, "fetch", lambda url: [
        rel(5, tag="v\x00\x1b[2J1\n", name="N\tame\r" + "x" * 300)])
    _, doc = run_check(paths, capsys)
    new = doc["repos"][0]["new"][0]
    assert new["tag"] == "v[2J1"
    assert new["name"].startswith("Name") and len(new["name"]) == 200
    assert not any(ord(c) < 32 or ord(c) == 127 for c in new["tag"] + new["name"])


def test_fetch_error_keeps_state_and_sets_not_ok(paths, monkeypatch, capsys):
    monkeypatch.setattr(releases, "fetch", lambda url: [rel(1)])
    run_check(paths, capsys)
    before = paths[1].read_text()

    def boom(url):
        raise OSError("down\n" + "z" * 400)

    monkeypatch.setattr(releases, "fetch", boom)
    code, doc = run_check(paths, capsys)
    assert code == 0 and doc["ok"] is False
    assert doc["repos"][0]["error"] and doc["repos"][0]["new"] == []
    assert len(doc["errors"]) == 1 and len(doc["errors"][0]) <= 200 and "\n" not in doc["errors"][0]
    assert paths[1].read_text() == before


def test_non_github_url_dropped(paths, monkeypatch, capsys):
    monkeypatch.setattr(releases, "fetch", lambda url: [])
    run_check(paths, capsys)
    monkeypatch.setattr(releases, "fetch", lambda url: [
        rel(6, tag="a", url="https://evil.example/x"), rel(7, tag="b", url="javascript:alert(1)"),
        rel(8, tag="c", url=None)])
    _, doc = run_check(paths, capsys)
    assert [r["url"] for r in doc["repos"][0]["new"]] == [None, None, None]


def test_out_writes_file_and_prints_nothing(paths, monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(releases, "fetch", lambda url: [])
    out = tmp_path / "out.json"
    config, state = paths
    assert releases.main(["check", "--config", str(config), "--state", str(state), "--out", str(out)]) == 0
    assert capsys.readouterr().out == ""
    assert json.loads(out.read_text())["schema"] == "cta.monitor.releases"


def test_default_state_under_monitor_dir(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(releases, "fetch", lambda url: [rel(1)])
    config = tmp_path / "config.toml"
    config.write_text('[monitor]\nwatch = ["acme/widget"]\n')
    releases.main(["check", "--config", str(config)])
    assert (tmp_path / "monitor" / "releases.json").exists()


def test_watch_add_creates_table(tmp_path, capsys):
    config = tmp_path / "config.toml"
    config.write_text('[owner]\nemail = "me@example.com"\n')
    assert releases.main(["watch", "add", "acme/widget", "--config", str(config)]) == 0
    data = tomllib.loads(config.read_text())
    assert data["monitor"]["watch"] == ["acme/widget"]
    assert data["owner"]["email"] == "me@example.com"
    assert config.read_text().startswith('[owner]\nemail = "me@example.com"\n')
    releases.main(["watch", "list", "--config", str(config)])
    assert json.loads(capsys.readouterr().out.splitlines()[-1]) == ["acme/widget"]


def test_watch_add_appends_to_existing_array(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text('[monitor]\nwatch = [\n  "acme/widget", # first\n]\n\n[other]\nx = 1\n')
    assert releases.main(["watch", "add", "acme/gadget", "--config", str(config)]) == 0
    text = config.read_text()
    assert tomllib.loads(text)["monitor"]["watch"] == ["acme/widget", "acme/gadget"]
    assert "# first" in text and "[other]\nx = 1" in text


def test_watch_add_existing_noop(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text('[monitor]\nwatch = ["acme/widget"]\n')
    before = config.read_text()
    assert releases.main(["watch", "add", "acme/widget", "--config", str(config)]) == 0
    assert config.read_text() == before


@pytest.mark.parametrize("body", [
    'monitor = { watch = ["a/b"] }\n',
    '[monitor]\nother = 1\n',
    '[monitor]\nwatch = "a/b"\n',
])
def test_watch_add_odd_shape_exits_2(body, tmp_path, capsys):
    config = tmp_path / "config.toml"
    config.write_text(body)
    assert releases.main(["watch", "add", "acme/widget", "--config", str(config)]) == 2
    assert "edit [monitor] watch by hand" in capsys.readouterr().err
    assert config.read_text() == body


class FakeOpener:
    def __init__(self, body):
        self.body = body
        self.calls = []

    def open(self, request, timeout=None):
        import io
        self.calls.append((request, timeout))
        return io.BytesIO(self.body)


def fake_opener(monkeypatch, body=b"[]"):
    opener = FakeOpener(body)
    monkeypatch.setattr(releases.urllib.request, "build_opener", lambda *handlers: opener)
    return opener


def test_fetch_sends_headers_and_timeout(monkeypatch):
    opener = fake_opener(monkeypatch)
    assert releases.fetch("https://api.github.com/repos/acme/widget/releases?per_page=30") == []
    (request, timeout), = opener.calls
    assert request.get_header("Accept") == "application/vnd.github+json"
    assert request.get_header("User-agent") == "cta-monitor"
    assert timeout == 15


def test_fetch_refuses_foreign_url_before_any_request(monkeypatch):
    opener = fake_opener(monkeypatch)
    for url in ("https://evil.example/x", "http://api.github.com/repos/a/b", "file:///etc/passwd"):
        with pytest.raises(ValueError):
            releases.fetch(url)
    assert opener.calls == []


def test_fetch_rejects_non_list_reply(monkeypatch):
    fake_opener(monkeypatch, b'{"message": "rate limited"}')
    with pytest.raises(ValueError):
        releases.fetch("https://api.github.com/repos/acme/widget/releases?per_page=30")
