"""doctor: which tools are present, what to install, and the long-paths setting."""

import json
import sys

import doctor


def finder(missing=()):
    return lambda name: None if name in missing else f"/bin/{name}"


def by_name(rep):
    return {t["name"]: t for t in rep["tools"]}


def test_report_all_found(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    rep = doctor.report(which=finder())
    assert rep["missing_required"] == []
    assert rep["system"] == "macos"
    assert rep["package_managers"] == ["brew"]
    assert all(t["found"] and t["path"] for t in rep["tools"])
    assert all(t["install"] for t in rep["tools"])
    assert {t["name"]: t["required"] for t in rep["tools"]} == {
        "git": "always", "semgrep": "always", "gitleaks": "always",
        "gh": "pr", "osv-scanner": "manifests", "pip-audit": "manifests"}


def test_report_missing_required(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    rep = doctor.report(which=finder({"gitleaks", "gh"}))
    assert rep["missing_required"] == ["gitleaks"]
    tool = by_name(rep)["gitleaks"]
    assert tool["found"] is False and tool["path"] is None
    assert tool["install"] == "brew install gitleaks"
    assert by_name(rep)["gh"]["found"] is False
    assert all(t["install"] for t in rep["tools"])


def test_install_never_empty_without_package_manager(monkeypatch):
    for platform in ("darwin", "linux", "win32"):
        monkeypatch.setattr(sys, "platform", platform)
        rep = doctor.report(which=lambda name: None, git_config=lambda: "")
        assert rep["package_managers"] == []
        assert all(t["install"] for t in rep["tools"]), platform


def test_longpaths_null_off_windows(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    assert doctor.report(which=finder(), git_config=lambda: "true")["longpaths"] is None


def test_longpaths_on_windows_reads_git(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    assert doctor.report(which=finder(), git_config=lambda: "true\n")["longpaths"] is True
    assert doctor.report(which=finder(), git_config=lambda: "")["longpaths"] is False
    assert doctor.report(which=finder(), git_config=lambda: "false")["longpaths"] is False


def test_cli_exit_codes(monkeypatch, capsys):
    monkeypatch.setattr(sys, "platform", "darwin")
    assert doctor.main([], which=finder()) == 0
    assert json.loads(capsys.readouterr().out)["missing_required"] == []
    assert doctor.main([], which=finder({"semgrep"})) == 1
    assert json.loads(capsys.readouterr().out)["missing_required"] == ["semgrep"]
