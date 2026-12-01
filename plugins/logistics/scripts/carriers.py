#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""Carrier detection, check digits and tracking links. Standard library only.

Formats come from the vendored jkeen/tracking_number_data files in `carriers/` (see `carriers/SOURCE.md`).
A number is accepted on its regex plus its check digit; the data's `additional` lookups are not needed.
"""
import json
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

CARRIER_DIR = Path(__file__).resolve().parent / "carriers"

CARRIERS = {
    "ups": "UPS",
    "fedex": "FedEx",
    "usps": "USPS",
    "dhl": "DHL",
    "ontrac": "OnTrac",
    "amazon": "Amazon Logistics",
}

URLS = {
    "usps": "https://tools.usps.com/go/TrackConfirmAction?tLabels={n}",
    "ups": "https://www.ups.com/track?tracknum={n}",
    "fedex": "https://www.fedex.com/fedextrack/?trknbr={n}",
    "dhl": "https://www.dhl.com/us-en/home/tracking.html?tracking-id={n}",
    "ontrac": "https://www.ontrac.com/tracking/?number={n}",
    "amazon": "https://track.amazon.com/tracking/{n}",
}

MAX_NUMBER_LEN = 40


@dataclass(frozen=True)
class Match:
    number: str
    carrier: str
    carrier_name: str
    format_id: str


def normalize(number: str) -> str:
    return re.sub(r"[\s\-.]+", "", number).upper()


def _format_id(fmt: dict) -> str:
    return fmt.get("id") or re.sub(r"[^a-z0-9]+", "_", fmt["name"].lower()).strip("_")


def _compile(pattern) -> re.Pattern:
    if isinstance(pattern, list):
        pattern = "".join(pattern)
    return re.compile(re.sub(r"\(\?<(?![=!])", "(?P<", pattern), re.VERBOSE)


def _load() -> list[tuple[str, str, re.Pattern, dict]]:
    formats = []
    for code in CARRIERS:
        data = json.loads((CARRIER_DIR / f"{code}.json").read_text())
        for fmt in data["tracking_numbers"]:
            formats.append((code, _format_id(fmt), _compile(fmt["regex"]), fmt.get("validation", {})))
    return formats


_FORMATS = _load()


# --- check digits: each takes (sequence, check_digit, **parameters) and returns bool ---

def _char_value(c: str) -> int:
    return int(c) if c.isdigit() else (ord(c) - 3) % 10


def _mod10(seq, check, modulo=10, evens_multiplier=None, odds_multiplier=None, reverse=False, **_):
    chars = seq[::-1] if reverse else seq
    total = 0
    for i, c in enumerate(chars):
        x = _char_value(c)
        if odds_multiplier and i % 2 == 1:
            x *= odds_multiplier
        elif evens_multiplier and i % 2 == 0:
            x *= evens_multiplier
        total += x
    rem = total % modulo
    expected = 0 if rem == 0 else modulo - rem
    return check.isdigit() and expected == int(check)


def _mod7(seq, check, modulo=7, **_):
    return seq.isdigit() and check.isdigit() and int(seq) % modulo == int(check)


def _s10(seq, check, **_):
    weights = [8, 6, 4, 2, 3, 5, 9, 7]
    if not (seq.isdigit() and check.isdigit()):
        return False
    rem = sum(int(a) * b for a, b in zip(seq, weights)) % 11
    expected = {1: 0, 0: 5}.get(rem, 11 - rem)
    return expected == int(check)


def _luhn(seq, check, **_):
    if not (seq.isdigit() and check.isdigit()):
        return False
    total = 0
    for i, c in enumerate(reversed(seq)):
        d = int(c)
        if i % 2 == 0:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return (10 - total % 10) % 10 == int(check)


def _mod_37_36(seq, check, **_):
    mod = 36
    cd = mod
    for c in seq:
        val = ord(c) - 55 if c.isalpha() else int(c)
        cd += val
        if cd > mod:
            cd -= mod
        cd *= 2
        if cd > mod:
            cd -= mod + 1
    cd = mod + 1 - cd
    if cd == mod:
        cd = 0
    computed = chr(cd + 55) if cd >= 10 else str(cd)
    return computed == check


def _sum_product(seq, check, weightings=(), modulo1=11, modulo2=10, **_):
    if not (seq.isdigit() and check.isdigit()):
        return False
    total = sum(int(a) * b for a, b in zip(seq, weightings))
    return total % modulo1 % modulo2 == int(check)


_CHECKSUMS = {
    "mod10": _mod10,
    "mod7": _mod7,
    "s10": _s10,
    "luhn": _luhn,
    "mod_37_36": _mod_37_36,
    "sum_product_with_weightings_and_modulo": _sum_product,
}


def _checksum_ok(m: re.Match, validation: dict) -> bool:
    spec = validation.get("checksum")
    if not spec:
        return True
    algo = _CHECKSUMS.get(spec["name"])
    groups = m.groupdict()
    if algo is None or groups.get("SerialNumber") is None or groups.get("CheckDigit") is None:
        return False
    seq = re.sub(r"\s+", "", groups["SerialNumber"])
    check = re.sub(r"\s+", "", groups["CheckDigit"])
    prepend = validation.get("serial_number_format", {}).get("prepend_if")
    if prepend and re.match(prepend["matches_regex"], seq):
        seq = prepend["content"] + seq
    params = {k: v for k, v in spec.items() if k != "name"}
    return algo(seq, check, **params)


def _matching_formats(number: str) -> list[tuple[str, str]]:
    """Every (carrier, format_id) the normalized number validates for."""
    out = []
    for code, fid, regex, validation in _FORMATS:
        m = regex.fullmatch(number)
        if m and _checksum_ok(m, validation):
            out.append((code, fid))
    return out


def candidates(number: str) -> list[Match]:
    number = normalize(number)
    seen = {}
    for code, fid in _matching_formats(number):
        seen.setdefault(code, Match(number, code, CARRIERS[code], fid))
    return list(seen.values())


_TOKEN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9.\-]*[A-Za-z0-9])?")


def detect(text: str) -> list[Match]:
    """Every valid tracking number in free text, de-duplicated by (carrier, number), in order of appearance."""
    tokens = list(_TOKEN.finditer(text))
    found: dict[tuple[str, str], Match] = {}
    i = 0
    while i < len(tokens):
        hit = None
        # Longest run of tokens separated by single spaces whose joined form validates.
        end = i
        while (end + 1 < len(tokens) and text[tokens[end].end():tokens[end + 1].start()] == " "
               and tokens[end + 1].end() - tokens[i].start() <= 2 * MAX_NUMBER_LEN):
            end += 1
        for j in range(end, i - 1, -1):
            joined = normalize(text[tokens[i].start():tokens[j].end()])
            if len(joined) > MAX_NUMBER_LEN:
                continue
            ms = candidates(joined)
            if ms:
                hit = (j, ms)
                break
        if hit:
            for m in hit[1]:
                found.setdefault((m.carrier, m.number), m)
            i = hit[0] + 1
        else:
            i += 1
    return list(found.values())


def tracking_url(carrier: str, number: str) -> str | None:
    template = URLS.get(carrier)
    if template is None:
        return None
    return template.format(n=quote(normalize(number), safe=""))
