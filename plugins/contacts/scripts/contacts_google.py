"""The Google adapter: the only code that talks to Google.

Errors are fixed sentences. They never hold Google's reply, a value or a secret.
"""

from __future__ import annotations

import base64
import json
import re
import socket
import ssl
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, ProxyHandler, Request, build_opener

from contacts_core import NUMBER_KEY, SEARCH_LIMIT, Contact, Value, WriteRequest, clean_text, is_number, same_name

_API = "https://people.googleapis.com/v1"
_TOKEN_URL = "https://oauth2.googleapis.com/token"
_ALLOWED = {(parts.scheme, parts.netloc) for parts in map(urlsplit, (_API, _TOKEN_URL))}
_REQUEST_SECONDS = 5
# People API guide "Read and Manage Contacts", section "Search the user's contacts": after the warm-up, "Send
# search request after several seconds". The method reference for people.searchContacts asks for the warm-up.
_WARMUP_SECONDS = 3
_MAX_BYTES = 20 * 1024 * 1024
_CHUNK = 65536

_CONTACT_ID = re.compile(r"people/[A-Za-z0-9_-]{1,128}")
_GROUP_ID = re.compile(r"contactGroups/[A-Za-z0-9_-]{1,128}")
_SEARCH_FIELDS = "names,nicknames,organizations,memberships,phoneNumbers,emailAddresses,userDefined"
_PERSON_FIELDS = ("names,nicknames,organizations,memberships,phoneNumbers,emailAddresses,addresses,"
                  "userDefined,metadata")
_PERSON = {"personFields": _PERSON_FIELDS, "sources": "READ_SOURCE_TYPE_CONTACT"}

ERRORS = {
    "signed_out": "Google is not signed in. Run the sign-in command from the contacts plugin's README.",
    "keychain_denied": "The Keychain did not give the sign-in. Allow it to use Google Contacts.",
    "keychain_timeout": "The Keychain question was not answered in time.",
    "refused": "Google refused the request.",
    "rate_limited": "Google's request limit is reached. Try again later.",
    "offline": "Google cannot be reached.",
    "slow": "Google did not answer in time.",
    "server_error": "Google gave an error or an unreadable reply.",
    "bad_request": "The request was not valid.",
    "not_found": "Google does not have that contact or label.",
    "conflict": "The contact or label changed during the write. Nothing was written.",
    "changed": "The contact's name no longer matches. Nothing was written.",
    "unknown_outcome": "Google did not confirm the write. Check the contact in a few minutes.",
}

Send = Callable[[str, str, dict[str, str], bytes | None, float], tuple[int, bytes]]


class GoogleError(Exception):
    def __init__(self, kind: str):
        super().__init__(ERRORS[kind])
        self.kind = kind


@dataclass(frozen=True)
class SignIn:
    client_id: str
    client_secret: str = field(repr=False)
    refresh_token: str = field(repr=False)


def encode_signin(signin: SignIn) -> str:
    return base64.urlsafe_b64encode(json.dumps(asdict(signin)).encode()).decode()


def decode_signin(text: str) -> SignIn:
    try:
        data = json.loads(base64.b64decode(text.strip().encode("ascii"), altchars=b"-_", validate=True))
        values = [data[key] for key in ("client_id", "client_secret", "refresh_token")]
    except (ValueError, TypeError, KeyError, RecursionError):
        raise GoogleError("signed_out") from None
    if not all(isinstance(value, str) and value for value in values):
        raise GoogleError("signed_out")
    return SignIn(*values)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def http_send(method: str, url: str, headers: dict[str, str], body: bytes | None,
              seconds: float) -> tuple[int, bytes]:
    """One request to an allowed host, with no proxy and no redirect."""
    parts = urlsplit(url)
    if (parts.scheme, parts.netloc) not in _ALLOWED:
        raise GoogleError("bad_request")
    deadline = time.monotonic() + seconds
    opener = build_opener(ProxyHandler({}), HTTPSHandler(context=ssl.create_default_context()), _NoRedirect())
    try:
        response = opener.open(Request(url, data=body, headers=headers, method=method), timeout=seconds)
    except HTTPError as error:
        response = error
    with response:
        chunks, size = [], 0
        while True:
            if time.monotonic() >= deadline:
                raise TimeoutError
            chunk = response.read1(_CHUNK)
            if not chunk:
                break
            size += len(chunk)
            if size > _MAX_BYTES:
                raise OSError("the reply is too large")
            chunks.append(chunk)
        # read1 ends quietly when the connection drops before the promised length.
        if response.length:
            raise ConnectionError("the reply was cut off")
        return response.status, b"".join(chunks)


def _transport_kind(error: Exception, write: bool) -> str:
    reason = error.reason if isinstance(error, URLError) else error
    if isinstance(reason, (socket.gaierror, ConnectionRefusedError)):
        return "offline"  # nothing was sent
    if write:
        return "unknown_outcome"
    return "slow" if isinstance(reason, TimeoutError) else "offline"


def _status_kind(status: int) -> str:
    known = {401: "signed_out", 403: "refused", 404: "not_found", 409: "conflict", 429: "rate_limited"}
    return known.get(status, "bad_request" if 400 <= status < 500 else "server_error")


def _transmit(send: Send, method: str, url: str, headers: dict[str, str], body: bytes | None,
              seconds: float, write: bool) -> tuple[int, bytes]:
    try:
        return send(method, url, headers, body, seconds)
    except GoogleError:
        raise
    except Exception as error:
        raise GoogleError(_transport_kind(error, write)) from None


def _json(raw: bytes) -> dict | None:
    try:
        reply = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    return reply if isinstance(reply, dict) else None


def _reply(status: int, raw: bytes, write: bool = False) -> dict:
    """The body of a good reply. A write that Google may have done is never reported as a plain failure."""
    if not 200 <= status < 300:
        raise GoogleError("unknown_outcome" if write and status >= 500 else _status_kind(status))
    reply = _json(raw)
    if reply is None:
        raise GoogleError("unknown_outcome" if write else "server_error")
    return reply


def token_request(fields: dict[str, str], send: Send, seconds: float) -> dict:
    headers = {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"}
    status, raw = _transmit(send, "POST", _TOKEN_URL, headers, urlencode(fields).encode(), seconds, False)
    reply = _json(raw)
    # The error name decides, whatever the status.
    if reply is not None and reply.get("error") in ("invalid_grant", "invalid_client"):
        raise GoogleError("signed_out")
    return _reply(status, raw)


def _stale(raw: bytes) -> bool:
    """Whether Google refused a write because the contact changed since it was read."""
    error = (_json(raw) or {}).get("error")
    if not isinstance(error, dict):
        return False
    names = [error.get("status")]
    for key in ("errors", "details"):
        if isinstance(error.get(key), list):
            names += [item.get("reason") for item in error[key] if isinstance(item, dict)]
    return any(str(name).replace("_", "").casefold() == "failedprecondition" for name in names)


def _object(value: object) -> dict:
    if not isinstance(value, dict):
        raise GoogleError("server_error")
    return value


def _objects(holder: dict, key: str) -> list[dict]:
    items = holder.get(key, [])
    if not isinstance(items, list):
        raise GoogleError("server_error")
    return [_object(item) for item in items]


def _from_contact(item: dict) -> bool:
    """False for a value that another source, such as the person's own profile, supplies."""
    source = _object(_object(item.get("metadata", {})).get("source", {}))
    return source.get("type", "CONTACT") == "CONTACT"


def _own(person: dict, key: str) -> list[dict]:
    return [item for item in _objects(person, key) if _from_contact(item)]


def one_space(text: str) -> str:
    """Each run of whitespace as one space, as every value from Google is kept."""
    return " ".join(text.split())


def _text(value: object, limit: int = 200) -> str:
    if isinstance(value, str):
        value = ", ".join(value.splitlines())
    # Runs of spaces become one, after hidden characters go. A write refuses a long run.
    return one_space(clean_text(value, limit))


def _values(person: dict, key: str, source: str, limit: int) -> tuple[Value, ...]:
    found = (Value(_text(item.get(source), limit), _text(item.get("type"), 60)) for item in _own(person, key))
    return tuple(value for value in found if value.value)


def _contact(person: dict) -> Contact:
    contact_id = person.get("resourceName")
    if not isinstance(contact_id, str) or not _CONTACT_ID.fullmatch(contact_id):
        raise GoogleError("server_error")
    names = [_text(item.get("displayName")) for item in _own(person, "names")]
    nicknames = (_text(item.get("value")) for item in _own(person, "nicknames"))
    companies = [_text(item.get("name")) for item in _own(person, "organizations")]
    groups = (_object(item.get("contactGroupMembership", {})).get("contactGroupResourceName")
              for item in _own(person, "memberships"))
    numbers = (item.get("value") for item in _own(person, "userDefined") if item.get("key") == NUMBER_KEY)
    return Contact(
        contact_id,
        next(filter(None, names), ""),
        nicknames=tuple(filter(None, nicknames)),
        company=next(filter(None, companies), ""),
        label_ids=tuple(g for g in groups if isinstance(g, str) and _GROUP_ID.fullmatch(g)),
        phones=_values(person, "phoneNumbers", "value", 40),
        emails=_values(person, "emailAddresses", "value", 254),
        addresses=_values(person, "addresses", "formattedValue", 300),
        numbers=tuple(dict.fromkeys(n for n in numbers if is_number(n))),
    )


def _written(person: dict) -> Contact:
    try:
        return _contact(person)
    except GoogleError:
        raise GoogleError("unknown_outcome") from None


def _check_contact_id(contact_id: object) -> None:
    if not isinstance(contact_id, str) or not _CONTACT_ID.fullmatch(contact_id) or contact_id == "people/me":
        raise GoogleError("bad_request")


class GoogleContacts:
    def __init__(self, signin: SignIn, send: Send = http_send, clock=time.monotonic, sleep=time.sleep):
        self._signin = signin
        self._send = send
        self._clock = clock
        self._sleep = sleep
        self._deadline: float | None = None
        self._token = ""
        self._warm = False

    def start(self, seconds: float) -> None:
        self._deadline = self._clock() + seconds

    def _seconds(self) -> float:
        if self._deadline is None:
            return _REQUEST_SECONDS
        left = self._deadline - self._clock()
        if left <= 0:
            raise GoogleError("slow")
        return min(_REQUEST_SECONDS, left)

    def wait(self, seconds: float) -> None:
        """Sleep, unless the deadline leaves less time than that."""
        if self._deadline is not None and self._deadline - self._clock() < seconds:
            raise GoogleError("slow")
        self._sleep(seconds)

    def check(self) -> None:
        fields = {"client_id": self._signin.client_id, "client_secret": self._signin.client_secret,
                  "grant_type": "refresh_token", "refresh_token": self._signin.refresh_token}
        reply = token_request(fields, self._send, self._seconds())
        token = reply.get("access_token")
        if not isinstance(token, str) or not token:
            raise GoogleError("server_error")
        self._token = token
        newer = reply.get("refresh_token")
        if isinstance(newer, str) and newer:
            self._signin = replace(self._signin, refresh_token=newer)

    def _call(self, method: str, url: str, body: dict | None = None, write: bool = False) -> tuple[int, bytes]:
        if not self._token:
            self.check()
        data = None if body is None else json.dumps(body).encode()
        for last in (False, True):
            headers = {"Authorization": f"Bearer {self._token}", "Accept": "application/json"}
            if data is not None:
                headers["Content-Type"] = "application/json"
            status, raw = _transmit(self._send, method, url, headers, data, self._seconds(), write)
            if status != 401:
                return status, raw
            if not last:
                self.check()
        raise GoogleError("signed_out")

    def _read(self, path: str, query: dict) -> dict:
        return _reply(*self._call("GET", f"{_API}/{path}?{urlencode(query)}"))

    def _pages(self, path: str, query: dict, key: str):
        token = ""
        while True:
            reply = self._read(path, {**query, "pageToken": token} if token else query)
            yield from _objects(reply, key)
            token = reply.get("nextPageToken")
            if not token:
                return

    def search(self, query: str) -> list[Contact]:
        # Google asks for an empty search first, to fill its cache, and then a short wait.
        if not self._warm:
            self._read("people:searchContacts", {"query": "", "readMask": "names"})
            self.wait(_WARMUP_SECONDS)
            self._warm = True
        reply = self._read("people:searchContacts",
                           {"query": query, "pageSize": SEARCH_LIMIT, "readMask": _SEARCH_FIELDS})
        return [_contact(_object(result.get("person"))) for result in _objects(reply, "results")]

    def _person(self, contact_id: str) -> dict | None:
        _check_contact_id(contact_id)
        status, raw = self._call("GET", f"{_API}/{contact_id}?{urlencode(_PERSON)}")
        return None if status == 404 else _reply(status, raw)

    def get(self, contact_id: str) -> Contact | None:
        person = self._person(contact_id)
        return None if person is None else _contact(person)

    def scan_numbers(self) -> list[tuple[str, tuple[str, ...]]]:
        people = self._pages("people/me/connections", {"personFields": "userDefined", "pageSize": 1000},
                             "connections")
        contacts = (_contact(person) for person in people)
        return [(contact.contact_id, contact.numbers) for contact in contacts if contact.numbers]

    def create(self, request: WriteRequest, number: str) -> Contact:
        if not is_number(number):
            raise GoogleError("bad_request")
        person = {"names": [{"unstructuredName": request.name}]}
        for key, part, value in (("phoneNumbers", "value", request.phone), ("emailAddresses", "value", request.email),
                                 ("addresses", "formattedValue", request.address)):
            if value:
                person[key] = [{part: value}]
        person["userDefined"] = [{"key": NUMBER_KEY, "value": number}]
        url = f"{_API}/people:createContact?{urlencode(_PERSON)}"
        return _written(_reply(*self._call("POST", url, person, write=True), write=True))

    def write_number(self, contact_id: str, number: str, expected_name: str) -> Contact:
        _check_contact_id(contact_id)
        if not is_number(number):
            raise GoogleError("bad_request")
        query = urlencode({"updatePersonFields": "userDefined", **_PERSON})
        for _ in range(2):
            person = self._person(contact_id)
            if person is None:
                raise GoogleError("not_found")
            contact = _contact(person)
            if not same_name(contact.display_name, expected_name):
                raise GoogleError("changed")
            if number in contact.numbers:
                return contact
            sources = [{key: source.get(key) for key in ("type", "id", "etag")}
                       for source in _objects(_object(person.get("metadata", {})), "sources")
                       if source.get("type") == "CONTACT"]
            if not sources:
                raise GoogleError("server_error")
            # The write replaces the whole list, so the owner's fields go back exactly as they were read.
            fields = [{key: item[key] for key in ("key", "value") if key in item}
                      for item in _own(person, "userDefined")]
            fields.append({"key": NUMBER_KEY, "value": number})
            body = {"metadata": {"sources": sources}, "userDefined": fields}
            status, raw = self._call("PATCH", f"{_API}/{contact_id}:updateContact?{query}", body, write=True)
            if not (status == 400 and _stale(raw)):
                return _written(_reply(status, raw, write=True))
        raise GoogleError("conflict")

    def labels(self) -> dict[str, str]:
        labels = {}
        for group in self._pages("contactGroups", {"pageSize": 1000}, "contactGroups"):
            if group.get("groupType") != "USER_CONTACT_GROUP":
                continue
            group_id = group.get("resourceName")
            if not isinstance(group_id, str) or not _GROUP_ID.fullmatch(group_id):
                raise GoogleError("server_error")
            labels[group_id] = _text(group.get("name"))
        return labels

    def _label_id(self, label: str, any_case: bool = False) -> str | None:
        fold = str.casefold if any_case else str
        label = one_space(label)
        return next((group_id for group_id, name in self.labels().items() if fold(name) == fold(label)), None)

    def _new_label(self, label: str) -> str:
        status, raw = self._call("POST", f"{_API}/contactGroups", {"contactGroup": {"name": label}}, write=True)
        if status == 409:  # the name is taken
            group_id = self._label_id(label) or self._label_id(label, any_case=True)
            if group_id is None:
                raise GoogleError("conflict")
            return group_id
        group_id = _reply(status, raw, write=True).get("resourceName")
        if not isinstance(group_id, str) or not _GROUP_ID.fullmatch(group_id):
            raise GoogleError("unknown_outcome")
        return group_id

    def add_label(self, contact_id: str, label: str) -> bool:
        contact = self.get(contact_id)
        if contact is None:
            raise GoogleError("not_found")
        group_id = self._label_id(label) or self._new_label(label)
        if group_id in contact.label_ids:
            return False
        url = f"{_API}/{group_id}/members:modify"
        reply = _reply(*self._call("POST", url, {"resourceNamesToAdd": [contact_id]}, write=True), write=True)
        if reply.get("notFoundResourceNames"):
            raise GoogleError("not_found")
        return True
