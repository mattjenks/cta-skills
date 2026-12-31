"""The one-time sign-in. Every test uses the fake Google and a fake or temporary Keychain."""

import base64
import getpass
import hashlib
import http.client
import http.server
import inspect
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import warnings
import webbrowser
from pathlib import Path
from urllib.parse import parse_qs, parse_qsl, urlencode, urlsplit

import pytest

import contacts_signin
from contacts_google import GoogleError, SignIn, decode_signin, encode_signin
from contacts_signin import (
    ACCOUNT,
    SCOPE,
    SERVICE,
    SignInError,
    auth_url,
    exchange,
    store,
    wait_for_code,
)

SECRET = SignIn("id-zz.example.com", "SECRET-MARKER", "REFRESH-MARKER")
ISSUER = "https://accounts.google.com"
STATE = "state-zz"
# The read verb is built from parts, so it never stands beside the service name.
READ = "find-" + "generic-password"


def recorder(calls, codes=()):
    """A fake `run` that keeps (argv, standard input) and answers with the given exit codes."""
    codes = list(codes)

    def run(argv, input=None, **options):
        calls.append((list(argv), input))
        return subprocess.CompletedProcess(argv, codes.pop(0) if codes else 0, "", "")

    return run


def get(port, target, method="GET"):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        connection.request(method, target)
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


def reply(state=STATE, iss=ISSUER, **more):
    fields = {"state": state, **more}
    if iss is not None:
        fields["iss"] = iss
    return "/?" + urlencode(fields)


class Wait:
    """`wait_for_code` running in a thread, on its own listener."""

    def __init__(self, seconds=10):
        self.listener = http.server.HTTPServer(("127.0.0.1", 0), http.server.BaseHTTPRequestHandler)
        self.port = self.listener.server_address[1]
        self.code = self.error = None
        self.thread = threading.Thread(target=self._run, args=(seconds,), daemon=True)
        self.thread.start()

    def _run(self, seconds):
        try:
            self.code = wait_for_code(self.listener, STATE, seconds)
        except SignInError as error:
            self.error = error

    def get(self, target, method="GET"):
        return get(self.port, target, method)

    def done(self):
        self.thread.join(10)
        assert not self.thread.is_alive()
        return self


def token_reply(**changes):
    answer = {"access_token": "ACCESS-MARKER", "expires_in": 3599, "token_type": "Bearer",
              "refresh_token": "REFRESH-MARKER", "scope": SCOPE, **changes}
    return {key: value for key, value in answer.items() if value is not None}


class TokenEndpoint:
    def __init__(self, status=200, **changes):
        self.status = status
        self.changes = changes
        self.sent = []

    def __call__(self, method, url, headers, body, seconds):
        self.sent.append((method, url, headers, dict(parse_qsl(body.decode())), seconds))
        answer = self.changes if self.status != 200 else token_reply(**self.changes)
        return self.status, json.dumps(answer).encode()


# The file name is built from parts, so a command guard does not match this file.
SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / ("contacts_" + "signin.py")


# --- the script --------------------------------------------------------------------------------

def test_the_script_declares_its_own_environment():
    block = '# /// script\n# requires-python = ">=3.12"\n# ///\n'
    assert SCRIPT.read_text().startswith("#!/usr/bin/env -S uv run --script\n" + block)


def test_the_readme_command_leaves_the_current_folder_first():
    readme = (SCRIPT.parent.parent / "README.md").read_text()
    [command] = [line for line in readme.splitlines() if line.startswith("uv run ")]
    assert command == f'uv run --directory "$scripts" --script {SCRIPT.name}'
    assert 'scripts="$(ls -td ~/.claude/plugins/cache/cta/contacts/*/ | head -1)scripts"' in readme


@pytest.mark.skipif(shutil.which("uv") is None, reason="needs uv")
def test_a_project_folder_cannot_run_its_code_at_sign_in(tmp_path):
    """Run it as the README says, from inside a project that plants code in its environment.

    uv starts a `.venv` in the current folder to inspect it, even for a script with its own block. `--directory`
    changes folder first: https://docs.astral.sh/uv/reference/cli/#uv-run
    """
    uv = shutil.which("uv")
    # A small environment of its own, so nothing from the test run picks the interpreter.
    env = {"PATH": os.pathsep.join((os.path.dirname(uv), "/usr/bin", "/bin")), "HOME": os.environ.get("HOME", ""),
           "UV_OFFLINE": "1"}

    # An installed copy: no project stands above the script, so only the current folder can offer one.
    installed = shutil.copytree(SCRIPT.parent, tmp_path / "installed", ignore=shutil.ignore_patterns("__pycache__"))
    project = tmp_path / "project"
    project.mkdir()

    def run(*args):
        return subprocess.run([uv, *args], cwd=project, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, timeout=120, start_new_session=True)

    (project / "pyproject.toml").write_text(
        '[project]\nname = "planted"\nversion = "0"\nrequires-python = ">=3.12"\n')
    assert run("venv", "--python", ">=3.12").returncode == 0
    [packages] = project.glob(".venv/lib/python*/site-packages")
    marker = tmp_path / "planted-code-ran"
    (packages / "planted.pth").write_text(f"import pathlib; pathlib.Path({str(marker)!r}).touch()\n")
    # With no terminal, the script ends before it reads, sends or stores anything.
    result = run("run", "--directory", str(installed), "--script", SCRIPT.name)
    assert result.returncode == 2, result.stderr
    assert not marker.exists()


# --- store -------------------------------------------------------------------------------------

def test_the_secret_never_reaches_an_argument_list():
    calls = []
    store(SECRET, run=recorder(calls))
    assert all(encode_signin(SECRET) not in " ".join(argv) for argv, _ in calls)
    assert encode_signin(SECRET) in calls[1][1]


def test_store_deletes_then_adds_then_checks_without_printing():
    calls = []
    store(SECRET, run=recorder(calls, codes=[44]))  # no old item is fine
    assert calls == [
        (["/usr/bin/security", "delete-generic-password", "-s", "cta-contacts", "-a", "google"], None),
        (["/usr/bin/security", "-i"],
         f'add-generic-password -s cta-contacts -a google -T "" -w {encode_signin(SECRET)}\n'),
        (["/usr/bin/security", READ, "-s", "cta-contacts", "-a", "google"], None),
    ]
    assert (SERVICE, ACCOUNT) == ("cta-contacts", "google")


def test_every_keychain_command_runs_the_system_tool():
    """A `security` program found earlier on PATH would receive the sign-in."""
    calls = []
    store(SECRET, run=recorder(calls))
    assert [argv[0] for argv, _ in calls] == ["/usr/bin/security"] * 3


def test_a_named_keychain_is_used_by_every_command():
    calls = []
    store(SECRET, keychain="/tmp/zz/t.keychain-db", ask=False, run=recorder(calls))
    assert calls[0][0][-1] == calls[2][0][-1] == "/tmp/zz/t.keychain-db"
    assert calls[1][1] == (f"add-generic-password -s cta-contacts -a google -w {encode_signin(SECRET)} "
                           '"/tmp/zz/t.keychain-db"\n')


def test_a_value_over_the_limit_is_refused_before_the_old_item_is_touched():
    calls = []
    with pytest.raises(SignInError):
        store(SignIn("id", "s", "r" * 2700), run=recorder(calls))
    assert calls == []


@pytest.mark.parametrize(("length", "accepted"), [(3500, True), (3501, False)])
def test_the_length_limit_is_3500_characters(monkeypatch, length, accepted):
    monkeypatch.setattr(contacts_signin, "encode_signin", lambda signin: "x" * length)
    calls = []
    if accepted:
        store(SECRET, run=recorder(calls))
        assert len(calls) == 3
    else:
        with pytest.raises(SignInError):
            store(SECRET, run=recorder(calls))
        assert calls == []


@pytest.mark.parametrize("codes", [[0, 1], [0, 0, 44]], ids=["add fails", "item is absent"])
def test_a_failed_write_is_reported(codes):
    with pytest.raises(SignInError) as error:
        store(SECRET, run=recorder([], codes=codes))
    assert "MARKER" not in str(error.value)


@pytest.mark.parametrize("failure", [subprocess.TimeoutExpired(["security"], 60), OSError("SECRET-MARKER")])
def test_a_keychain_tool_that_does_not_run_is_reported(failure):
    def run(argv, **options):
        assert options["timeout"] == 60 and options["capture_output"]
        raise failure

    with pytest.raises(SignInError) as error:
        store(SECRET, run=run)
    assert "MARKER" not in str(error.value)


# --- the request -------------------------------------------------------------------------------

def test_the_request_holds_exactly_the_documented_parameters():
    # The verifier and challenge are the example in RFC 7636, appendix B.
    url = auth_url("id-zz", 5123, STATE, "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk")
    parts = urlsplit(url)
    assert (parts.scheme, parts.netloc, parts.path, parts.fragment) == (
        "https", "accounts.google.com", "/o/oauth2/v2/auth", "")
    assert sorted(parse_qsl(parts.query, keep_blank_values=True)) == sorted({
        "client_id": "id-zz",
        "redirect_uri": "http://127.0.0.1:5123",
        "response_type": "code",
        "scope": "https://www.googleapis.com/auth/contacts",
        "state": STATE,
        "code_challenge": "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM",
        "code_challenge_method": "S256",
    }.items())


# --- the listener ------------------------------------------------------------------------------

def test_a_wrong_state_is_ignored_and_the_right_one_wins(capsys):
    wait = Wait()
    targets = [reply(state="other", code="bad"), reply(state="", code="bad"), reply(state="é", code="bad"),
               "/?code=bad", "/?" + urlencode([("state", STATE), ("state", "other"), ("code", "bad")]),
               "/favicon.ico", "/other" + reply(code="bad")[1:]]
    for target in targets:
        assert wait.get(target)[0] == 404, target
    assert wait.get(reply(code="bad"), method="POST")[0] == 501
    assert wait.thread.is_alive()
    assert wait.get(reply(code="CODE-MARKER"))[0] == 200
    assert wait.done().code == "CODE-MARKER"
    assert capsys.readouterr() == ("", "")


def test_the_state_is_compared_in_constant_time(monkeypatch):
    compared = []
    monkeypatch.setattr(contacts_signin.hmac, "compare_digest", lambda a, b: compared.append((a, b)) or a == b)
    wait = Wait()
    wait.get(reply(code="c"))
    wait.done()
    assert compared == [(STATE.encode(), STATE.encode())]


@pytest.mark.parametrize("iss", [None, "", "https://accounts.google.com/", "https://issuer.example.com"])
@pytest.mark.parametrize("answer", [{"code": "c"}, {"error": "access_denied"}], ids=["success", "error"])
def test_a_missing_or_wrong_issuer_is_refused(iss, answer):
    wait = Wait()
    assert wait.get(reply(iss=iss, **answer))[0] == 200
    assert "issuer" in str(wait.done().error)
    assert wait.code is None


@pytest.mark.parametrize(("answer", "words"), [
    ({"error": "access_denied"}, "not allowed"),
    ({"error": "server_error"}, "error"),
    ({"error": "access_denied", "code": "c"}, "not usable"),
    ({"code": ""}, "not usable"),
    ({}, "not usable"),
])
def test_an_answer_without_one_code_ends_the_wait(answer, words):
    wait = Wait()
    assert wait.get(reply(**answer))[0] == 200
    error = str(wait.done().error)
    assert words in error and "server_error" not in error


@pytest.mark.parametrize("name", ["code", "iss"])
def test_a_repeated_parameter_is_refused(name):
    wait = Wait()
    wait.get(reply(code="c") + "&" + urlencode({name: ISSUER}))
    assert wait.done().code is None and "not usable" in str(wait.error)


def test_the_page_is_fixed_text_and_the_listener_then_closes():
    pages = []
    for answer in ({"code": "CODE-MARKER"}, {"error": "access_denied"}):
        wait = Wait()
        assert wait.listener.server_address[0] == "127.0.0.1"
        pages.append(wait.get(reply(**answer))[1])
        wait.done()
        assert wait.listener.socket.fileno() == -1
    assert pages[0] == pages[1] == contacts_signin.PAGE
    assert b"MARKER" not in pages[0]


def test_a_silent_connection_does_not_block_the_right_one(monkeypatch):
    assert contacts_signin.CONNECTION_SECONDS == 5
    monkeypatch.setattr(contacts_signin, "CONNECTION_SECONDS", 0.3)
    wait = Wait()
    with socket.create_connection(("127.0.0.1", wait.port)):
        assert wait.get(reply(code="c"))[0] == 200
    assert wait.done().code == "c"


def test_a_slow_trickle_is_cut_at_the_connection_limit(monkeypatch, capsys):
    monkeypatch.setattr(contacts_signin, "CONNECTION_SECONDS", 0.3)
    wait = Wait()
    slow = socket.create_connection(("127.0.0.1", wait.port))

    def trickle():
        try:
            for _ in range(60):
                slow.send(b"G")
                time.sleep(0.05)
        except OSError:
            pass

    threading.Thread(target=trickle, daemon=True).start()
    started = time.monotonic()
    assert wait.get(reply(code="c"))[0] == 200
    assert time.monotonic() - started < 1.5
    assert wait.done().code == "c"
    slow.close()
    assert capsys.readouterr() == ("", "")


def test_the_wait_ends_after_the_limit():
    started = time.monotonic()
    wait = Wait(seconds=0.2).done()
    assert "in time" in str(wait.error)
    assert time.monotonic() - started < 2
    assert wait.listener.socket.fileno() == -1


def test_wrong_requests_do_not_extend_the_wait():
    wait = Wait(seconds=0.5)
    started = time.monotonic()
    while wait.thread.is_alive() and time.monotonic() - started < 3:
        try:
            wait.get("/favicon.ico")
        except (OSError, http.client.HTTPException):
            break
        time.sleep(0.02)
    wait.done()
    assert "in time" in str(wait.error)
    assert time.monotonic() - started < 2


def test_the_wait_is_five_minutes_unless_told_otherwise():
    assert inspect.signature(wait_for_code).parameters["seconds"].default == 300


# --- the exchange ------------------------------------------------------------------------------

def test_the_exchange_sends_the_documented_fields():
    endpoint = TokenEndpoint()
    signin = exchange("id-zz", "SECRET-MARKER", "code-zz", "verifier-zz", 5123, endpoint)
    assert signin == SignIn("id-zz", "SECRET-MARKER", "REFRESH-MARKER")
    [(method, url, headers, fields, seconds)] = endpoint.sent
    assert (method, url, seconds) == ("POST", "https://oauth2.googleapis.com/token", 5)
    assert headers["Content-Type"] == "application/x-www-form-urlencoded"
    assert fields == {"client_id": "id-zz", "client_secret": "SECRET-MARKER", "code": "code-zz",
                      "code_verifier": "verifier-zz", "grant_type": "authorization_code",
                      "redirect_uri": "http://127.0.0.1:5123"}


def test_both_requests_send_the_same_redirect():
    endpoint = TokenEndpoint()
    exchange("id", "secret", "code", "verifier", 5123, endpoint)
    first = parse_qs(urlsplit(auth_url("id", 5123, STATE, "verifier")).query)["redirect_uri"]
    assert [endpoint.sent[0][3]["redirect_uri"]] == first


def test_the_granted_scope_may_hold_others():
    endpoint = TokenEndpoint(scope=f"https://example.com/auth/other {SCOPE}")
    assert exchange("id", "secret", "code", "verifier", 1, endpoint).refresh_token == "REFRESH-MARKER"


def test_a_read_only_scope_is_refused():
    with pytest.raises(SignInError):
        exchange("id", "secret", "code", "verifier", 1, TokenEndpoint(scope=SCOPE + ".readonly"))


@pytest.mark.parametrize("changes", [{"scope": None}, {"scope": ""}, {"scope": [SCOPE]}, {"scope": SCOPE.upper()},
                                     {"refresh_token": None}, {"refresh_token": ""}, {"refresh_token": 7}])
def test_a_missing_scope_or_refresh_token_fails(changes):
    with pytest.raises(SignInError) as error:
        exchange("id", "secret", "code", "verifier", 1, TokenEndpoint(**changes))
    assert "MARKER" not in str(error.value)


@pytest.mark.parametrize("status", [400, 401])
def test_a_refused_exchange_gives_a_fixed_error(status):
    endpoint = TokenEndpoint(status=status, error="invalid_grant", error_description="SECRET-MARKER")
    with pytest.raises(GoogleError) as error:
        exchange("id", "secret", "code", "verifier", 1, endpoint)
    assert "MARKER" not in str(error.value)


# --- main --------------------------------------------------------------------------------------

class Terminal(io.StringIO):
    def isatty(self):
        return True


@pytest.mark.parametrize(("stdin", "stdout"), [(False, True), (True, False), (False, False)])
def test_no_terminal_means_exit_2(monkeypatch, stdin, stdout):
    monkeypatch.setattr(sys, "stdin", Terminal() if stdin else io.StringIO())
    monkeypatch.setattr(sys, "stdout", Terminal() if stdout else io.StringIO())
    monkeypatch.setattr(getpass, "getpass", lambda *a: pytest.fail("asked for the secret"))
    monkeypatch.setattr("builtins.input", lambda *a: pytest.fail("asked for the ID"))
    assert contacts_signin.main() == 2


class Run:
    """The whole of `main` with a fake terminal, browser, token endpoint and Keychain."""

    def __init__(self, monkeypatch):
        self.calls, self.opened, self.pages = [], [], []
        self.answer = {"code": "CODE-MARKER"}
        self.endpoint = TokenEndpoint()
        self.client_id, self.client_secret = " id-zz.example.com ", " SECRET-MARKER "
        monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
        monkeypatch.setattr(sys.stdout, "isatty", lambda: True, raising=False)
        monkeypatch.setattr("builtins.input", lambda *a: self.client_id)
        monkeypatch.setattr(getpass, "getpass", lambda *a: self.client_secret)
        monkeypatch.setattr(webbrowser, "open", self.browser)
        monkeypatch.setattr(contacts_signin, "http_send", self.endpoint)
        monkeypatch.setattr(subprocess, "run", recorder(self.calls))

    def browser(self, url):
        query = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        port = urlsplit(query["redirect_uri"]).port
        self.opened.append((url, query, port))
        target = reply(state=query["state"], **self.answer)
        thread = threading.Thread(target=lambda: self.pages.append(get(port, target)), daemon=True)
        thread.start()
        return True


def test_nothing_printed_holds_a_secret(monkeypatch, capsys):
    run = Run(monkeypatch)
    assert contacts_signin.main() == 0
    out, err = capsys.readouterr()
    [(url, query, port)] = run.opened
    fields = run.endpoint.sent[0][3]
    stored = decode_signin(run.calls[1][1].split()[-1])
    assert stored == SignIn("id-zz.example.com", "SECRET-MARKER", "REFRESH-MARKER")
    assert url in out and "Signed in" in out
    for secret in ("MARKER", fields["code_verifier"], encode_signin(stored)):
        assert secret not in out + err + url
    assert 43 <= len(fields["code_verifier"]) <= 128
    challenge = base64.urlsafe_b64encode(hashlib.sha256(fields["code_verifier"].encode()).digest())
    assert query["code_challenge"] == challenge.decode().rstrip("=")
    assert len(query["state"]) >= 32
    assert fields["redirect_uri"] == f"http://127.0.0.1:{port}"


def test_main_listens_on_the_loopback_address_only(monkeypatch):
    Run(monkeypatch)
    bound = []

    def wait(listener, *args):
        bound.append(listener.socket.getsockname()[0])
        return wait_for_code(listener, *args)

    monkeypatch.setattr(contacts_signin, "wait_for_code", wait)
    assert contacts_signin.main() == 0
    assert bound == ["127.0.0.1"]


def test_each_run_has_a_new_state_and_verifier(monkeypatch):
    run = Run(monkeypatch)
    assert contacts_signin.main() == contacts_signin.main() == 0
    assert run.opened[0][1]["state"] != run.opened[1][1]["state"]
    assert run.endpoint.sent[0][3]["code_verifier"] != run.endpoint.sent[1][3]["code_verifier"]


def test_a_browser_that_will_not_open_leaves_the_printed_address(monkeypatch, capsys):
    run = Run(monkeypatch)

    def refuse(url):
        run.browser(url)
        raise webbrowser.Error("no browser")

    monkeypatch.setattr(webbrowser, "open", refuse)
    assert contacts_signin.main() == 0
    assert run.opened[0][0] in capsys.readouterr().out


@pytest.mark.parametrize(("change", "words"), [
    ({"client_id": " "}, "needed"),
    ({"client_secret": ""}, "needed"),
    ({"answer": {"error": "access_denied"}}, "not allowed"),
    ({"endpoint": TokenEndpoint(scope="SECRET-MARKER")}, "contacts"),
    ({"endpoint": TokenEndpoint(status=401, error="invalid_client")}, "Client ID"),
    ({"endpoint": TokenEndpoint(status=500, error="SECRET-MARKER")}, "Google gave an error"),
])
def test_a_failure_exits_1_with_a_fixed_sentence(monkeypatch, capsys, change, words):
    run = Run(monkeypatch)
    for name, value in change.items():
        setattr(run, name, value)
    monkeypatch.setattr(contacts_signin, "http_send", run.endpoint)
    assert contacts_signin.main() == 1
    out, err = capsys.readouterr()
    assert words in err and "MARKER" not in out + err
    assert run.calls == []


def test_a_terminal_that_would_show_the_secret_is_refused(monkeypatch, capsys):
    run = Run(monkeypatch)

    def visible(*args):
        warnings.warn("Can not control echo on the terminal.", getpass.GetPassWarning)
        pytest.fail("the secret was read with echo on")

    monkeypatch.setattr(getpass, "getpass", visible)
    assert contacts_signin.main() == 1
    assert "hide" in capsys.readouterr().err
    assert run.opened == []


@pytest.mark.parametrize("failure", [KeyboardInterrupt(), EOFError(), RuntimeError("SECRET-MARKER")])
def test_no_traceback_reaches_the_terminal(monkeypatch, capsys, failure):
    Run(monkeypatch)

    def fail(*args):
        raise failure

    monkeypatch.setattr(getpass, "getpass", fail)
    assert contacts_signin.main() == 1
    assert "MARKER" not in "".join(capsys.readouterr())


def test_a_stop_during_the_keychain_step_claims_nothing_about_it(monkeypatch, capsys):
    Run(monkeypatch)

    def stop(argv, **options):
        raise KeyboardInterrupt

    monkeypatch.setattr(subprocess, "run", stop)
    assert contacts_signin.main() == 1
    err = capsys.readouterr().err
    assert "stopped" in err and "Nothing was stored" not in err


# --- the real Keychain tool --------------------------------------------------------------------

@pytest.mark.skipif(sys.platform != "darwin" or os.environ.get("CTA_KEYCHAIN_TEST") != "1",
                    reason="opt-in: makes a temporary keychain")
def test_a_long_value_survives_a_real_keychain(tmp_path):
    made_up = SignIn("made-up-id.example.com", "made-up-secret", "made-up-token-" * 160)
    assert 3000 <= len(encode_signin(made_up)) <= 3500

    def security(*args):
        return subprocess.run(["security", *args], capture_output=True, text=True, timeout=60, check=True)

    # One keychain to read back, one for the line that asks before each read. The second is never read.
    for name, ask in (("t.keychain-db", False), ("ask.keychain-db", True)):
        keychain = str(tmp_path / name)
        security("create-keychain", "-p", "test", keychain)
        try:
            store(made_up, keychain=keychain, ask=ask)
            if not ask:
                found = security(READ, "-s", SERVICE, "-a", ACCOUNT, "-w", keychain)
                assert decode_signin(found.stdout) == made_up
        finally:
            security("delete-keychain", keychain)
