#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""Bambu printer client: state parsers, read-only pinned-TLS transport and config. Standard library only.

Every parser is pure: it takes the merged state dict `{"print": {...}, "info": {...}}` the printer
reported and returns plain records. A missing or unknown field is `None`; a parser never raises on
odd input. Free text from the printer is untrusted, so every string passes through `clean_text`.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import math
import os
import re
import socket
import ssl
import struct
import tempfile
import time
import tomllib
import unicodedata
from pathlib import Path

HMS_URL = "https://wiki.bambulab.com/en/hms/error-code?code={code}"
AMS_MODELS = {"n3f": "AMS 2 Pro", "n3s": "AMS HT", "n10a": "AMS 3H"}

TEXT_LIMIT = 64
_STRIPPED_CATEGORIES = frozenset({"Cc", "Cf", "Zl", "Zp"})
_COLOR_RE = re.compile(r"#[0-9A-F]{6}")
_RAW_COLOR_RE = re.compile(r"(?:[0-9A-Fa-f]{6}|[0-9A-Fa-f]{8})")
# Nozzle type code: character 2 is the flow, characters 3-4 the material.
_NOZZLE_FLOWS = {"S": "standard", "H": "high", "E": "high", "U": "tpu-high", "T": "tpu-high"}
_NOZZLE_MATERIALS = {"00": "stainless steel", "01": "hardened steel", "05": "tungsten carbide"}
# Which module kind (the part of `info.module[].name` before "/") describes a unit, by unit id.
_AMS_ID_KINDS = ((range(0, 4), "n3f"), (range(32, 36), "n10a"), (range(128, 136), "n3s"))
# Bit offset of a unit's trays in `tray_exist_bits`; HT units have no known offset.
_AMS_BIT_OFFSETS = {32: 28}


def clean_text(value: object, limit: int = TEXT_LIMIT) -> str | None:
    """Printer text made safe to show: control, format and line-separator characters removed, then cut."""
    if value is None:
        return None
    text = "".join(c for c in str(value) if unicodedata.category(c) not in _STRIPPED_CATEGORIES)
    return text[:limit]


def hms_code(attr: int, code: int) -> str:
    return "%04X-%04X-%04X-%04X" % (attr >> 16 & 0xFFFF, attr & 0xFFFF, code >> 16 & 0xFFFF, code & 0xFFFF)


def _dict(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def _list(value: object) -> list:
    return value if isinstance(value, list) else []


def _text(value: object) -> str | None:
    return clean_text(value) or None


def _float(value: object) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _int(value: object, base: int = 10) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, float):
        return int(value) if math.isfinite(value) else None
    try:
        return int(str(value).strip(), base)
    except ValueError:
        return None


def _parts(state: object) -> tuple[dict, dict]:
    state = _dict(state)
    return _dict(state.get("print")), _dict(state.get("info"))


def _module(info: dict, name: str) -> dict:
    for module in _list(info.get("module")):
        if _dict(module).get("name") == name:
            return module
    return {}


def _hms(raw: object) -> list[dict]:
    out = []
    for entry in _list(raw):
        attr, code = _int(_dict(entry).get("attr")), _int(_dict(entry).get("code"))
        if attr is None or code is None:
            continue
        label = hms_code(attr, code)
        out.append({"code": label, "url": HMS_URL.format(code=label)})
    return out


def status(state: dict) -> dict:
    print_, info = _parts(state)
    ota = _module(info, "ota")
    chamber = _dict(_dict(_dict(print_.get("device")).get("ctc")).get("info")).get("temp")
    if chamber is None:
        chamber = print_.get("chamber_temper")
    return {
        "state": _text(print_.get("gcode_state")),
        "job": _text(print_.get("subtask_name")),
        "progress_pct": _int(print_.get("mc_percent")),
        "minutes_left": _int(print_.get("mc_remaining_time")),
        "layer": _int(print_.get("layer_num")),
        "total_layers": _int(print_.get("total_layer_num")),
        "nozzle_c": _float(print_.get("nozzle_temper")),
        "nozzle_target_c": _float(print_.get("nozzle_target_temper")),
        "bed_c": _float(print_.get("bed_temper")),
        "bed_target_c": _float(print_.get("bed_target_temper")),
        "chamber_c": _float(chamber),
        "chamber_target_c": _float(print_.get("chamber_target_temper")),
        "print_error": _int(print_.get("print_error")),
        "hms": _hms(print_.get("hms")),
        "firmware": _text(ota.get("sw_ver")),
        "product": _text(ota.get("product_name")),
        "source": "printer",
    }


def _unit_kind(unit_id: int | None) -> str | None:
    for ids, kind in _AMS_ID_KINDS:
        if unit_id in ids:
            return kind
    return None


def _module_kinds(info: dict) -> dict[str, list[str]]:
    """Module kinds in order of appearance: {"n3f": ["AMS 2 Pro", ...]}."""
    kinds: dict[str, list[str]] = {}
    for module in _list(info.get("module")):
        kind = str(_dict(module).get("name") or "").split("/")[0]
        if kind in AMS_MODELS:
            kinds.setdefault(kind, []).append(AMS_MODELS[kind])
    return kinds


def _color(value: object) -> str | None:
    if not isinstance(value, str) or not _RAW_COLOR_RE.fullmatch(value):
        return None
    color = "#" + value[:6].upper()
    return color if _COLOR_RE.fullmatch(color) else None


def _present(tray: dict, exist_bits: int | None, offset: int | None, tray_id: int | None) -> bool:
    if tray.get("tray_type"):
        return True
    if exist_bits is None or offset is None or tray_id is None:
        return False
    return bool(exist_bits >> (offset + tray_id) & 1)


def _slot(slot_number: int, tray: dict, present: bool) -> dict:
    material = _text(tray.get("tray_type"))
    uuid = str(tray.get("tray_uuid") or "")
    if not present:
        status_, confidence = "empty", None
    elif material is None:
        status_, confidence = "unknown", "low"
    elif uuid.strip("0"):
        status_, confidence = "rfid", "high"
    else:
        status_, confidence = "user", "medium"
    full = status_ != "empty"
    remain = _int(tray.get("remain"))
    return {
        "slot": slot_number,
        "status": status_,
        "confidence": confidence,
        "material": material if full else None,
        "color": _color(tray.get("tray_color")) if full else None,
        "profile_id": _text(tray.get("tray_info_idx")) if full else None,
        "profile_name": _text(tray.get("tray_sub_brands")) if full else None,
        "diameter_mm": _float(tray.get("tray_diameter")) if full else None,
        "remain_pct": remain if full and remain is not None and remain >= 0 else None,
    }


def _zone(raw: dict) -> dict:
    return {
        "id": _int(raw.get("zone_id")),
        "humidity_index": _int(raw.get("humidity")),
        "temp_c": _float(raw.get("temp")),
        # zone_slots are 0-based tray ids; number them like the unit's slots (tray id + 1).
        "slots": [n + 1 for n in (_int(s) for s in _list(raw.get("zone_slots"))) if n is not None],
    }


def ams(state: dict) -> dict:
    print_, info = _parts(state)
    ams_block = _dict(print_.get("ams"))
    exist_bits = _int(ams_block.get("tray_exist_bits"), 16)
    models = _module_kinds(info)
    used: dict[str, int] = {}
    units = []
    for raw in _list(ams_block.get("ams")):
        raw = _dict(raw)
        unit_id = _int(raw.get("id"))
        kind = _unit_kind(unit_id)
        model = None
        if kind in models:
            index = used.get(kind, 0)
            used[kind] = index + 1
            model = models[kind][index] if index < len(models[kind]) else None
        offset = _AMS_BIT_OFFSETS.get(unit_id, 4 * unit_id if unit_id in range(4) else None)
        slots = []
        for position, tray in enumerate(_list(raw.get("tray"))):
            tray = _dict(tray)
            tray_id = _int(tray.get("id"))
            number = (tray_id if tray_id is not None else position) + 1
            slots.append(_slot(number, tray, _present(tray, exist_bits, offset, tray_id)))
        units.append({
            "id": unit_id,
            "model": _text(model),
            "humidity_index": _int(raw.get("humidity")),
            "temp_c": _float(raw.get("temp")),
            "zones": [_zone(_dict(z)) for z in _list(raw.get("zone_info"))],
            "slots": slots,
        })
    external = [_slot(position + 1, _dict(tray), bool(_dict(tray).get("tray_type")))
                for position, tray in enumerate(_list(print_.get("vir_slot")))]
    return {"units": units, "external": external, "source": "printer"}


def _nozzle(hotend: int, diameter: object, code: object, filament: object) -> dict:
    code_text = str(code or "").split("-")[0]
    material = _NOZZLE_MATERIALS.get(code_text[2:4])
    flow = _NOZZLE_FLOWS.get(code_text[1:2])
    return {
        "hotend": hotend,
        "diameter_mm": _float(diameter),
        "type": _text(code_text or None),
        "material": material,
        "flow": flow,
        "filament": _text(filament) if filament else None,
        "source": "printer",
    }


def nozzles(state: dict) -> list[dict]:
    print_, _info = _parts(state)
    entries = _list(_dict(_dict(print_.get("device")).get("nozzle")).get("info"))
    if entries:
        out = []
        for position, raw in enumerate(entries):
            raw = _dict(raw)
            addr = _int(raw.get("addr_id"))
            out.append(_nozzle((addr if addr is not None else position) + 1, raw.get("diameter"),
                               raw.get("type"), raw.get("fila_id")))
        return out
    if print_.get("nozzle_diameter") is None and print_.get("nozzle_type") is None:
        return []
    return [_nozzle(1, print_.get("nozzle_diameter"), print_.get("nozzle_type"), None)]


# ===== transport, pinning and config =====

PORT = 8883
SSDP_PORT = 2021
SSDP_NT = "urn:bambulab-com:device:3dprinter:1"
MQTT_USER = "bblp"
MAX_PACKET = 4 * 1024 * 1024
# The only two requests this client ever publishes.
PUSHALL = {"pushing": {"sequence_id": "0", "command": "pushall", "version": 1, "push_target": 1}}
GET_VERSION = {"info": {"sequence_id": "1", "command": "get_version"}}

_FIELD_RE = re.compile(r"[A-Za-z0-9._:-]{1,64}")
NAME_RE = re.compile(r"[A-Za-z0-9._-]{1,64}")
_ISSUER_RE = re.compile(r"[A-Za-z0-9 .-]{1,64}")
_ENTRY_FIELDS = ("name", "model", "serial", "host", "fingerprint", "issuer", "pinned_at")


class PrinterError(Exception):
    """A message safe to show: never the access code, a host or a serial."""


# ----- config -----

def config_path() -> Path:
    env = os.environ.get("CTA_PRINTERS")
    return Path(env).expanduser() if env else Path.home() / ".config" / "cta" / "printers.toml"


def _validate_entry(entry: object) -> dict:
    if not isinstance(entry, dict) or set(entry) != set(_ENTRY_FIELDS):
        raise PrinterError("printer entry must have exactly: " + ", ".join(_ENTRY_FIELDS))
    for key in _ENTRY_FIELDS:
        pattern = _ISSUER_RE if key == "issuer" else _FIELD_RE
        value = entry[key]
        if not isinstance(value, str) or not pattern.fullmatch(value):
            raise PrinterError(f"printer entry field {key} has unsafe or empty text")
    return {key: entry[key] for key in _ENTRY_FIELDS}


def load_config() -> dict[str, dict]:
    path = config_path()
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return {}
    except OSError:
        raise PrinterError("printers config could not be read") from None
    try:
        rows = _list(tomllib.loads(raw.decode("utf-8")).get("printer"))
    except (ValueError, UnicodeDecodeError):
        raise PrinterError("printers config is not valid TOML") from None
    out: dict[str, dict] = {}
    for row in rows:
        clean = _validate_entry(row)
        if any(key.lower() == clean["name"].lower() for key in out):
            raise PrinterError("printers config repeats a printer name")
        out[clean["name"]] = clean
    return out


def find_entry(name: str) -> dict | None:
    wanted = str(name).lower()
    for key, value in load_config().items():
        if key.lower() == wanted:
            return value
    return None


def _write_config(entries: list[dict]) -> None:
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    lines = ["# Managed by fab.py printer. Pins only; never an access code.", ""]
    for item in entries:
        lines.append("[[printer]]")
        lines.extend(f'{key} = "{item[key]}"' for key in _ENTRY_FIELDS)
        lines.append("")
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".printers-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            os.fchmod(handle.fileno(), 0o600)
            handle.write("\n".join(lines))
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def save_entry(entry: dict) -> None:
    clean = _validate_entry(entry)
    kept = [e for e in load_config().values() if e["name"].lower() != clean["name"].lower()]
    _write_config(kept + [clean])


def remove_entry(name: str) -> bool:
    entries = list(load_config().values())
    kept = [e for e in entries if e["name"].lower() != str(name).lower()]
    if len(kept) == len(entries):
        return False
    _write_config(kept)
    return True


# ----- capability profiles -----

PROFILES_DIR = Path(__file__).resolve().parent.parent / "profiles"
_MODEL_KEY_RE = re.compile(r"N\d{1,3}")


def profile(model: str) -> dict:
    """The capability profile for a model key such as N7; never a path built from free text."""
    if not isinstance(model, str) or not _MODEL_KEY_RE.fullmatch(model):
        raise PrinterError("profile takes a model such as N7 or N10, or a configured printer name")
    path = PROFILES_DIR / f"{model}.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise PrinterError(f"no capability profile for {model}") from None


# ----- SSDP discovery -----

def parse_ssdp(datagram: bytes, addr: str) -> dict | None:
    """A Bambu NOTIFY as a record, or None. The host is the source address, never a header."""
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        return None
    if ip.version != 4 or not ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_unspecified:
        return None
    headers: dict[str, str] = {}
    for line in datagram.decode("utf-8", "replace").splitlines():
        key, sep, value = line.partition(":")
        if sep:
            headers.setdefault(key.strip().lower(), value.strip())
    if headers.get("nt") != SSDP_NT:
        return None
    serial = headers.get("usn", "")
    if not _FIELD_RE.fullmatch(serial):
        return None
    raw_name = headers.get("devname.bambu.com", "")
    return {"serial": serial, "host": str(ip), "model": _text(headers.get("devmodel.bambu.com")),
            "name": _text(raw_name), "name_ok": bool(NAME_RE.fullmatch(raw_name)),
            "firmware": _text(headers.get("devversion.bambu.com")),
            "mode": _text(headers.get("devconnect.bambu.com"))}


def _udp_socket():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    if hasattr(socket, "SO_REUSEPORT"):
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
    sock.bind(("", SSDP_PORT))
    return sock


# How long to listen for one printer's announcement. A P2S was missed by 6 s right after
# discovery heard it within its default 15 s.
LISTEN_SECONDS = 15.0


def listen_ssdp(seconds: float, *, sock_factory=None) -> list[dict]:
    """Printers heard for `seconds`, one per serial; `hosts` lists every address it came from."""
    sock = (sock_factory or _udp_socket)()
    found: dict[str, dict] = {}
    deadline = time.monotonic() + seconds
    try:
        while (left := deadline - time.monotonic()) > 0:
            sock.settimeout(min(left, 1.0))
            try:
                data, source = sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            record = parse_ssdp(data, source[0])
            if record is None:
                continue
            known = found.setdefault(record["serial"], {**record, "hosts": []})
            if record["host"] not in known["hosts"]:
                known["hosts"].append(record["host"])
    finally:
        sock.close()
    return list(found.values())


# ----- certificate -----

def _der_read(buf: bytes, pos: int) -> tuple[int, int, int]:
    """(tag, start, end) of the element at pos."""
    tag, first = buf[pos], buf[pos + 1]
    if first < 0x80:
        start, length = pos + 2, first
    else:
        count = first & 0x7F
        if not 1 <= count <= 4:
            raise ValueError("bad length")
        start = pos + 2 + count
        length = int.from_bytes(buf[pos + 2:start], "big")
    end = start + length
    if end > len(buf):
        raise ValueError("truncated")
    return tag, start, end


def _der_children(buf: bytes, start: int, end: int):
    pos = start
    while pos < end:
        tag, inner, stop = _der_read(buf, pos)
        yield tag, inner, stop
        pos = stop


def issuer_cn(der: bytes) -> str | None:
    """The issuer's commonName (OID 2.5.4.3) from a DER certificate, or None. Never raises."""
    try:
        _, start, _ = _der_read(der, 0)
        _, tbs_start, tbs_end = _der_read(der, start)
        elements = list(_der_children(der, tbs_start, tbs_end))
        if elements and elements[0][0] == 0xA0:  # explicit version
            elements = elements[1:]
        _, issuer_start, issuer_end = elements[2]  # after serial and signature algorithm
        for _, rdn_start, rdn_end in _der_children(der, issuer_start, issuer_end):
            for _, attr_start, attr_end in _der_children(der, rdn_start, rdn_end):
                parts = list(_der_children(der, attr_start, attr_end))
                (_, oid_start, oid_end), (_, val_start, val_end) = parts[0], parts[1]
                if der[oid_start:oid_end] == b"\x55\x04\x03":
                    return _text(der[val_start:val_end].decode("utf-8", "replace"))
    except (IndexError, ValueError, TypeError):
        return None
    return None


# ----- TLS -----

def _context(max12: bool) -> ssl.SSLContext:
    """Trust is the certificate pin, checked right after the handshake, not a CA chain."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    if max12:
        ctx.maximum_version = ssl.TLSVersion.TLSv1_2
    return ctx


def _wrap(sock, max12: bool):
    return _context(max12).wrap_socket(sock)


def handshake(host: str, *, port: int = PORT, timeout: float = 6.0, connect=None):
    """Open the TLS connection; returns (socket, {fingerprint, issuer, tls}). Sends nothing.

    `connect(host, port, timeout)` may return an already-wrapped socket-like (tests).
    """
    if connect is not None:
        sock = connect(host, port, timeout)
    else:
        sock = None
        for max12 in (False, True):
            raw = socket.create_connection((host, port), timeout=timeout)
            try:
                sock = _wrap(raw, max12)
                break
            except ssl.SSLError:
                raw.close()
        if sock is None:
            raise PrinterError("TLS handshake failed")
    der = sock.getpeercert(binary_form=True)
    if not der:
        sock.close()
        raise PrinterError("the printer presented no certificate")
    return sock, {"fingerprint": hashlib.sha256(der).hexdigest(), "issuer": issuer_cn(der),
                  "tls": sock.version()}


# ----- MQTT 3.1.1 (just enough, QoS 0) -----

def _remaining_length(n: int) -> bytes:
    out = bytearray()
    while True:
        n, low = divmod(n, 128)
        out.append(low | (0x80 if n else 0))
        if not n:
            return bytes(out)


def _mqtt_str(text: str) -> bytes:
    raw = text.encode()
    return struct.pack("!H", len(raw)) + raw


def _connect_packet(client_id: str, user: str, secret: str) -> bytes:
    body = (_mqtt_str("MQTT") + bytes([4, 0b11000010]) + struct.pack("!H", 60) +
            _mqtt_str(client_id) + _mqtt_str(user) + _mqtt_str(secret))
    return bytes([0x10]) + _remaining_length(len(body)) + body


def _subscribe_packet(topic: str) -> bytes:
    body = struct.pack("!H", 1) + _mqtt_str(topic) + bytes([0])
    return bytes([0x82]) + _remaining_length(len(body)) + body


def _publish_packet(topic: str, payload: bytes) -> bytes:
    body = _mqtt_str(topic) + payload
    return bytes([0x30]) + _remaining_length(len(body)) + body


def _recv_exact(sock, n: int) -> bytes:
    data = b""
    while len(data) < n:
        chunk = sock.recv(n - len(data))
        if not chunk:
            raise ConnectionError("closed")
        data += chunk
    return data


def _read_packet(sock) -> tuple[int, bytes]:
    first = _recv_exact(sock, 1)[0]
    length, mult = 0, 1
    for _ in range(4):
        byte = _recv_exact(sock, 1)[0]
        length += (byte & 0x7F) * mult
        if not byte & 0x80:
            break
        mult *= 128
    else:
        raise ConnectionError("bad length")
    if length > MAX_PACKET:
        raise ConnectionError("packet too large")
    return first, _recv_exact(sock, length)


def _report_message(first: int, body: bytes) -> dict | None:
    """The JSON object of a PUBLISH packet, or None for anything else."""
    if first >> 4 != 3 or len(body) < 2:
        return None
    start = 2 + struct.unpack("!H", body[:2])[0]
    if (first >> 1) & 3:  # QoS above 0 carries a packet id
        start += 2
    try:
        msg = json.loads(body[start:])
    except ValueError:
        return None
    return msg if isinstance(msg, dict) else None


def _merge(into: dict, delta: dict) -> dict:
    for key, value in delta.items():
        if isinstance(value, dict) and isinstance(into.get(key), dict):
            _merge(into[key], value)
        else:
            into[key] = value
    return into


# ----- read-only session -----

def _moved_host(entry: dict, name: str, ssdp) -> str:
    heard = [r for r in ssdp(LISTEN_SECONDS) if r.get("serial") == entry["serial"]]
    hosts = sorted({h for r in heard for h in (r.get("hosts") or [r.get("host")]) if h})
    if not hosts:
        raise PrinterError(f"no answer from {name}")
    if len(hosts) > 1:
        raise PrinterError(f"{name} answered from more than one address; check the network")
    return hosts[0]


def _session(sock, entry: dict, name: str, code: str, window: float) -> dict:
    serial = entry["serial"]
    merged: dict = {}
    try:
        sock.settimeout(6.0)
        sock.sendall(_connect_packet(f"cta-fab-{os.getpid()}", MQTT_USER, code))
        first, body = _read_packet(sock)
        if first >> 4 != 2 or len(body) < 2:
            raise PrinterError(f"unexpected reply from {name}")
        if body[1] in (4, 5):
            raise PrinterError(f"access code refused for {name}: set it again in the Keychain "
                               f"(service cta-" + f"printer, account {name})")
        if body[1] != 0:
            raise PrinterError(f"{name} refused the connection (code {body[1]})")
        sock.sendall(_subscribe_packet(f"device/{serial}/report"))
        request = f"device/{serial}/request"
        for payload in (PUSHALL, GET_VERSION):
            sock.sendall(_publish_packet(request, json.dumps(payload).encode()))
        deadline = time.monotonic() + window
        while (left := deadline - time.monotonic()) > 0:
            sock.settimeout(left)
            try:
                msg = _report_message(*_read_packet(sock))
            except OSError:
                break
            if msg is None:
                continue
            _merge(merged, msg)
            if "gcode_state" in _dict(merged.get("print")) and "module" in _dict(merged.get("info")):
                break
        try:
            sock.sendall(bytes([0xE0, 0]))
        except OSError:
            pass
    except PrinterError:
        raise
    except OSError as err:
        raise PrinterError(f"no reply from {name} ({type(err).__name__})") from None
    finally:
        sock.close()
    if not merged:
        raise PrinterError(f"no status received from {name}")
    return merged


def read_state(entry: dict, code: str, *, window: float = 8.0, connect=None,
               ssdp=listen_ssdp) -> dict:
    """Pinned, read-only status pull: the merged {"print": ..., "info": ...}."""
    entry = _validate_entry(entry)
    name = entry["name"]
    host, moved = entry["host"], False
    while True:
        try:
            sock, info = handshake(host, connect=connect)
            break
        except PrinterError:
            raise PrinterError(f"TLS handshake failed with {name}") from None
        except OSError:
            if moved:
                raise PrinterError(f"no answer from {name}") from None
            host, moved = _moved_host(entry, name, ssdp), True
    if not hmac.compare_digest(info["fingerprint"], entry["fingerprint"].lower()):
        sock.close()
        raise PrinterError(f"certificate changed for {name}: check the printer, then run "
                           f"fab.py printer add {name} again")
    if moved and find_entry(name) is not None:
        save_entry({**entry, "host": host})
    return _session(sock, entry, name, code, window)
