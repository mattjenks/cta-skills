import json
import subprocess

import pytest

import findings
import platform_env
import scan
import secure

GIT = ["git", "-c", "user.name=Ada", "-c", "user.email=ada@example.invalid"]


def git(cwd, *a):
    return subprocess.run([*GIT, "-C", str(cwd), *a], check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "r"
    r.mkdir()
    git(r, "init", "-q", "-b", "main")
    (r / "a.py").write_text("x = 1\n")
    git(r, "add", ".")
    git(r, "commit", "-q", "-m", "init")
    git(r, "checkout", "-q", "-b", "feat")
    (r / "a.py").write_text("x = 2\n")
    git(r, "commit", "-qam", "change")
    return r


def fake_scan(found):
    return lambda repo, base, **kw: found


def test_missing_scanner_stops_with_install_command(repo, tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(platform_env, "system", lambda: "macos")
    monkeypatch.setattr(platform_env, "package_managers", lambda which=None: ["brew"])
    out = tmp_path / "s.json"
    rc = secure.main(["scan", "--repo", str(repo), "--base", "main", "--out", str(out)],
                     which=lambda n: None)
    assert rc == 3 and not out.exists()
    err = capsys.readouterr().err
    assert "brew install semgrep" in err and "brew install gitleaks" in err


def test_missing_scanner_hint_on_windows(repo, tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(platform_env, "system", lambda: "windows")
    monkeypatch.setattr(platform_env, "package_managers", lambda which=None: ["winget"])
    out = tmp_path / "s.json"
    rc = secure.main(["scan", "--repo", str(repo), "--base", "main", "--out", str(out)],
                     which=lambda n: None)
    assert rc == 3 and not out.exists()
    err = capsys.readouterr().err
    assert "uv tool install semgrep" in err
    assert "winget install --id Gitleaks.Gitleaks -e" in err


def test_install_tip_uses_platform_env(monkeypatch):
    monkeypatch.setattr(platform_env, "system", lambda: "macos")
    monkeypatch.setattr(platform_env, "package_managers", lambda which=None: ["brew"])
    assert secure.install_tip("osv-scanner") == "brew install osv-scanner"
    assert secure.install_tip("npm") == "install Node.js (npm)"
    assert not hasattr(secure, "INSTALL")


def test_scan_writes_record_with_diff_hash(repo, tmp_path):
    f = findings.Finding.create("semgrep", "r1", "a.py", 1, "high", "bad")
    out = tmp_path / "s.json"
    rc = secure.main(["scan", "--repo", str(repo), "--base", "main", "--out", str(out)],
                     which=lambda n: "/x", scan_fn=fake_scan([f]))
    assert rc == 0
    rec = json.loads(out.read_text())
    assert rec["diff_hash"] == findings.diff_hash(repo, "main", "HEAD")
    assert rec["head"] == git(repo, "rev-parse", "HEAD")
    assert rec["findings"][0]["status"] == "open"


def test_scan_error_stops_and_writes_nothing(repo, tmp_path, capsys):
    def boom(repo, base, **kw):
        raise scan.ScanError("pip-audit", "pip-audit is not installed")

    out = tmp_path / "s.json"
    rc = secure.main(["scan", "--repo", str(repo), "--base", "main", "--out", str(out)],
                     which=lambda n: "/x", scan_fn=boom)
    assert rc == 3 and not out.exists()
    assert "uv tool install pip-audit" in capsys.readouterr().err


@pytest.mark.parametrize("tool", ["git", "unknown-tool"])
def test_non_scanner_error_gets_no_install_hint(repo, tmp_path, capsys, tool):
    # A failed clone, fetch or rev-parse is not a missing install: the message names no installer.
    def boom(repo, base, **kw):
        raise scan.ScanError(tool, "fetch failed")

    out = tmp_path / "s.json"
    rc = secure.main(["scan", "--repo", str(repo), "--base", "main", "--out", str(out)],
                     which=lambda n: "/x", scan_fn=boom)
    err = capsys.readouterr().err
    assert rc == 3 and not out.exists()
    assert "fetch failed" in err and "install:" not in err


def run_scan(repo, out, found, capsys=None):
    return secure.main(["scan", "--repo", str(repo), "--base", "main", "--out", str(out)],
                       which=lambda n: "/x", scan_fn=fake_scan(found))


def set_status(out, status):
    rec = json.loads(out.read_text())
    rec["findings"][0]["status"] = status
    out.write_text(json.dumps(rec))


def test_stamp_subcommand_is_gone(repo, tmp_path):
    with pytest.raises(SystemExit):
        secure.main(["stamp", "--repo", str(repo), "--base", "main", "--out", str(tmp_path / "s.json")])


def test_rescan_refreshes_head_and_hash_after_new_commit(repo, tmp_path):
    out = tmp_path / "s.json"
    run_scan(repo, out, [])
    (repo / "a.py").write_text("x = 3\n")
    git(repo, "commit", "-qam", "fix")
    run_scan(repo, out, [])
    rec = json.loads(out.read_text())
    assert rec["head"] == git(repo, "rev-parse", "HEAD")
    assert rec["diff_hash"] == findings.diff_hash(repo, "main", "HEAD")


def test_rediscovered_fixed_reopens(repo, tmp_path):
    f = findings.Finding.create("semgrep", "r1", "a.py", 1, "high", "bad")
    out = tmp_path / "s.json"
    run_scan(repo, out, [f])
    set_status(out, "fixed")
    run_scan(repo, out, [f])
    assert json.loads(out.read_text())["findings"][0]["status"] == "open"


@pytest.mark.parametrize("status", ["false-positive", "accepted-risk", "proposed-false-positive"])
def test_rescan_never_changes_closed_or_proposed(repo, tmp_path, status):
    f = findings.Finding.create("semgrep", "r1", "a.py", 1, "high", "bad")
    out = tmp_path / "s.json"
    run_scan(repo, out, [f])
    set_status(out, status)
    rec = json.loads(out.read_text())
    rec["findings"][0].update(reason="why it is safe", closed_by="review")
    out.write_text(json.dumps(rec))
    run_scan(repo, out, [f])
    kept = json.loads(out.read_text())["findings"][0]
    assert kept["status"] == status
    assert kept["reason"] == "why it is safe"
    assert kept["closed_by"] == "review"


def test_not_rediscovered_left_alone(repo, tmp_path):
    f = findings.Finding.create("semgrep", "r1", "a.py", 1, "high", "bad")
    out = tmp_path / "s.json"
    run_scan(repo, out, [f])
    set_status(out, "fixed")
    run_scan(repo, out, [])
    assert json.loads(out.read_text())["findings"][0]["status"] == "fixed"


def test_not_rediscovered_label_in_output(repo, tmp_path, capsys):
    f = findings.Finding.create("semgrep", "r1", "a.py", 1, "high", "bad")
    out = tmp_path / "s.json"
    run_scan(repo, out, [f])
    capsys.readouterr()
    run_scan(repo, out, [])
    text = capsys.readouterr().out
    assert "not rediscovered" in text and f.id in text


def test_corrupt_record_exits_2_with_message(repo, tmp_path, capsys):
    out = tmp_path / "s.json"
    out.write_text("{not json")
    rc = run_scan(repo, out, [])
    assert rc == 2
    assert "not valid JSON" in capsys.readouterr().err
    assert out.read_text() == "{not json"


# --- verify (what `pr` checks before it opens anything) ---


def verify(repo, out):
    return secure.main(["verify", "--repo", str(repo), "--base", "main", "--file", str(out)])


def test_verify_clean_record_passes(repo, tmp_path, capsys):
    out = tmp_path / "s.json"
    run_scan(repo, out, [])
    assert verify(repo, out) == 0


def test_verify_stale_after_new_commit(repo, tmp_path, capsys):
    out = tmp_path / "s.json"
    run_scan(repo, out, [])
    (repo / "a.py").write_text("x = 9\n")
    git(repo, "commit", "-qam", "later")
    assert verify(repo, out) == 4
    assert "diff_hash" in capsys.readouterr().err


def test_verify_missing_file_is_stale(repo, tmp_path):
    assert verify(repo, tmp_path / "none.json") == 4


def test_verify_open_finding_blocks(repo, tmp_path, capsys):
    f = findings.Finding.create("semgrep", "r1", "a.py", 1, "high", "bad")
    out = tmp_path / "s.json"
    run_scan(repo, out, [f])
    assert verify(repo, out) == 5
    assert f.id in capsys.readouterr().err


def test_verify_lists_proposed_and_exits_6(repo, tmp_path, capsys):
    f = findings.Finding.create("semgrep", "r1", "a.py", 1, "high", "bad")
    out = tmp_path / "s.json"
    run_scan(repo, out, [f])
    set_status(out, "proposed-false-positive")
    assert verify(repo, out) == 6
    captured = capsys.readouterr()
    assert json.loads(captured.out)["proposed"][0]["id"] == f.id
    assert "reviewer" in captured.err


@pytest.mark.parametrize("status", ["false-positive", "accepted-risk"])
def test_verify_closure_passes_only_with_closed_by(repo, tmp_path, status):
    f = findings.Finding.create("semgrep", "r1", "a.py", 1, "high", "bad")
    out = tmp_path / "s.json"
    run_scan(repo, out, [f])
    rec = json.loads(out.read_text())
    rec["findings"][0].update(status=status, reason="why", closed_by=None)
    out.write_text(json.dumps(rec))
    assert verify(repo, out) == 5
    rec["findings"][0]["closed_by"] = "owner"
    out.write_text(json.dumps(rec))
    assert verify(repo, out) == 0


@pytest.mark.parametrize("closed_by", ["  ", ""])
def test_verify_rejects_blank_closed_by(repo, tmp_path, closed_by):
    f = findings.Finding.create("semgrep", "r1", "a.py", 1, "high", "bad")
    out = tmp_path / "s.json"
    run_scan(repo, out, [f])
    rec = json.loads(out.read_text())
    rec["findings"][0].update(status="false-positive", reason="why", closed_by=closed_by)
    out.write_text(json.dumps(rec))
    assert verify(repo, out) == 5


def _closed_record(repo, tmp_path, **fields):
    f = findings.Finding.create("semgrep", "r1", "a.py", 1, "high", "bad")
    out = tmp_path / "s.json"
    run_scan(repo, out, [f])
    rec = json.loads(out.read_text())
    rec["findings"][0].update(fields)
    out.write_text(json.dumps(rec))
    return out


@pytest.mark.parametrize("reason", [None, "", "   "])
def test_verify_rejects_reviewer_closure_without_reason(repo, tmp_path, reason):
    out = _closed_record(repo, tmp_path, status="false-positive", closed_by="review", reason=reason)
    assert verify(repo, out) == 5


def test_verify_rejects_closure_with_missing_reason_key(repo, tmp_path):
    out = _closed_record(repo, tmp_path, status="false-positive", closed_by="review")
    rec = json.loads(out.read_text())
    del rec["findings"][0]["reason"]
    out.write_text(json.dumps(rec))
    assert verify(repo, out) == 5


def test_verify_accepts_reviewer_closure_with_reason_and_closed_by(repo, tmp_path):
    out = _closed_record(repo, tmp_path, status="false-positive", closed_by="review", reason="test fixture only")
    assert verify(repo, out) == 0


def test_verify_still_accepts_old_owner_closure(repo, tmp_path):
    out = _closed_record(repo, tmp_path, status="accepted-risk", closed_by="owner", reason="internal tool")
    assert verify(repo, out) == 0


# --- waivers (.cta/waivers.toml, read from HEAD) ---

RULE = "example.iac.storage-default-key"
REASON = "Provider keys are the decision."
WAIVER = f'[[waiver]]\nrule = "{RULE}"\npaths = ["a.py"]\nreason = "{REASON}"\n'


def hit(tool="semgrep"):
    return findings.Finding.create(tool, RULE, "a.py", 1, "medium", "m")


def commit_waivers(repo, text):
    path = repo / ".cta" / "waivers.toml"
    path.parent.mkdir(exist_ok=True)
    path.write_text(text)
    git(repo, "add", "-f", ".cta/waivers.toml")
    git(repo, "commit", "-q", "-m", "waivers")


def entry(out):
    return json.loads(out.read_text())["findings"][0]


def edit_entry(out, **fields):
    rec = json.loads(out.read_text())
    rec["findings"][0].update(fields)
    out.write_text(json.dumps(rec))


def test_match_is_recorded_waived_and_verifies(repo, tmp_path):
    commit_waivers(repo, WAIVER)
    out = tmp_path / "s.json"
    run_scan(repo, out, [hit()])
    got = entry(out)
    assert (got["status"], got["reason"], got["closed_by"]) == ("waived", REASON, "waivers.toml")
    assert verify(repo, out) == 0


@pytest.mark.parametrize("before, after", [
    ("open", "waived"), ("fixed", "waived"), ("proposed-false-positive", "waived"),
    ("false-positive", "false-positive"), ("accepted-risk", "accepted-risk"),
])
def test_rediscovered_entry_with_a_match(repo, tmp_path, before, after):
    out = tmp_path / "s.json"
    run_scan(repo, out, [hit()])
    edit_entry(out, status=before, reason="why", closed_by="review")
    commit_waivers(repo, WAIVER)
    run_scan(repo, out, [hit()])
    got = entry(out)
    assert got["status"] == after
    assert got["reason"] == (REASON if after == "waived" else "why")
    assert got["closed_by"] == ("waivers.toml" if after == "waived" else "review")


def test_removed_waiver_reopens(repo, tmp_path):
    commit_waivers(repo, WAIVER)
    out = tmp_path / "s.json"
    run_scan(repo, out, [hit()])
    commit_waivers(repo, "")
    run_scan(repo, out, [hit()])
    got = entry(out)
    assert (got["status"], got["reason"], got["closed_by"]) == ("open", None, None)


def test_waived_finding_no_longer_found_is_dropped(repo, tmp_path, capsys):
    commit_waivers(repo, WAIVER)
    out = tmp_path / "s.json"
    run_scan(repo, out, [hit()])
    capsys.readouterr()
    run_scan(repo, out, [])
    assert json.loads(out.read_text())["findings"] == []
    assert "not rediscovered" not in capsys.readouterr().out
    assert verify(repo, out) == 0


def test_hand_written_waived_is_refused(repo, tmp_path, capsys):
    out = tmp_path / "s.json"
    run_scan(repo, out, [hit()])
    edit_entry(out, status="waived", reason=REASON, closed_by="waivers.toml")
    assert verify(repo, out) == 5
    assert hit().id in capsys.readouterr().err


def test_invalid_waiver_file_waives_nothing(repo, tmp_path, capsys):
    commit_waivers(repo, "not = = toml\n")
    out = tmp_path / "s.json"
    assert run_scan(repo, out, [hit()]) == 0
    assert entry(out)["status"] == "open"
    assert "not valid TOML" in capsys.readouterr().err
    edit_entry(out, status="waived", reason=REASON, closed_by="waivers.toml")
    assert verify(repo, out) == 5
    assert "not valid TOML" in capsys.readouterr().err


def test_secret_is_never_waived(repo, tmp_path):
    commit_waivers(repo, WAIVER)
    out = tmp_path / "s.json"
    run_scan(repo, out, [hit("gitleaks")])
    assert entry(out)["status"] == "open"


@pytest.mark.parametrize("field, value", [("severity", "urgent"), ("line", "one")])
def test_malformed_waived_entry_is_refused(repo, tmp_path, capsys, field, value):
    commit_waivers(repo, WAIVER)
    out = tmp_path / "s.json"
    run_scan(repo, out, [hit()])
    edit_entry(out, **{"status": "waived", field: value})
    assert verify(repo, out) == 5
    assert hit().id in capsys.readouterr().err


def test_scan_of_a_subdirectory_uses_the_root_waiver_file(repo, tmp_path):
    commit_waivers(repo, WAIVER)
    (repo / "sub").mkdir()
    out = tmp_path / "s.json"
    run_scan(repo / "sub", out, [hit()])
    assert entry(out)["status"] == "waived"
    assert verify(repo / "sub", out) == 0
