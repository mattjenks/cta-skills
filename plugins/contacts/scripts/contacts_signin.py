#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""One-time sign-in to Google Contacts. The owner runs it in a terminal.

Google's installed-app flow with PKCE and a loopback address (RFC 8252, RFC 7636, RFC 9207).
It stores the sign-in in the Keychain. It prints fixed sentences and the sign-in page address only.
"""

from __future__ import annotations

import base64
import contextlib
import getpass
import hashlib
import hmac
import http.server
import secrets
import socket
import subprocess
import sys
import threading
import time
import warnings
import webbrowser
from urllib.parse import parse_qs, urlencode, urlsplit

from contacts_google import GoogleError, Send, SignIn, encode_signin, http_send, token_request

SCOPE = "https://www.googleapis.com/auth/contacts"
SERVICE = "cta-" + "contacts"
ACCOUNT = "google"
_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
_ISSUER = "https://accounts.google.com"
_ITEM = ["-s", SERVICE, "-a", ACCOUNT]
_FIND = "find-" + "generic-password"
# `security -i` splits a line longer than 4,095 characters into two commands.
_MAX_ENCODED = 3500
_REQUEST_SECONDS = 5
_KEYCHAIN_SECONDS = 60
CONNECTION_SECONDS = 5
PAGE = b"You can close this tab and go back to the terminal.\n"


class SignInError(Exception):
    """Holds a fixed sentence only."""


def _redirect(port: int) -> str:
    return f"http://127.0.0.1:{port}"


def auth_url(client_id: str, port: int, state: str, verifier: str) -> str:
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=")
    return _AUTH_URL + "?" + urlencode({
        "client_id": client_id,
        "redirect_uri": _redirect(port),
        "response_type": "code",
        "scope": SCOPE,
        "state": state,
        "code_challenge": challenge.decode(),
        "code_challenge_method": "S256",
    })


def _judge(query: dict[str, list[str]]) -> str | SignInError:
    """The code, or why this answer ends the sign-in. The state has already matched."""
    unusable = SignInError("Google's answer was not usable. Run the sign-in again.")
    if any(len(values) > 1 for values in query.values()):
        return unusable
    if query.get("iss") != [_ISSUER]:
        return SignInError("The answer did not name Google as its issuer. Nothing was stored.")
    error, code = query.get("error"), query.get("code", [""])[0]
    if error and "code" not in query:
        if error == ["access_denied"]:
            return SignInError("Access to contacts was not allowed. Nothing was stored.")
        return SignInError("Google reported a sign-in error. Nothing was stored.")
    return code if code and not error else unusable


class _Reply(http.server.BaseHTTPRequestHandler):
    """Takes Google's answer from the browser. It writes no log and echoes nothing."""

    def setup(self):
        self.timeout = CONNECTION_SECONDS
        super().setup()
        # The socket timeout restarts with each byte, so a timer limits the whole connection.
        self._timer = threading.Timer(CONNECTION_SECONDS, self._cut)
        self._timer.daemon = True
        self._timer.start()

    def _cut(self):
        with contextlib.suppress(OSError):
            self.connection.shutdown(socket.SHUT_RDWR)

    def finish(self):
        self._timer.cancel()
        super().finish()

    def do_GET(self):
        parts = urlsplit(self.path)
        query = parse_qs(parts.query, keep_blank_values=True)
        state = query.get("state", [])
        expected = self.server.state.encode()
        if parts.path != "/" or len(state) != 1 or not hmac.compare_digest(state[0].encode(), expected):
            self.send_error(404)
            return
        self.server.outcome = _judge(query)
        self._page(200, PAGE)

    def send_error(self, code, message=None, explain=None):
        self._page(code, b"Not found.\n")

    def _page(self, status: int, body: bytes):
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass


def wait_for_code(listener: http.server.HTTPServer, state: str, seconds: float = 300) -> str:
    listener.RequestHandlerClass = _Reply
    listener.handle_error = lambda request, client_address: None  # the default prints a traceback
    listener.state, listener.outcome = state, None
    deadline = time.monotonic() + seconds
    try:
        while listener.outcome is None:
            left = deadline - time.monotonic()
            if left <= 0:
                raise SignInError("No answer came from the browser in time. Run the sign-in again.")
            listener.timeout = left
            listener.handle_request()
    finally:
        listener.server_close()
    if isinstance(listener.outcome, SignInError):
        raise listener.outcome
    return listener.outcome


def exchange(client_id: str, client_secret: str, code: str, verifier: str, port: int, send: Send) -> SignIn:
    fields = {"client_id": client_id, "client_secret": client_secret, "code": code, "code_verifier": verifier,
              "grant_type": "authorization_code", "redirect_uri": _redirect(port)}
    reply = token_request(fields, send, _REQUEST_SECONDS)
    scope, refresh_token = reply.get("scope"), reply.get("refresh_token")
    if not isinstance(scope, str) or SCOPE not in scope.split(" "):
        raise SignInError("Google did not grant access to contacts. Run the sign-in again and allow it.")
    if not isinstance(refresh_token, str) or not refresh_token:
        raise SignInError("Google did not return a lasting sign-in. Nothing was stored.")
    return SignIn(client_id, client_secret, refresh_token)


def store(signin: SignIn, keychain: str = "", ask: bool = True, run=subprocess.run) -> None:
    """Replace the Keychain item. The value goes through standard input, never an argument list."""
    encoded = encode_signin(signin)
    if len(encoded) > _MAX_ENCODED:
        raise SignInError("The sign-in is too long for the Keychain tool. Nothing was stored.")
    where = [keychain] if keychain else []
    trust = ' -T ""' if ask else ""  # no program may read the item without asking
    line = f"add-generic-password {' '.join(_ITEM)}{trust} -w {encoded}"
    if keychain:
        line += f' "{keychain}"'

    def security(args, text=None):
        try:
            # By full path, so no `security` program on PATH can receive the sign-in.
            return run(["/usr/bin/security", *args], input=text, capture_output=True, text=True,
                       timeout=_KEYCHAIN_SECONDS).returncode
        except (OSError, subprocess.SubprocessError):
            raise SignInError("The Keychain tool did not finish. Run the sign-in again.") from None

    # An absent item is fine. If an old one stays, the add fails, because it never overwrites.
    security(["delete-generic-password", *_ITEM, *where])
    if security(["-i"], line + "\n") != 0 or security([_FIND, *_ITEM, *where]) != 0:
        raise SignInError("The Keychain did not store the sign-in. Run the sign-in again.")


def _ask() -> tuple[str, str]:
    client_id = input("Client ID: ").strip()
    with warnings.catch_warnings():
        # getpass warns, then reads with the text showing, when it cannot hide it.
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            client_secret = getpass.getpass("Client secret: ").strip()
        except getpass.GetPassWarning:
            raise SignInError("This terminal cannot hide the secret. Use another terminal.") from None
    if not client_id or not client_secret:
        raise SignInError("The Client ID and the Client secret are both needed.")
    return client_id, client_secret


def _sign_in() -> None:
    client_id, client_secret = _ask()
    verifier, state = secrets.token_urlsafe(64), secrets.token_urlsafe(32)
    with http.server.HTTPServer(("127.0.0.1", 0), _Reply) as listener:
        port = listener.server_address[1]
        url = auth_url(client_id, port, state, verifier)
        print("Opening Google's sign-in page. If no page opens, paste this address into your browser:")
        print(url, flush=True)
        with contextlib.suppress(webbrowser.Error):
            webbrowser.open(url)
        code = wait_for_code(listener, state)
    store(exchange(client_id, client_secret, code, verifier, port, http_send), run=subprocess.run)


def main() -> int:
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        print("Run the sign-in yourself, in a terminal.", file=sys.stderr)
        return 2
    try:
        _sign_in()
    except SignInError as error:
        message = str(error)
    except GoogleError as error:
        # "signed_out" here means Google refused the values just sent.
        message = ("Google did not accept the code, Client ID or Client secret. Run the sign-in again."
                   if error.kind == "signed_out" else str(error))
    except (KeyboardInterrupt, EOFError):
        message = "The sign-in was stopped. Run it again."
    except Exception:  # a traceback could show a value
        message = "The sign-in failed. Run it again."
    else:
        print("Signed in.")
        return 0
    print(message, file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
