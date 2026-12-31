import base64
import http.client
import json
import re
import socket
import threading
import time
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

import contacts_google
from contacts_core import NUMBER_KEY, Value, WriteRequest
from contacts_google import (
    ERRORS,
    GoogleContacts,
    GoogleError,
    SignIn,
    decode_signin,
    encode_signin,
    http_send,
    token_request,
)
from fake_google import FakeGoogle

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
SECRET = SignIn("id-zz", "SECRET-MARKER", "REFRESH-MARKER")
NUMBER = "C-7K3QF9XM"
ADD = WriteRequest("contact_add", "Robin Sample", phone="555 010 0199", email="robin@example.com",
                   address="1 Test Street, Sampleton")


@pytest.fixture
def fake():
    fake = FakeGoogle()
    fake.add("people/c1", "Dana Example", phone="555 010 0100", email="dana@example.com")
    return fake


@pytest.fixture
def google(fake):
    return GoogleContacts(SECRET, fake.send, sleep=lambda seconds: None)


def calls(fake, method, part=""):
    return [url for m, url in fake.requests
            if m == method and part in url and "oauth2.googleapis.com" not in url]


def query_of(url):
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query, keep_blank_values=True).items()}


def bodies(fake, part):
    return [json.loads(b) for (_, url), b in zip(fake.requests, fake.bodies) if part in url and b]


def kind_of(call):
    with pytest.raises(GoogleError) as err:
        call()
    assert str(err.value) == ERRORS[err.value.kind]
    return err.value.kind


def replying(fake, method, ending, status, reply):
    """A send that answers one call with a set reply and passes the rest to the fake.

    `ending` is how the URL path ends. A reply that is an exception is raised.
    """
    def send(sent_method, url, headers, body, seconds):
        if sent_method == method and urlsplit(url).path.endswith(ending):
            fake.requests.append((sent_method, url))
            fake.bodies.append(body)
            if isinstance(reply, Exception):
                raise reply
            return status, reply
        return fake.send(sent_method, url, headers, body, seconds)
    return send


# --- sign-in values and tokens

def test_a_signin_survives_encoding():
    text = encode_signin(SECRET)
    assert re.fullmatch(r"[A-Za-z0-9_=-]+", text)
    assert decode_signin(text + "\n") == SECRET


def test_a_signin_repr_holds_no_secret():
    assert "MARKER" not in repr(SECRET)
    assert "id-zz" in repr(SECRET)


def _b64(value):
    return base64.urlsafe_b64encode(json.dumps(value).encode()).decode()


@pytest.mark.parametrize("text", [
    "", "not base64!", "é", _b64([1]), _b64({"client_id": "a", "client_secret": "b"}),
    _b64({"client_id": "a", "client_secret": "b", "refresh_token": ""}),
    _b64({"client_id": "a", "client_secret": "b", "refresh_token": 7}),
    base64.urlsafe_b64encode(b"\xff\xfe").decode(),
])
def test_a_malformed_signin_means_signed_out(text):
    assert kind_of(lambda: decode_signin(text)) == "signed_out"


def test_the_token_request_is_a_form_post(google, fake):
    google.check()
    assert fake.requests == [("POST", "https://oauth2.googleapis.com/token")]
    assert fake.headers[0]["Content-Type"] == "application/x-www-form-urlencoded"
    assert {k: v[0] for k, v in parse_qs(fake.bodies[0].decode()).items()} == {
        "client_id": "id-zz", "client_secret": "SECRET-MARKER",
        "grant_type": "refresh_token", "refresh_token": "REFRESH-MARKER"}


@pytest.mark.parametrize("status,error,kind", [
    (400, "invalid_grant", "signed_out"), (401, "invalid_client", "signed_out"),
    (500, "invalid_grant", "signed_out"), (200, "invalid_grant", "signed_out"),
    (400, "invalid_request", "bad_request"), (403, "", "refused"), (429, "", "rate_limited"),
    (503, "", "server_error"),
])
def test_token_failures(status, error, kind):
    reply = json.dumps({"error": error}).encode()
    assert kind_of(lambda: token_request({}, lambda *_: (status, reply), 5)) == kind


@pytest.mark.parametrize("reply", [b"<html>", b"[]", b"{}", b'{"access_token": 7}'])
def test_a_malformed_token_reply_is_a_server_error(fake, reply):
    google = GoogleContacts(SECRET, replying(fake, "POST", "/token", 200, reply))
    assert kind_of(google.check) == "server_error"


def test_a_new_refresh_token_replaces_the_old_one(fake):
    reply = json.dumps({"access_token": "a", "refresh_token": "REFRESH-TWO"}).encode()
    google = GoogleContacts(SECRET, replying(fake, "POST", "/token", 200, reply))
    google.check()
    google.check()
    assert "refresh_token=REFRESH-TWO" in fake.bodies[-1].decode()


def test_an_expired_access_token_refreshes_once(google, fake):
    google.check()
    fake.expire()
    assert google.get("people/c1").display_name == "Dana Example"
    assert len([url for _, url in fake.requests if "oauth2" in url]) == 2
    assert len(calls(fake, "GET", "people/c1")) == 2


def test_a_second_401_means_signed_out(google, fake):
    fake.fail["people/c1"] = 401
    assert kind_of(lambda: google.get("people/c1")) == "signed_out"
    assert len(calls(fake, "GET", "people/c1")) == 2


def test_a_write_is_repeated_once_after_a_401(google, fake):
    google.check()
    fake.fail_once["createContact"] = 401
    google.create(ADD, NUMBER)
    assert len(calls(fake, "POST", "createContact")) == 2
    assert len(fake.contacts) == 2


# --- reads

def test_get_returns_the_contacts_details(google, fake):
    fake.add("people/c2", "Robin Sample", numbers=(NUMBER,), phone="555 010 0102", email="robin@example.com",
             address="1 Test Street\nSampleton", company="Example Co")
    contact = google.get("people/c2")
    assert (contact.contact_id, contact.display_name, contact.company) == ("people/c2", "Robin Sample", "Example Co")
    assert contact.phones == (Value("555 010 0102", "mobile"),)
    assert contact.emails == (Value("robin@example.com", "home"),)
    assert contact.addresses == (Value("1 Test Street, Sampleton", "home"),)
    assert contact.numbers == (NUMBER,)
    url = calls(fake, "GET", "people/c2")[0]
    assert url.startswith("https://people.googleapis.com/v1/people/c2?")
    assert query_of(url) == {
        "personFields": "names,nicknames,organizations,memberships,phoneNumbers,emailAddresses,addresses,"
                        "userDefined,metadata",
        "sources": "READ_SOURCE_TYPE_CONTACT"}


def test_values_from_google_are_cleaned(google, fake):
    person = fake.contacts["people/c1"]
    person["names"][0]["displayName"] = "Dana\u202e Example\x00"
    person["phoneNumbers"][0]["value"] = "5" * 100
    person["nicknames"] = [{"value": "Dee\u200b"}]
    person["userDefined"] = [{"key": NUMBER_KEY, "value": "not a number"}, {"key": "Pet", "value": NUMBER}]
    contact = google.get("people/c1")
    assert contact.display_name == "Dana Example"
    assert contact.nicknames == ("Dee",)
    assert contact.phones[0].value == "5" * 40
    assert contact.numbers == ()


def test_get_gives_none_for_a_missing_contact(google):
    assert google.get("people/gone") is None


def test_search_warms_up_once_waits_and_asks_for_the_fields(fake):
    # https://developers.google.com/people/v1/contacts#search_the_users_contacts
    # https://developers.google.com/people/api/rest/v1/people/searchContacts
    events = []

    def send(method, url, headers, body, seconds):
        if "searchContacts" in url:
            events.append(query_of(url))
        return fake.send(method, url, headers, body, seconds)

    google = GoogleContacts(SECRET, send, sleep=events.append)
    assert google.search("Dana Ex&x=1") == []
    assert [c.contact_id for c in google.search("Dana")] == ["people/c1"]
    mask = "names,nicknames,organizations,memberships,phoneNumbers,emailAddresses,userDefined"
    assert events == [
        {"query": "", "readMask": "names"},
        3,
        {"query": "Dana Ex&x=1", "pageSize": "30", "readMask": mask},
        {"query": "Dana", "pageSize": "30", "readMask": mask}]


@pytest.mark.parametrize(("spent", "fits"), [(7, True), (7.5, False)])
def test_the_warm_up_wait_counts_against_the_deadline(fake, spent, fits):
    clock, waits = Clock(), []

    def send(method, url, headers, body, seconds):
        if "searchContacts" in url and not waits:
            clock.now += spent  # a slow warm-up
        return fake.send(method, url, headers, body, seconds)

    def sleep(seconds):
        waits.append(seconds)
        clock.now += seconds - 0.1

    google = GoogleContacts(SECRET, send, clock, sleep)
    google.start(10)
    if fits:
        assert [c.contact_id for c in google.search("Dana")] == ["people/c1"]
        assert waits == [3]
    else:
        assert kind_of(lambda: google.search("Dana")) == "slow"
        assert waits == []
        assert [query_of(url)["query"] for url in calls(fake, "GET", "searchContacts")] == [""]


def test_a_failed_warm_up_is_sent_again(google, fake):
    fake.fail_once["searchContacts"] = 500
    assert kind_of(lambda: google.search("Dana")) == "server_error"
    google.search("Dana")
    assert [query_of(url)["query"] for url in calls(fake, "GET", "searchContacts")] == ["", "", "Dana"]


def test_scan_asks_only_for_numbers(google, fake):
    fake.add("people/c2", "Robin Sample", numbers=(NUMBER,))
    assert google.scan_numbers() == [("people/c2", (NUMBER,))]
    urls = calls(fake, "GET")
    assert all(query_of(url)["personFields"] == "userDefined" for url in urls)
    assert urls[0].startswith("https://people.googleapis.com/v1/people/me/connections?")


def test_scan_reads_every_page(google, fake):
    for i in range(2, 2501):
        fake.add(f"people/c{i}", f"Person {i}", numbers=(NUMBER,) if i == 2500 else ())
    assert google.scan_numbers() == [("people/c2500", (NUMBER,))]
    urls = calls(fake, "GET")
    assert len(urls) == 3
    assert [query_of(url).get("pageToken") for url in urls] == [None, "1000", "2000"]
    assert all(query_of(url)["pageSize"] == "1000" for url in urls)


def test_profile_values_are_never_used(google, fake):
    profile = {"metadata": {"source": {"type": "PROFILE"}}}
    person = fake.contacts["people/c1"]
    person["names"].insert(0, {"displayName": "Profile Name", **profile})
    person["phoneNumbers"].append({"value": "555 010 0111", **profile})
    person["userDefined"] = [{"key": NUMBER_KEY, "value": NUMBER, **profile}]
    contact = google.get("people/c1")
    assert contact.display_name == "Dana Example"
    assert contact.phones == (Value("555 010 0100", "mobile"),)
    assert contact.numbers == ()
    assert google.scan_numbers() == []
    google.write_number("people/c1", NUMBER, "Dana Example")
    google.create(ADD, NUMBER)
    fetched = [url for _, url in fake.requests if "personFields=names" in url]
    assert len(fetched) == 4
    assert all(query_of(url)["sources"] == "READ_SOURCE_TYPE_CONTACT" for url in fetched)


# --- writes

def test_create_sends_the_values(google, fake):
    contact = google.create(ADD, NUMBER)
    assert bodies(fake, "createContact") == [{
        "names": [{"unstructuredName": "Robin Sample"}],
        "phoneNumbers": [{"value": "555 010 0199"}],
        "emailAddresses": [{"value": "robin@example.com"}],
        "addresses": [{"formattedValue": "1 Test Street, Sampleton"}],
        "userDefined": [{"key": NUMBER_KEY, "value": NUMBER}]}]
    assert (contact.display_name, contact.numbers) == ("Robin Sample", (NUMBER,))


def test_create_leaves_out_empty_values(google, fake):
    google.create(WriteRequest("contact_add", "Robin Sample"), NUMBER)
    assert set(bodies(fake, "createContact")[0]) == {"names", "userDefined"}


def test_a_number_write_keeps_the_owners_fields(google, fake):
    fake.contacts["people/c1"]["userDefined"] = [{"key": "Shoe size", "value": "9"}, {"key": "Pet", "value": "Rex"}]
    google.write_number("people/c1", "C-7K3QF9XM", "Dana Example")
    assert [(f["key"], f["value"]) for f in fake.contacts["people/c1"]["userDefined"]] == [
        ("Shoe size", "9"), ("Pet", "Rex"), ("Customer number", "C-7K3QF9XM")]


def test_a_number_write_names_the_contact_source(google, fake):
    google.write_number("people/c1", NUMBER, "Dana Example")
    url = calls(fake, "PATCH")[0]
    assert url.startswith("https://people.googleapis.com/v1/people/c1:updateContact?")
    assert query_of(url)["updatePersonFields"] == "userDefined"
    body = bodies(fake, ":updateContact")[0]
    assert set(body) == {"metadata", "userDefined"}
    assert body["metadata"] == {"sources": [{"type": "CONTACT", "id": "c1", "etag": "etag-1"}]}


def test_a_contact_that_holds_the_number_is_not_written(google, fake):
    fake.add("people/c2", "Robin Sample", numbers=(NUMBER,))
    assert google.write_number("people/c2", NUMBER, "Robin Sample").numbers == (NUMBER,)
    assert calls(fake, "PATCH") == []


def test_a_changed_contact_is_read_again_once(google, fake):
    fake.fail_once[":updateContact"] = 400
    assert google.write_number("people/c1", NUMBER, "Dana Example").numbers == (NUMBER,)
    assert len(calls(fake, "PATCH")) == 2
    assert len(calls(fake, "GET", "people/c1")) == 2


def test_the_documented_reason_also_means_the_contact_changed(fake):
    reply = json.dumps({"error": {"errors": [{"reason": "failedPrecondition"}]}}).encode()
    google = GoogleContacts(SECRET, replying(fake, "PATCH", ":updateContact", 400, reply))
    assert kind_of(lambda: google.write_number("people/c1", NUMBER, "Dana Example")) == "conflict"
    assert len(calls(fake, "PATCH")) == 2


def test_two_refused_tags_give_conflict(google, fake):
    fake.fail[":updateContact"] = 400
    assert kind_of(lambda: google.write_number("people/c1", NUMBER, "Dana Example")) == "conflict"
    assert len(calls(fake, "PATCH")) == 2


def test_another_400_is_not_repeated(fake):
    reply = json.dumps({"error": {"code": 400, "status": "INVALID_ARGUMENT"}}).encode()
    google = GoogleContacts(SECRET, replying(fake, "PATCH", ":updateContact", 400, reply))
    assert kind_of(lambda: google.write_number("people/c1", NUMBER, "Dana Example")) == "bad_request"
    assert len(calls(fake, "PATCH")) == 1


def test_a_wrong_name_writes_nothing(google, fake):
    assert kind_of(lambda: google.write_number("people/c1", NUMBER, "Robin Sample")) == "changed"
    assert calls(fake, "PATCH") == []


def test_a_number_for_a_missing_contact_is_not_found(google):
    assert kind_of(lambda: google.write_number("people/gone", NUMBER, "Dana Example")) == "not_found"


def test_a_bad_number_is_never_sent(google, fake):
    assert kind_of(lambda: google.write_number("people/c1", "C-1", "Dana Example")) == "bad_request"
    assert kind_of(lambda: google.create(ADD, "")) == "bad_request"
    assert fake.requests == []


def test_create_timeout_is_unknown_and_sent_once(google, fake):
    fake.lose_reply.add("createContact")
    assert kind_of(lambda: google.create(ADD, NUMBER)) == "unknown_outcome"
    assert len(calls(fake, "POST")) == 1


@pytest.mark.parametrize("failure,kind", [
    (TimeoutError(), "unknown_outcome"),
    (ConnectionResetError(), "unknown_outcome"),
    (http.client.RemoteDisconnected(), "unknown_outcome"),
    (http.client.IncompleteRead(b""), "unknown_outcome"),
    (urllib.error.URLError(TimeoutError()), "unknown_outcome"),
    (500, "unknown_outcome"), (503, "unknown_outcome"),
    (urllib.error.URLError(socket.gaierror()), "offline"),
    (urllib.error.URLError(ConnectionRefusedError()), "offline"),
    (socket.gaierror(), "offline"), (ConnectionRefusedError(), "offline"),
    (403, "refused"), (429, "rate_limited"), (404, "not_found"),
])
def test_write_failures(google, fake, failure, kind):
    fake.fail["createContact"] = failure
    assert kind_of(lambda: google.create(ADD, NUMBER)) == kind
    assert len(calls(fake, "POST")) == 1


@pytest.mark.parametrize("reply", [b"<html>", b"{}"])
def test_an_unreadable_reply_to_a_write_is_unknown(fake, reply):
    google = GoogleContacts(SECRET, replying(fake, "POST", ":createContact", 200, reply))
    assert kind_of(lambda: google.create(ADD, NUMBER)) == "unknown_outcome"


# --- labels

def test_labels_are_the_owners_groups_from_every_page(google, fake):
    fake.groups.update({f"contactGroups/g{i}": f"Label {i}" for i in range(1, 1500)})
    assert google.labels() == fake.groups
    urls = calls(fake, "GET", "contactGroups")
    assert [query_of(url).get("pageToken") for url in urls] == [None, "1000"]
    assert all(query_of(url)["pageSize"] == "1000" for url in urls)


def test_add_label_creates_a_missing_label(google, fake):
    assert google.add_label("people/c1", "Customer") is True
    assert fake.groups == {"contactGroups/g1": "Customer"}
    assert bodies(fake, "contactGroups") == [{"contactGroup": {"name": "Customer"}},
                                             {"resourceNamesToAdd": ["people/c1"]}]
    assert calls(fake, "POST")[1] == "https://people.googleapis.com/v1/contactGroups/g1/members:modify"


def test_add_label_twice_changes_nothing(google, fake):
    google.add_label("people/c1", "Customer")
    assert google.add_label("people/c1", "Customer") is False
    assert len(calls(fake, "POST")) == 2
    assert google.get("people/c1").label_ids == ("contactGroups/g1",)


def test_a_label_for_a_missing_contact_creates_nothing(google, fake):
    assert kind_of(lambda: google.add_label("people/gone", "Customer")) == "not_found"
    assert calls(fake, "POST") == []


def test_a_409_uses_the_label_already_there(fake):
    first_list = [True]

    def send(method, url, headers, body, seconds):
        reply = fake.send(method, url, headers, body, seconds)
        if first_list and "contactGroups?" in url:
            first_list.clear()
            fake.groups["contactGroups/g9"] = "Customer"  # made elsewhere just after this list
        return reply

    google = GoogleContacts(SECRET, send)
    assert google.add_label("people/c1", "Customer") is True
    assert google.get("people/c1").label_ids == ("contactGroups/g9",)


def test_a_409_with_no_such_label_is_a_conflict(fake):
    google = GoogleContacts(SECRET, replying(fake, "POST", "/contactGroups", 409, b"{}"))
    assert kind_of(lambda: google.add_label("people/c1", "Customer")) == "conflict"


def test_an_unfound_member_is_not_found(fake):
    reply = json.dumps({"notFoundResourceNames": ["people/c1"]}).encode()
    google = GoogleContacts(SECRET, replying(fake, "POST", "members:modify", 200, reply))
    assert kind_of(lambda: google.add_label("people/c1", "Customer")) == "not_found"


@pytest.mark.parametrize("ending", ["members:modify", "/contactGroups"])
def test_a_lost_label_write_is_unknown(fake, ending):
    google = GoogleContacts(SECRET, replying(fake, "POST", ending, 0, TimeoutError()))
    assert kind_of(lambda: google.add_label("people/c1", "Customer")) == "unknown_outcome"


# --- what is never sent

@pytest.mark.parametrize("contact_id", [
    "people/me", "people/", "people/c1/../x", "people/c1?x=1", "people/c1\n", "contactGroups/g1", "c1",
    "people/" + "a" * 129, "", None,
])
def test_a_bad_contact_id_is_never_sent(google, fake, contact_id):
    for call in (lambda: google.get(contact_id),
                 lambda: google.write_number(contact_id, NUMBER, "Dana Example"),
                 lambda: google.add_label(contact_id, "Customer")):
        assert kind_of(call) == "bad_request"
    assert fake.requests == []


def test_a_bad_group_id_from_google_is_never_used(fake):
    reply = json.dumps({"resourceName": "contactGroups/../people/c1"}).encode()
    google = GoogleContacts(SECRET, replying(fake, "POST", "/contactGroups", 200, reply))
    assert kind_of(lambda: google.add_label("people/c1", "Customer")) == "unknown_outcome"
    assert len(calls(fake, "POST")) == 1


def test_notes_are_never_requested(google, fake):
    google.search("Dana")
    google.get("people/c1")
    google.scan_numbers()
    google.create(ADD, NUMBER)
    google.write_number("people/c1", NUMBER, "Dana Example")
    google.labels()
    google.add_label("people/c1", "Customer")
    assert len(fake.requests) > 7
    assert not any("biographies" in url for _, url in fake.requests)


@pytest.mark.parametrize("status,kind", [(403, "refused"), (429, "rate_limited"), (500, "server_error")])
def test_read_failures(google, fake, status, kind):
    fake.fail["people/c1"] = status
    assert kind_of(lambda: google.get("people/c1")) == kind


@pytest.mark.parametrize("failure,kind", [
    (TimeoutError(), "slow"), (urllib.error.URLError(TimeoutError()), "slow"),
    (urllib.error.URLError(socket.gaierror()), "offline"), (ConnectionResetError(), "offline"),
    (ValueError("x"), "offline"),
])
def test_read_transport_failures(google, fake, failure, kind):
    fake.fail["people/c1"] = failure
    assert kind_of(lambda: google.get("people/c1")) == kind


@pytest.mark.parametrize("reply", [
    b"<html>", b"[]", b'{"resourceName": "people/c1", "names": 7}', b'{"resourceName": "nonsense"}',
    b"[" * 100_000,
])
def test_a_malformed_reply_is_a_server_error(fake, reply):
    google = GoogleContacts(SECRET, replying(fake, "GET", "people/c1", 200, reply))
    assert kind_of(lambda: google.get("people/c1")) == "server_error"


# --- time limits

class Clock:
    now = 100.0

    def __call__(self):
        return self.now


def test_each_request_has_at_most_five_seconds_and_the_deadline_ends_them(fake):
    clock, given = Clock(), []

    def send(method, url, headers, body, seconds):
        given.append(seconds)
        clock.now += 4
        return fake.send(method, url, headers, body, seconds)

    google = GoogleContacts(SECRET, send, clock)
    google.start(10)
    google.get("people/c1")  # the token, then the contact
    google.get("people/c1")
    assert given == [5, 5, 2]
    assert kind_of(lambda: google.get("people/c1")) == "slow"
    assert kind_of(lambda: google.create(ADD, NUMBER)) == "slow"  # nothing was sent
    assert len(given) == 3


# --- the real sender

@pytest.mark.parametrize("url", ["https://example.com/v1/people/c1", "http://people.googleapis.com/v1/people/c1",
                                 "https://people.googleapis.com.example.com/", "https://a@example.com/"])
def test_http_send_refuses_other_hosts(url, monkeypatch):
    def no_socket(*args, **kwargs):
        raise AssertionError("a socket was opened")

    monkeypatch.setattr(socket, "socket", no_socket)
    monkeypatch.setattr(socket, "getaddrinfo", no_socket)
    assert kind_of(lambda: http_send("GET", url, {}, None, 1)) == "bad_request"


class Handler(BaseHTTPRequestHandler):
    seen: list = []

    def log_message(self, *args):
        pass

    def do_GET(self):
        self.seen.append(self.path)
        if self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "/target")
            self.end_headers()
            return
        self.send_response(404 if self.path == "/missing" else 200)
        self.send_header("Content-Length", "100" if self.path in ("/slow", "/short") else "4")
        self.end_headers()
        try:
            if self.path == "/slow":
                for _ in range(100):
                    self.wfile.write(b"x")
                    self.wfile.flush()
                    time.sleep(0.05)
            else:
                self.wfile.write(b"body")
        except OSError:
            pass


@pytest.fixture
def server(monkeypatch):
    Handler.seen = []
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    address = f"127.0.0.1:{httpd.server_port}"
    monkeypatch.setattr(contacts_google, "_ALLOWED", {("http", address)})
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:9")
    monkeypatch.delenv("no_proxy", raising=False)
    monkeypatch.delenv("NO_PROXY", raising=False)
    yield f"http://{address}"
    httpd.shutdown()
    httpd.server_close()


def test_http_send_reads_a_reply_without_a_proxy(server):
    assert http_send("GET", server + "/ok", {}, None, 5) == (200, b"body")
    assert http_send("GET", server + "/missing", {}, None, 5) == (404, b"body")


def test_a_redirect_is_not_followed(server):
    status, _ = http_send("GET", server + "/redirect", {"Authorization": "Bearer x"}, None, 5)
    assert status == 302
    assert Handler.seen == ["/redirect"]


def test_the_deadline_stops_a_slow_reply(server):
    began = time.monotonic()
    with pytest.raises(TimeoutError):
        http_send("GET", server + "/slow", {}, None, 0.3)
    assert time.monotonic() - began < 2

    def send(method, url, headers, body, seconds):
        if "oauth2" in url:
            return 200, b'{"access_token": "a"}'
        return http_send(method, server + "/slow", headers, body, 0.3)

    assert kind_of(lambda: GoogleContacts(SECRET, send).get("people/c1")) == "slow"


def test_a_cut_off_reply_is_an_error(server):
    with pytest.raises(OSError):
        http_send("GET", server + "/short", {}, None, 5)


def test_a_reply_over_the_size_limit_is_refused(server, monkeypatch):
    monkeypatch.setattr(contacts_google, "_MAX_BYTES", 3)
    with pytest.raises(OSError):
        http_send("GET", server + "/ok", {}, None, 5)


# --- secrets and limits of the code

def test_errors_and_repr_hold_no_secret(google, fake):
    fake.fail["people/c1"] = OSError("SECRET-MARKER dana@example.com")
    with pytest.raises(GoogleError) as err:
        google.get("people/c1")
    assert str(err.value) == ERRORS[err.value.kind]
    assert "MARKER" not in repr(SECRET) + repr(err.value)
    assert err.value.__cause__ is None and err.value.__suppress_context__


def test_every_error_kind_has_a_sentence():
    assert set(ERRORS) == {"signed_out", "keychain_denied", "keychain_timeout", "refused", "rate_limited", "offline",
                           "slow", "server_error", "bad_request", "not_found", "conflict", "changed",
                           "unknown_outcome"}


def test_the_adapter_reaches_only_allowed_calls():
    source = (SCRIPTS / "contacts_google.py").read_text()
    assert set(re.findall(r"https?://([a-z0-9.]+)", source)) == {"people.googleapis.com", "oauth2.googleapis.com"}
    assert not re.search(r"delete|batch|biographies|otherContacts|directory", source, re.I)
