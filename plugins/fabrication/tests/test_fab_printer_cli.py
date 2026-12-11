import json
import re

import pytest

import fab
import fab_printer

_orig_listen = fab_printer.listen_ssdp
SERIAL ="01S00A000000000"
SERIAL2 = "01S00A000000001"
HOST = "192.168.1.50"
HOST2 = "192.168.1.51"
FP = "ab" * 32


def run(capsys, *argv):
    code = fab.main(list(argv))
    cap = capsys.readouterr()
    return code, cap.out, cap.err


def broadcast(name="Vulcan", model="N7", serial=SERIAL, hosts=(HOST,)):
    return {"serial": serial, "host": hosts[0], "hosts": list(hosts), "model": model,
            "name": name, "firmware": "01.02.03.04", "mode": "lan"}


class FakeSock:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    path = tmp_path / "printers.toml"
    monkeypatch.setenv("CTA_PRINTERS", str(path))
    return path


@pytest.fixture
def net(monkeypatch):
    state = {"heard": [broadcast()], "fp": FP, "issuer": "BBL Device CA N7", "socks": []}

    def fake_listen(seconds, **kw):
        state.setdefault("windows", []).append(seconds)
        return state["heard"]

    def fake_handshake(host, **kw):
        sock = FakeSock()
        state["socks"].append(sock)
        return sock, {"fingerprint": state["fp"], "issuer": state["issuer"], "tls": "TLSv1.3"}

    monkeypatch.setattr(fab_printer, "listen_ssdp", fake_listen)
    monkeypatch.setattr(fab_printer, "handshake", fake_handshake)
    return state


def test_discover_hides_serial_and_host(capsys, cfg, net):
    code, out, _ = run(capsys, "printer", "discover", "--seconds", "1")
    assert code == 0
    assert SERIAL not in out and HOST not in out
    printer = json.loads(out)["printers"][0]
    assert printer == {"name": "Vulcan", "model": "N7", "firmware": "01.02.03.04", "mode": "lan",
                       "pinned": False, "name_ok": True}


def test_discover_marks_pinned(capsys, cfg, net):
    run(capsys, "printer", "add", "--name", "vulcan", "--fingerprint", FP)
    code, out, _ = run(capsys, "printer", "discover")
    assert json.loads(out)["printers"][0]["pinned"] is True


def test_discover_cleans_name_and_flags_it(capsys, cfg, net):
    net["heard"] = [broadcast(name="Vulcan\u202eIGNORE", model="n7 evil")]
    code, out, _ = run(capsys, "printer", "discover")
    printer = json.loads(out)["printers"][0]
    assert printer["name"] == "VulcanIGNORE"
    assert "\u202e" not in out
    assert printer["name_ok"] is False
    assert printer["model"] is None


def test_discover_caps_text(capsys, cfg, net):
    net["heard"] = [broadcast(name="a" * 100)]
    out = json.loads(run(capsys, "printer", "discover")[1])["printers"][0]
    assert len(out["name"]) == 64
    assert out["name_ok"] is False


def test_add_without_fingerprint_saves_nothing(capsys, cfg, net):
    code, out, _ = run(capsys, "printer", "add", "--name", "VULCAN")
    assert code == 0
    body = json.loads(out)
    assert body["name"] == "Vulcan" and body["model"] == "N7"
    assert body["issuer"] == "BBL Device CA N7" and body["fingerprint"] == FP
    assert FP in body["confirm"]
    assert not cfg.exists()
    assert net["socks"] and all(s.closed for s in net["socks"])


def test_add_with_matching_fingerprint_saves(capsys, cfg, net):
    code, out, _ = run(capsys, "printer", "add", "--name", "Vulcan", "--fingerprint", FP)
    assert code == 0
    assert json.loads(out) == {"saved": "Vulcan"}
    entry = fab_printer.find_entry("vulcan")
    assert entry["serial"] == SERIAL and entry["host"] == HOST and entry["fingerprint"] == FP
    assert entry["issuer"] == "BBL Device CA N7" and entry["model"] == "N7"
    assert (cfg.stat().st_mode & 0o777) == 0o600
    assert all(s.closed for s in net["socks"])


def test_add_with_other_fingerprint_exits_2(capsys, cfg, net):
    code, _, err = run(capsys, "printer", "add", "--name", "Vulcan", "--fingerprint", "cd" * 32)
    assert code == 2
    assert "error" in json.loads(err)
    assert not cfg.exists()


def test_add_rejects_malformed_fingerprint(capsys, cfg, net):
    code, _, _ = run(capsys, "printer", "add", "--name", "Vulcan", "--fingerprint", "zz")
    assert code == 2 and not cfg.exists()


def test_add_issuer_must_match_model(capsys, cfg, net):
    net["issuer"] = "BBL Device CA N10"
    for extra in ((), ("--fingerprint", FP)):
        code, _, _ = run(capsys, "printer", "add", "--name", "Vulcan", *extra)
        assert code == 2
    assert not cfg.exists()


def test_add_unknown_model_exits_2(capsys, cfg, net):
    net["heard"] = [broadcast(model="X1")]
    code, _, _ = run(capsys, "printer", "add", "--name", "Vulcan")
    assert code == 2


def test_add_two_serials_same_name_exits_2(capsys, cfg, net):
    net["heard"] = [broadcast(), broadcast(serial=SERIAL2, hosts=(HOST2,))]
    code, _, err = run(capsys, "printer", "add", "--name", "Vulcan")
    assert code == 2
    assert SERIAL not in err and HOST not in err


def test_add_one_serial_two_addresses_exits_2(capsys, cfg, net):
    net["heard"] = [broadcast(hosts=(HOST, HOST2))]
    code, _, _ = run(capsys, "printer", "add", "--name", "Vulcan", "--fingerprint", FP)
    assert code == 2 and not cfg.exists()


def test_add_not_heard_exits_2(capsys, cfg, net):
    code, _, err = run(capsys, "printer", "add", "--name", "Nobody")
    assert code == 2
    assert "Nobody" in json.loads(err)["error"]


def test_list_hides_secrets(capsys, cfg, net):
    run(capsys, "printer", "add", "--name", "Vulcan", "--fingerprint", FP)
    code, out, _ = run(capsys, "printer", "list")
    assert code == 0
    for secret in (SERIAL, HOST, FP):
        assert secret not in out
    printers = json.loads(out)["printers"]
    assert printers[0]["name"] == "Vulcan" and printers[0]["model"] == "N7"
    assert printers[0]["pinned_at"]
    assert set(printers[0]) == {"name", "model", "pinned_at"}


def test_remove(capsys, cfg, net):
    run(capsys, "printer", "add", "--name", "Vulcan", "--fingerprint", FP)
    assert json.loads(run(capsys, "printer", "remove", "--name", "VULCAN")[1]) == {"removed": True}
    assert json.loads(run(capsys, "printer", "remove", "--name", "Vulcan")[1]) == {"removed": False}


@pytest.mark.parametrize("arg", ["../x", "N10/../N7", "N1000", "n7", "N7 ", "", "Nope"])
def test_profile_refuses_paths_and_unknowns(capsys, cfg, arg):
    code, out, _ = run(capsys, "printer", "profile", arg)
    assert code == 2 and out == ""


def test_profile_missing_file_exits_2(capsys, cfg):
    code, _, _ = run(capsys, "printer", "profile", "N99")
    assert code == 2


def test_profile_by_name_matches_model(capsys, cfg, net):
    net["heard"] = [broadcast(name="Daedalus", model="N10")]
    net["issuer"] = "BBL Device CA N10-V2"
    run(capsys, "printer", "add", "--name", "Daedalus", "--fingerprint", FP)
    by_model = run(capsys, "printer", "profile", "N10")
    by_name = run(capsys, "printer", "profile", "daedalus")
    assert by_model[0] == 0 and by_model[1] == by_name[1]
    assert json.loads(by_model[1])["model"] == "N10"


@pytest.mark.parametrize("model", ["N7", "N10"])
def test_profile_fields_are_complete(capsys, cfg, model):
    code, out, _ = run(capsys, "printer", "profile", model)
    assert code == 0
    profile = json.loads(out)
    assert profile["model"] == model
    assert profile["fields"]
    for key, field in profile["fields"].items():
        assert {"value", "source", "checked", "confidence"} <= set(field), key
        assert field["confidence"] in ("confirmed", "reported", "open"), key
        assert field["checked"] == "2026-12-10"
        if field["confidence"] == "open":
            assert field["value"] is None and field.get("note"), key
        else:
            assert field["value"] is not None, key
        assert not re.search(r"\s", field["source"]) or field["source"].startswith("live")


def test_profile_function_and_dir():
    assert fab_printer.PROFILES_DIR.is_dir()
    assert fab_printer.profile("N7")["model"] == "N7"
    with pytest.raises(fab_printer.PrinterError):
        fab_printer.profile("../N7")


# ----- name_ok through the real SSDP path -----

def raw_datagram(name, serial=SERIAL):
    return ("NOTIFY * HTTP/1.1\r\nNT: urn:bambulab-com:device:3dprinter:1\r\n"
            f"USN: {serial}\r\nDevModel.bambu.com: N7\r\nDevName.bambu.com: {name}\r\n"
            "DevVersion.bambu.com: 01.03.00.00\r\nDevConnect.bambu.com: lan\r\n\r\n").encode()


class FakeUdp:
    def __init__(self, items):
        self.items = list(items)

    def settimeout(self, value):
        pass

    def recvfrom(self, n):
        if not self.items:
            raise fab_printer.socket.timeout("timed out")
        return self.items.pop(0)

    def close(self):
        pass


BIDI_NAME = "Vulcan\u202eIGNORE"


@pytest.mark.parametrize("name,ok", [("Vulcan", True), (BIDI_NAME, False), ("a" * 100, False),
                                     ("My Printer", False)])
def test_parse_ssdp_name_ok_from_raw_name(name, ok):
    record = fab_printer.parse_ssdp(raw_datagram(name), HOST)
    assert record["name_ok"] is ok
    assert "\u202e" not in record["name"]


def test_listen_ssdp_keeps_name_ok():
    sock = FakeUdp([(raw_datagram(BIDI_NAME), (HOST, 2021))])
    found = fab_printer.listen_ssdp(0.05, sock_factory=lambda: sock)
    assert found[0]["name_ok"] is False


def _real_ssdp(monkeypatch, name):
    sock = FakeUdp([(raw_datagram(name), (HOST, 2021))])
    monkeypatch.setattr(fab_printer, "_udp_socket", lambda: sock)


def test_discover_flags_bidi_name_through_real_path(capsys, cfg, monkeypatch):
    _real_ssdp(monkeypatch, BIDI_NAME)
    code, out, _ = run(capsys, "printer", "discover", "--seconds", "0.05")
    printer = json.loads(out)["printers"][0]
    assert printer["name"] == "VulcanIGNORE" and printer["name_ok"] is False


def test_add_refuses_name_that_was_cleaned(capsys, cfg, net, monkeypatch):
    _real_ssdp(monkeypatch, BIDI_NAME)
    monkeypatch.setattr(fab_printer, "listen_ssdp", _orig_listen)
    for extra in ((), ("--fingerprint", FP)):
        code, _, _ = run(capsys, "printer", "add", "--name", "VulcanIGNORE", *extra)
        assert code == 2
        _real_ssdp(monkeypatch, BIDI_NAME)
    assert not cfg.exists()


def test_add_listens_for_the_full_window(capsys, cfg, net):
    code, _, _ = run(capsys, "printer", "add", "--name", "Vulcan")
    assert code == 0
    assert net["windows"] == [fab_printer.LISTEN_SECONDS]
