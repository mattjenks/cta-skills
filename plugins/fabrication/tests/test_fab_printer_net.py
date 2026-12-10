"""Transport, pinning and config tests. Fakes only: no network, no real printer."""
import hashlib
import json
import os
import socket
import ssl
import stat
import struct
from pathlib import Path

import pytest

import fab_printer

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "printer"
CODE = "ZZ-CODE-MARKER"
SERIAL = "01S00A000000000"
HOST = "192.168.1.50"
NEW_HOST = "192.168.1.77"


# ----- a tiny hand-assembled DER certificate (issuer and subject differ) -----

def _tlv(tag, body):
    n = len(body)
    if n < 128:
        head = bytes([tag, n])
    else:
        raw = n.to_bytes((n.bit_length() + 7) // 8, "big")
        head = bytes([tag, 0x80 | len(raw)]) + raw
    return head + body


def _name(cn, org):
    def attr(oid, text):
        return _tlv(0x31, _tlv(0x30, _tlv(0x06, oid) + _tlv(0x0C, text.encode())))
    return _tlv(0x30, attr(bytes([0x55, 0x04, 0x0A]), org) + attr(bytes([0x55, 0x04, 0x03]), cn))


def make_der(issuer_cn="BBL Device CA N7-V2", subject_cn="test-leaf"):
    sigalg = _tlv(0x30, _tlv(0x06, bytes([0x2A, 0x86, 0x48, 0xCE, 0x3D, 0x04, 0x03, 0x02])))
    validity = _tlv(0x30, _tlv(0x17, b"260101000000Z") + _tlv(0x17, b"360101000000Z"))
    tbs = _tlv(0x30, b"".join([
        _tlv(0xA0, _tlv(0x02, b"\x02")),
        _tlv(0x02, b"\x01"),
        sigalg,
        _name(issuer_cn, "Test Issuer"),
        validity,
        _name(subject_cn, "Test Subject"),
        _tlv(0x30, _tlv(0x30, _tlv(0x06, bytes([0x2A, 0x86, 0x48, 0xCE, 0x3D, 0x02, 0x01]))) +
             _tlv(0x03, b"\x00" + b"\x04" + b"\x01" * 64)),
    ]))
    return _tlv(0x30, tbs + sigalg + _tlv(0x03, b"\x00" + b"\x02" * 8))


DER = make_der()
FINGERPRINT = hashlib.sha256(DER).hexdigest()


# ----- MQTT helpers for the fake server side -----

def pkt(first, body):
    n, size = len(body), bytearray()
    while True:
        n, low = divmod(n, 128)
        size.append(low | (0x80 if n else 0))
        if not n:
            break
    return bytes([first]) + bytes(size) + body


def connack(rc=0):
    return bytes([0x20, 0x02, 0x00, rc])


def publish(obj, topic=f"device/{SERIAL}/report"):
    t = topic.encode()
    return pkt(0x30, struct.pack("!H", len(t)) + t + json.dumps(obj).encode())


def split_packets(data):
    """Decode a client byte stream into (type, body) pairs."""
    out, i = [], 0
    while i < len(data):
        first, i = data[i], i + 1
        length, mult = 0, 1
        while True:
            b, i = data[i], i + 1
            length += (b & 0x7F) * mult
            if not b & 0x80:
                break
            mult *= 128
        out.append((first >> 4, data[i:i + length]))
        i += length
    return out


def publish_payloads(data):
    payloads = []
    for kind, body in split_packets(data):
        if kind == 3:
            tlen = struct.unpack("!H", body[:2])[0]
            payloads.append(json.loads(body[2 + tlen:]))
    return payloads


class FakeTls:
    """In-memory duplex standing in for a connected, already-wrapped TLS socket."""

    def __init__(self, der=DER, replies=b"", version="TLSv1.3"):
        self._der, self._version = der, version
        self.inbox = bytearray(replies)
        self.sent = bytearray()
        self.closed = False

    def getpeercert(self, binary_form=False):
        return self._der

    def version(self):
        return self._version

    def settimeout(self, value):
        pass

    def sendall(self, data):
        self.sent += data

    def recv(self, n):
        if not self.inbox:
            raise socket.timeout("timed out")
        out = bytes(self.inbox[:n])
        del self.inbox[:n]
        return out

    def close(self):
        self.closed = True


def state():
    return json.loads((FIXTURES / "p2s_state.json").read_text())


def script(rc=0):
    full = state()
    keys = list(full["print"])
    half = len(keys) // 2
    first = {"print": {k: full["print"][k] for k in keys[:half]}}
    second = {"print": {k: full["print"][k] for k in keys[half:]}}
    return (connack(rc) + publish(first) + publish(second) + publish({"info": full["info"]})), full


def entry(**over):
    base = {"name": "Vulcan", "model": "N7", "serial": SERIAL, "host": HOST,
            "fingerprint": FINGERPRINT, "issuer": "BBL Device CA N7-V2",
            "pinned_at": "2026-12-10T00:00:00Z"}
    base.update(over)
    return base


def connector(fake_by_host):
    calls = []

    def connect(host, port, timeout):
        calls.append(host)
        item = fake_by_host[host]
        if isinstance(item, Exception):
            raise item
        return item
    connect.calls = calls
    return connect


@pytest.fixture(autouse=True)
def _printers_file(tmp_path, monkeypatch):
    monkeypatch.setenv("CTA_PRINTERS", str(tmp_path / "cfg" / "printers.toml"))


def never_ssdp(seconds, **kw):
    raise AssertionError("ssdp must not run")


# ----- read_state -----

def test_happy_path_merges_deltas():
    replies, full = script()
    fake = FakeTls(replies=replies)
    result = fab_printer.read_state(entry(), CODE, connect=connector({HOST: fake}), ssdp=never_ssdp)
    assert result["print"] == full["print"]
    assert result["info"]["module"] == full["info"]["module"]
    assert fake.closed


def test_only_two_publishes_ever():
    replies, _ = script()
    fake = FakeTls(replies=replies)
    fab_printer.read_state(entry(), CODE, connect=connector({HOST: fake}), ssdp=never_ssdp)
    kinds = [k for k, _ in split_packets(bytes(fake.sent))]
    assert kinds == [1, 8, 3, 3, 14]
    assert publish_payloads(bytes(fake.sent)) == [fab_printer.PUSHALL, fab_printer.GET_VERSION]
    assert fab_printer.PUSHALL == {"pushing": {"sequence_id": "0", "command": "pushall",
                                               "version": 1, "push_target": 1}}
    assert fab_printer.GET_VERSION == {"info": {"sequence_id": "1", "command": "get_version"}}


def test_connect_packet_shape():
    replies, _ = script()
    fake = FakeTls(replies=replies)
    fab_printer.read_state(entry(), CODE, connect=connector({HOST: fake}), ssdp=never_ssdp)
    kind, body = split_packets(bytes(fake.sent))[0]
    assert kind == 1
    assert body.startswith(b"\x00\x04MQTT\x04\xc2\x00\x3c")
    assert b"bblp" in body and CODE.encode() in body
    assert ("cta-fab-%d" % os.getpid()).encode() in body
    kind, body = split_packets(bytes(fake.sent))[1]
    assert kind == 8 and f"device/{SERIAL}/report".encode() in body


def test_pin_mismatch_sends_nothing():
    replies, _ = script()
    fake = FakeTls(der=make_der(subject_cn="other-device"), replies=replies)
    with pytest.raises(fab_printer.PrinterError) as exc:
        fab_printer.read_state(entry(), CODE, connect=connector({HOST: fake}), ssdp=never_ssdp)
    assert "certificate changed for Vulcan" in str(exc.value)
    assert "printer add Vulcan" in str(exc.value)
    assert bytes(fake.sent) == b""
    assert fake.closed


@pytest.mark.parametrize("rc", [4, 5])
def test_access_code_refused(rc):
    fake = FakeTls(replies=connack(rc))
    with pytest.raises(fab_printer.PrinterError) as exc:
        fab_printer.read_state(entry(), CODE, connect=connector({HOST: fake}), ssdp=never_ssdp)
    message = str(exc.value)
    assert message.startswith("access code refused for Vulcan:")
    assert "account Vulcan" in message
    assert CODE not in message and HOST not in message and SERIAL not in message
    assert fake.closed


def test_other_connack_code_is_a_safe_error():
    fake = FakeTls(replies=connack(3))
    with pytest.raises(fab_printer.PrinterError) as exc:
        fab_printer.read_state(entry(), CODE, connect=connector({HOST: fake}), ssdp=never_ssdp)
    assert CODE not in str(exc.value) and HOST not in str(exc.value)


def test_moved_host_retries_and_updates_config():
    fab_printer.save_entry(entry())
    replies, full = script()
    fake = FakeTls(replies=replies)
    connect = connector({HOST: ConnectionRefusedError(), NEW_HOST: fake})
    seen = []

    def ssdp(seconds, **kw):
        seen.append(seconds)
        return [{"serial": SERIAL, "host": NEW_HOST, "hosts": [NEW_HOST], "model": "N7",
                 "name": "Vulcan", "firmware": None, "mode": "lan"}]

    result = fab_printer.read_state(entry(), CODE, connect=connect, ssdp=ssdp)
    assert result["print"] == full["print"]
    assert connect.calls == [HOST, NEW_HOST]
    assert seen == [fab_printer.LISTEN_SECONDS]
    assert fab_printer.load_config()["Vulcan"]["host"] == NEW_HOST


def test_moved_host_not_saved_when_pin_differs():
    fab_printer.save_entry(entry())
    fake = FakeTls(der=make_der(subject_cn="other-device"))
    connect = connector({HOST: TimeoutError(), NEW_HOST: fake})
    ssdp = lambda seconds, **kw: [{"serial": SERIAL, "host": NEW_HOST, "hosts": [NEW_HOST]}]  # noqa: E731
    with pytest.raises(fab_printer.PrinterError, match="certificate changed"):
        fab_printer.read_state(entry(), CODE, connect=connect, ssdp=ssdp)
    assert fab_printer.load_config()["Vulcan"]["host"] == HOST
    assert bytes(fake.sent) == b""


def test_no_answer_when_ssdp_finds_nothing():
    connect = connector({HOST: ConnectionRefusedError()})
    with pytest.raises(fab_printer.PrinterError) as exc:
        fab_printer.read_state(entry(), CODE, connect=connect, ssdp=lambda s, **kw: [])
    assert str(exc.value) == "no answer from Vulcan"
    assert HOST not in str(exc.value) and SERIAL not in str(exc.value)


def test_serial_heard_from_two_addresses_is_not_followed():
    connect = connector({HOST: ConnectionRefusedError()})
    heard = [{"serial": SERIAL, "host": NEW_HOST, "hosts": [NEW_HOST, "192.168.1.78"]}]
    with pytest.raises(fab_printer.PrinterError) as exc:
        fab_printer.read_state(entry(), CODE, connect=connect, ssdp=lambda s, **kw: heard)
    assert NEW_HOST not in str(exc.value) and "192.168.1.78" not in str(exc.value)
    assert connect.calls == [HOST]


def test_read_timeout_after_connack_returns_what_arrived():
    full = state()
    fake = FakeTls(replies=connack() + publish({"print": {"gcode_state": "IDLE"}}))
    result = fab_printer.read_state(entry(), CODE, window=0.2, connect=connector({HOST: fake}),
                                    ssdp=never_ssdp)
    assert result["print"] == {"gcode_state": "IDLE"}
    assert full  # the fixture is untouched


# ----- handshake and issuer -----

def test_handshake_returns_fingerprint_issuer_and_tls_version():
    fake = FakeTls()
    sock, info = fab_printer.handshake(HOST, connect=connector({HOST: fake}))
    assert sock is fake
    assert info == {"fingerprint": FINGERPRINT, "issuer": "BBL Device CA N7-V2", "tls": "TLSv1.3"}


def test_issuer_cn_is_the_issuer_not_the_subject():
    assert fab_printer.issuer_cn(DER) == "BBL Device CA N7-V2"
    assert fab_printer.issuer_cn(make_der(issuer_cn="Other CA", subject_cn="BBL Device CA N7")) == "Other CA"


def test_issuer_cn_never_raises_on_garbage():
    assert fab_printer.issuer_cn(b"") is None
    assert fab_printer.issuer_cn(b"\x30\x84\xff\xff\xff\xff") is None
    assert fab_printer.issuer_cn(DER[:40]) is None


def test_handshake_retries_once_capped_at_tls12(monkeypatch):
    raw = FakeTls(version="TLSv1.2")
    attempts = []

    def wrap(sock, max12):
        attempts.append(max12)
        if not max12:
            raise ssl.SSLError("handshake failure")
        return sock

    monkeypatch.setattr(fab_printer.socket, "create_connection", lambda *a, **k: raw)
    monkeypatch.setattr(fab_printer, "_wrap", wrap)
    sock, info = fab_printer.handshake(HOST)
    assert attempts == [False, True]
    assert info["tls"] == "TLSv1.2"


def test_handshake_gives_up_with_a_safe_error(monkeypatch):
    monkeypatch.setattr(fab_printer.socket, "create_connection", lambda *a, **k: FakeTls())
    monkeypatch.setattr(fab_printer, "_wrap",
                        lambda s, m: (_ for _ in ()).throw(ssl.SSLError(f"bad {HOST}")))
    with pytest.raises(fab_printer.PrinterError) as exc:
        fab_printer.handshake(HOST)
    assert HOST not in str(exc.value)


def test_tls_context_trusts_only_the_pin():
    ctx = fab_printer._context(False)
    assert ctx.check_hostname is False and ctx.verify_mode == ssl.CERT_NONE
    assert fab_printer._context(True).maximum_version == ssl.TLSVersion.TLSv1_2


# ----- SSDP -----

def datagram(location="192.168.1.50", nt="urn:bambulab-com:device:3dprinter:1", serial=SERIAL,
             mode="cloud"):
    return ("NOTIFY * HTTP/1.1\r\nHOST: 239.255.255.250:1990\r\nServer: UPnP/1.0\r\n"
            f"Location: {location}\r\nNT: {nt}\r\nNTS: ssdp:alive\r\nUSN: {serial}\r\n"
            "Cache-Control: max-age=1800\r\nDevModel.bambu.com: N7\r\n"
            "DevName.bambu.com: Vulcan\r\nDevSignal.bambu.com: -40\r\n"
            f"DevConnect.bambu.com: {mode}\r\nDevBind.bambu.com: free\r\n"
            "DevVersion.bambu.com: 01.03.00.00\r\n\r\n").encode()


def test_parse_ssdp_uses_source_address_not_location():
    parsed = fab_printer.parse_ssdp(datagram(location="8.8.8.8"), "192.168.1.50")
    assert parsed == {"serial": SERIAL, "host": "192.168.1.50", "model": "N7", "name": "Vulcan",
                      "name_ok": True, "firmware": "01.03.00.00", "mode": "cloud"}


@pytest.mark.parametrize("addr", ["127.0.0.1", "8.8.8.8", "169.254.1.1", "0.0.0.0", "::1",
                                  "fe80::1", "not-an-ip", ""])
def test_parse_ssdp_refuses_non_private_sources(addr):
    assert fab_printer.parse_ssdp(datagram(), addr) is None


@pytest.mark.parametrize("addr", ["10.1.2.3", "172.16.0.9", "192.168.0.1"])
def test_parse_ssdp_accepts_private_ranges(addr):
    assert fab_printer.parse_ssdp(datagram(), addr)["host"] == addr


def test_parse_ssdp_ignores_other_devices_and_junk():
    other = b"NOTIFY * HTTP/1.1\r\nNT: upnp:rootdevice\r\nUSN: uuid:abc\r\n\r\n"
    assert fab_printer.parse_ssdp(other, "192.168.1.50") is None
    assert fab_printer.parse_ssdp(datagram(nt="urn:other"), "192.168.1.50") is None
    assert fab_printer.parse_ssdp(b"\xff\xfe\x00junk", "192.168.1.50") is None
    assert fab_printer.parse_ssdp(datagram(serial="bad serial;rm"), "192.168.1.50") is None


class FakeUdp:
    def __init__(self, items):
        self.items, self.closed = list(items), False

    def settimeout(self, value):
        pass

    def recvfrom(self, n):
        if not self.items:
            raise socket.timeout("timed out")
        return self.items.pop(0)

    def close(self):
        self.closed = True


def test_listen_ssdp_dedupes_by_serial_and_keeps_every_host():
    other = "01S00A000000001"
    sock = FakeUdp([(datagram(), ("192.168.1.50", 2021)), (datagram(), ("192.168.1.50", 2021)),
                    (datagram(), ("192.168.1.99", 2021)), (datagram(serial=other),
                                                           ("192.168.1.51", 2021)),
                    (datagram(), ("8.8.8.8", 2021))])
    found = fab_printer.listen_ssdp(0.05, sock_factory=lambda: sock)
    by_serial = {f["serial"]: f for f in found}
    assert set(by_serial) == {SERIAL, other}
    assert by_serial[SERIAL]["hosts"] == ["192.168.1.50", "192.168.1.99"]
    assert by_serial[SERIAL]["host"] == "192.168.1.50"
    assert by_serial[other]["hosts"] == ["192.168.1.51"]
    assert sock.closed


# ----- config -----

def test_save_entry_is_0600_and_round_trips():
    fab_printer.save_entry(entry())
    path = fab_printer.config_path()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert fab_printer.load_config() == {"Vulcan": entry()}
    assert CODE not in path.read_text()


def test_config_path_default(monkeypatch):
    monkeypatch.delenv("CTA_PRINTERS")
    assert fab_printer.config_path() == Path.home() / ".config" / "cta" / "printers.toml"


def test_load_config_missing_file_is_empty():
    assert fab_printer.load_config() == {}


def test_save_entry_replaces_same_name_case_insensitively():
    fab_printer.save_entry(entry())
    fab_printer.save_entry(entry(name="vulcan", host=NEW_HOST))
    config = fab_printer.load_config()
    assert len(config) == 1 and next(iter(config.values()))["host"] == NEW_HOST
    assert fab_printer.find_entry("VULCAN")["host"] == NEW_HOST
    assert fab_printer.find_entry("nobody") is None


@pytest.mark.parametrize("field,value", [("name", 'Vul"can'), ("host", "1.2.3.4\n"),
                                         ("serial", "a b"), ("fingerprint", "x" * 65),
                                         ("model", ""), ("issuer", "CA\nX"), ("issuer", "CA\"")])
def test_save_entry_refuses_unsafe_values(field, value):
    with pytest.raises(fab_printer.PrinterError):
        fab_printer.save_entry(entry(**{field: value}))
    assert not fab_printer.config_path().exists()


def test_save_entry_refuses_missing_and_unknown_fields():
    bad = entry()
    del bad["serial"]
    with pytest.raises(fab_printer.PrinterError):
        fab_printer.save_entry(bad)
    with pytest.raises(fab_printer.PrinterError):
        fab_printer.save_entry(entry(code="x"))


def test_load_config_refuses_a_hand_edited_unsafe_value():
    fab_printer.save_entry(entry())
    path = fab_printer.config_path()
    path.write_text(path.read_text().replace("Vulcan", "Vul\\ncan", 1))
    with pytest.raises(fab_printer.PrinterError):
        fab_printer.load_config()


def test_remove_entry():
    fab_printer.save_entry(entry())
    assert fab_printer.remove_entry("nobody") is False
    assert fab_printer.remove_entry("vulcan") is True
    assert fab_printer.load_config() == {}
    assert fab_printer.remove_entry("vulcan") is False


def test_listen_window_outlasts_a_slow_announcer():
    # A live P2S was missed by a 6 s window right after discovery heard it in 15 s.
    assert fab_printer.LISTEN_SECONDS >= 15.0
