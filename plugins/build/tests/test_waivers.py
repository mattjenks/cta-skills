"""Commit-gate waivers: parsing, matching, loading from git, and the CLI."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from findings import Finding
from waivers import (
    WAIVERS, Waiver, WaiverError, changed, ignored, load_commit, load_index, match, parse,
    template, waivable,
)

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "waivers.py"

RULE = "example.iac.storage-default-key.storage-default-key"
GOOD = f'[[waiver]]\nrule = "{RULE}"\npaths = ["stacks/**/reports/*.tf"]\nreason = "Provider keys are the decision."\n'


def f(rule=RULE, path="stacks/dev/reports/main.tf", line=3, tool="semgrep"):
    return Finding.create(tool, rule, path, line, "medium", "m")


def entry(rule=f'"{RULE}"', paths='["stacks/a.tf"]', reason='"A decision."', extra=""):
    lines = ["[[waiver]]"]
    for key, value in (("rule", rule), ("paths", paths), ("reason", reason)):
        if value is not None:
            lines.append(f"{key} = {value}")
    return "\n".join(lines) + "\n" + extra


# --- matching -----------------------------------------------------------------------------------

def test_match_needs_exact_rule_and_path():
    ws = parse(GOOD)
    assert match(f(), ws) == ws[0]
    assert match(f(path="stacks/reports/main.tf"), ws)          # ** spans zero folders
    assert match(f(path="stacks/a/b/reports/main.tf"), ws)
    assert match(f(rule="example.iac.storage-default-key"), ws) is None
    assert match(f(rule=RULE.upper()), ws) is None
    assert match(f(path="stacks/dev/reports/sub/main.tf"), ws) is None
    assert match(f(path="other/stacks/dev/reports/main.tf"), ws) is None


def test_match_treats_other_characters_literally_and_case_sensitively():
    ws = parse(entry(paths='["stacks/[ab]?.tf"]'))
    assert match(f(path="stacks/[ab]?.tf"), ws)
    assert match(f(path="stacks/a1.tf"), ws) is None
    assert match(f(path="stacks/[AB]?.tf"), ws) is None


def test_match_tries_every_path_of_a_waiver():
    ws = parse(entry(paths='["stacks/a.tf", "modules/**"]'))
    assert match(f(path="modules/x/y.tf"), ws) == ws[0]


def test_only_semgrep_rule_findings_are_waivable():
    assert waivable(f())
    assert not waivable(f(tool="gitleaks"))
    assert not waivable(f(tool="osv-scanner"))
    assert not waivable(f(rule="semgrep.skipped-target", line=0))
    assert not waivable(f(rule="semgrep.skipped-target", line=3))
    assert not waivable(f(rule="unknown"))
    assert not waivable(f(line=0))


@pytest.mark.parametrize("rule", [
    "generic.secrets.security.detected-private-key.detected-private-key",
    "python.boto3.security.hardcoded-token.hardcoded-token",
    "java.java-jwt.security.jwt-hardcode.java-jwt-hardcoded-secret",
    "python.flask.security.audit.hardcoded-config.avoid_hardcoded_config_SECRET_KEY",
    "terraform.aws.security.aws-provider-static-credentials.aws-provider-static-credentials",
    "terraform.lang.security.rds-insecure-password-storage-in-source-code.rds-insecure-password-storage-in-source-code",
])
def test_semgrep_secret_rules_are_never_waivable(rule):
    assert not waivable(f(rule=rule))


@pytest.mark.parametrize("rule", [
    "terraform.aws.security.aws-secretsmanager-secret-unencrypted.aws-secretsmanager-secret-unencrypted",
    "yaml.github-actions.security.secrets-inherit.secrets-inherit",
    "python.flask.security.audit.hardcoded-config.avoid_hardcoded_config_DEBUG",
])
def test_rules_that_only_mention_secrets_stay_waivable(rule):
    assert waivable(f(rule=rule))


@pytest.mark.parametrize("finding", [
    f(tool="gitleaks"), f(rule="semgrep.skipped-target"), f(rule="unknown"), f(line=0),
])
def test_match_refuses_an_unwaivable_finding_even_when_named(finding):
    ws = parse(entry(rule=f'"{finding.rule}"', paths=f'["{finding.path}"]'))
    assert ws
    assert match(finding, ws) is None


# --- parsing ------------------------------------------------------------------------------------

BAD_PATHS = ["**/*.tf", "*.tf", "*/a.tf", "/abs/a.tf", "../a.tf", "stacks/../a.tf",
             "stacks\\a.tf", "stacks/a**/b.tf", "./a.tf", "", "stacks/", "stacks//a.tf",
             "C:/abs/a.tf"]

INVALID = {
    "broken toml": "[[waiver]\n",
    "byte order mark": "\ufeff" + GOOD,
    "unknown top-level key": "other = 1\n" + GOOD,
    "unknown entry key": entry(extra='expires = "never"\n'),
    "waiver as a table": GOOD.replace("[[waiver]]", "[waiver]"),
    "waiver as strings": 'waiver = ["a"]\n',
    "missing rule": entry(rule=None),
    "missing paths": entry(paths=None),
    "missing reason": entry(reason=None),
    "empty reason": entry(reason='""'),
    "blank reason": entry(reason='"  "'),
    "number reason": entry(reason="1"),
    "empty rule": entry(rule='""'),
    "wildcard rule": entry(rule='"example.*"'),
    "number rule": entry(rule="1"),
    "empty paths": entry(paths="[]"),
    "paths as string": entry(paths='"stacks/a.tf"'),
    "number path": entry(paths="[1]"),
    **{f"path {p!r}": entry(paths="['" + p + "']") for p in BAD_PATHS},
    "escape in rule": entry(rule='"example.\\u001b"'),
    "escape in paths": entry(paths='["stacks/\\u001b.tf"]'),
    "escape in reason": entry(reason='"A \\u001b decision."'),
    "carriage return in reason": entry(reason='"A\\rB"'),
    "deep nesting": "a = " + "[" * 5000,
    "huge number": "a = " + "9" * 5000,
    "one bad beside a good one": GOOD + entry(reason='""'),
}


@pytest.mark.parametrize("text", INVALID.values(), ids=INVALID.keys())
def test_invalid_files_raise(text):
    with pytest.raises(WaiverError):
        parse(text)


def test_byte_order_mark_is_named():
    with pytest.raises(WaiverError, match="byte order mark"):
        parse("\ufeff" + GOOD)


def test_empty_file_waives_nothing():
    assert parse("") == []


def test_crlf_text_parses():
    assert parse(GOOD.replace("\n", "\r\n")) == parse(GOOD)


def test_reason_may_span_lines_and_hold_tabs():
    ws = parse(entry(reason='"""One\ttab,\ntwo lines."""'))
    assert ws[0].reason == "One\ttab,\ntwo lines."


def test_template_names_rule_and_path_and_is_invalid_until_filled():
    text = template(f())
    assert RULE in text
    assert "stacks/dev/reports/main.tf" in text
    with pytest.raises(WaiverError, match="reason"):
        parse(text)
    filled = parse(text.replace('reason = ""', 'reason = "Decided."'))
    assert match(f(), filled) == filled[0]


# --- loading from git ---------------------------------------------------------------------------

OTHER = entry(rule='"example.iac.other"')


@pytest.fixture(autouse=True)
def _no_user_git_config(tmp_path, monkeypatch):
    for key in [k for k in os.environ if k.startswith("GIT_")]:
        monkeypatch.delenv(key)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))  # holds the default ignore file


def git(cwd, *args, data: bytes | None = None, env=None) -> str:
    cmd = ["git", "-c", "user.name=Ada", "-c", "user.email=ada@example.invalid", "-C", str(cwd)]
    done = subprocess.run([*cmd, *args], check=True, capture_output=True, input=data,
                          env={**os.environ, **(env or {})})
    return done.stdout.decode("utf-8").strip()


@pytest.fixture
def repo(tmp_path):
    path = tmp_path / "repo"
    path.mkdir()
    git(path, "init", "-q", "-b", "main")
    (path / "README.md").write_text("hello\n", encoding="utf-8")
    commit(path)
    return path


def write(repo, text: str | bytes, name: str = WAIVERS):
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8") if isinstance(text, str) else text)


def commit(repo, message="c"):
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)


def loaders(repo):
    """Both loaders over the same content: the staged index, then a commit of it."""
    staged = load_index(repo, None)
    git(repo, "commit", "-q", "--allow-empty", "-m", "c")
    assert load_commit(repo, "HEAD") == staged
    return staged


def test_loaders_give_nothing_when_absent(repo):
    write(repo, GOOD)  # untracked: only the working tree has it
    assert load_index(repo, None) == []
    assert load_commit(repo, "HEAD") == []


def test_load_index_reads_the_staged_text(repo):
    write(repo, GOOD)
    git(repo, "add", WAIVERS)
    write(repo, OTHER)
    assert load_index(repo, None) == parse(GOOD)


def test_load_index_reads_an_explicit_index_file(repo, tmp_path):
    index = str(tmp_path / "other-index")
    write(repo, GOOD)
    git(repo, "add", WAIVERS, env={"GIT_INDEX_FILE": index})
    assert load_index(repo, index) == parse(GOOD)
    assert load_index(repo, None) == []


def test_load_commit_reads_the_named_commit(repo):
    write(repo, GOOD)
    commit(repo)
    first = git(repo, "rev-parse", "HEAD")
    write(repo, OTHER)
    commit(repo)
    assert load_commit(repo, first) == parse(GOOD)
    assert load_commit(repo, "HEAD") == parse(OTHER)


def test_loaders_read_an_executable_file(repo):
    write(repo, GOOD)
    git(repo, "add", WAIVERS)
    git(repo, "update-index", "--chmod=+x", WAIVERS)
    assert loaders(repo) == parse(GOOD)


def assert_both_raise(repo):
    with pytest.raises(WaiverError):
        load_index(repo, None)
    git(repo, "commit", "-q", "-m", "c")
    with pytest.raises(WaiverError):
        load_commit(repo, "HEAD")


def test_loaders_refuse_a_symlink(repo):
    # written straight into the index, so no symlink support is needed on disk
    oid = git(repo, "hash-object", "-w", "--stdin", data=b"elsewhere.toml")
    git(repo, "update-index", "--add", "--cacheinfo", f"120000,{oid},{WAIVERS}")
    assert_both_raise(repo)


def test_loaders_refuse_a_directory(repo):
    write(repo, GOOD, WAIVERS + "/x")
    git(repo, "add", "-A")
    assert_both_raise(repo)


def test_load_index_refuses_an_unmerged_file(repo):
    oid = git(repo, "hash-object", "-w", "--stdin", data=GOOD.encode())
    stages = "".join(f"100644 {oid} {n}\t{WAIVERS}\n" for n in (2, 3))
    git(repo, "update-index", "--index-info", data=stages.encode())
    with pytest.raises(WaiverError):
        load_index(repo, None)


@pytest.mark.parametrize("content", [b"\xff\xfe", b"[[waiver]\n"])
def test_loaders_refuse_an_invalid_file(repo, content):
    write(repo, content)
    git(repo, "add", "-A")
    assert_both_raise(repo)


@pytest.mark.parametrize("ref", ["no-such-ref", "--output=x", ""])
def test_load_commit_bad_ref_is_not_read_as_absent(repo, ref):
    with pytest.raises(WaiverError):
        load_commit(repo, ref)


def test_loaders_outside_a_repository_raise(tmp_path):
    with pytest.raises(WaiverError):
        load_index(tmp_path, None)
    with pytest.raises(WaiverError):
        load_commit(tmp_path, "HEAD")


def test_load_index_broken_index_is_not_read_as_absent(repo, tmp_path):
    index = tmp_path / "broken-index"
    index.write_bytes(b"not an index")
    with pytest.raises(WaiverError):
        load_index(repo, str(index))


def test_loaders_read_the_root_file_from_a_subdirectory_of_a_linked_worktree(repo, tmp_path):
    linked = tmp_path / "linked"
    git(repo, "worktree", "add", "-q", "-b", "side", str(linked))
    write(linked, GOOD)
    write(linked, "x\n", "sub/file.txt")
    git(linked, "add", "-A")
    assert loaders(linked / "sub") == parse(GOOD)


# --- an ignore rule over the file ---------------------------------------------------------------

def test_ignored_names_the_exclude_file_and_line(repo):
    write(repo, "# local\n.cta/\n", ".git/info/exclude")
    found = ignored(repo)
    assert found["source"].endswith("info/exclude")
    assert (found["line"], found["pattern"]) == (2, ".cta/")


def test_ignored_names_the_gitignore_line(repo):
    write(repo, "build/\n\n.cta/\n", ".gitignore")
    assert ignored(repo) == {"source": ".gitignore", "line": 3, "pattern": ".cta/"}


def test_ignored_sees_a_global_ignore_file(repo, tmp_path, monkeypatch):
    excludes = tmp_path / "global-ignore"
    excludes.write_text(".cta/\n", encoding="utf-8")
    config = tmp_path / "global-config"
    config.write_text(f'[core]\nexcludesFile = "{excludes.as_posix()}"\n', encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    found = ignored(repo)
    assert found["source"].endswith("global-ignore")
    assert (found["line"], found["pattern"]) == (1, ".cta/")


@pytest.mark.parametrize("rules", ["", ".cta/active-build\n", ".cta/*\n!.cta/waivers.toml\n"])
def test_ignored_is_none_when_the_file_is_not_ignored(repo, rules):
    write(repo, rules, ".git/info/exclude")
    assert ignored(repo) is None


def test_ignored_reports_a_tracked_file_under_an_ignore_rule(repo):
    write(repo, GOOD)
    commit(repo)
    write(repo, ".cta/\n", ".gitignore")
    assert ignored(repo)["pattern"] == ".cta/"


def test_ignored_from_a_subdirectory_of_a_linked_worktree(repo, tmp_path):
    write(repo, ".cta/\n", ".git/info/exclude")
    linked = tmp_path / "linked"
    git(repo, "worktree", "add", "-q", "-b", "side", str(linked))
    (linked / "sub").mkdir()
    assert ignored(linked / "sub")["line"] == 1


def test_ignored_outside_a_repository_raises(tmp_path):
    with pytest.raises(WaiverError):
        ignored(tmp_path)


# --- what the branch changed, and the command line ----------------------------------------------

def block(name: str, reason: str = "A decision.") -> str:
    return entry(rule=f'"example.iac.{name}"', reason=f'"{reason}"')


def waiver(name: str, reason: str = "A decision.") -> Waiver:
    return Waiver(f"example.iac.{name}", ("stacks/a.tf",), reason)


def branch(repo, base_text: str | None, head_text: str | None):
    """`main` holds `base_text`; the checked-out branch `side` holds `head_text`."""
    if base_text is not None:
        write(repo, base_text)
        commit(repo)
    git(repo, "checkout", "-q", "-b", "side")
    if head_text is None:
        (repo / WAIVERS).unlink(missing_ok=True)
    else:
        write(repo, head_text)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "--allow-empty", "-m", "side")


def test_changed_returns_added_and_edited_entries_only(repo):
    branch(repo, block("kept") + block("edited") + block("removed"),
           block("kept") + block("edited", "A new decision.") + block("added"))
    assert changed(repo, "main") == [waiver("edited", "A new decision."), waiver("added")]


def test_changed_compares_with_the_merge_base(repo):
    branch(repo, block("kept"), block("kept") + block("added"))
    git(repo, "checkout", "-q", "main")
    write(repo, block("kept") + block("added"))  # main gained the same entry later
    commit(repo)
    git(repo, "checkout", "-q", "side")
    assert changed(repo, "main") == [waiver("added")]


def test_changed_lists_everything_when_the_base_had_no_file(repo):
    branch(repo, None, block("added"))
    assert changed(repo, "main") == [waiver("added")]


def test_changed_lists_everything_when_the_base_file_is_invalid(repo):
    branch(repo, "[[waiver]\n", block("one") + block("two"))
    assert changed(repo, "main") == [waiver("one"), waiver("two")]


@pytest.mark.parametrize("base", ["no-such-ref", "--all", ""])
def test_changed_bad_base_raises(repo, base):
    branch(repo, None, block("added"))
    with pytest.raises(WaiverError):
        changed(repo, base)


def cli(*args):
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True)


def test_cli_ignored_prints_json(repo):
    clear = cli("ignored", "--repo", str(repo))
    assert (clear.returncode, json.loads(clear.stdout)) == (0, None)
    write(repo, ".cta/\n", ".gitignore")
    hit = cli("ignored", "--repo", str(repo))
    assert (hit.returncode, json.loads(hit.stdout)) == (
        0, {"source": ".gitignore", "line": 1, "pattern": ".cta/"})


def test_cli_changed_prints_json(repo):
    branch(repo, None, block("added"))
    done = cli("changed", "--repo", str(repo), "--base", "main")
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == [
        {"rule": "example.iac.added", "paths": ["stacks/a.tf"], "reason": "A decision."}]


def test_cli_invalid_head_file_exits_2(repo):
    branch(repo, None, "[[waiver]\n")
    done = cli("changed", "--repo", str(repo), "--base", "main")
    assert (done.returncode, done.stdout) == (2, b"")
    assert b"not valid TOML" in done.stderr
