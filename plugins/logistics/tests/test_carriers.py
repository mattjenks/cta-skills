import json
from pathlib import Path

import pytest

import carriers

CARRIER_DIR = Path(carriers.__file__).resolve().parent / "carriers"
CODES = ["ups", "fedex", "usps", "dhl", "ontrac", "amazon"]


def _formats():
    for code in CODES:
        for fmt in json.loads((CARRIER_DIR / f"{code}.json").read_text())["tracking_numbers"]:
            yield code, fmt


VALID = [(c, f["name"], n) for c, f in _formats() for n in f["test_numbers"]["valid"]]
INVALID = [(c, f["name"], n) for c, f in _formats() for n in f["test_numbers"]["invalid"]]


def _format_ids(code, name):
    return [f for c, f in _formats() if c == code and f["name"] == name][0]


@pytest.mark.parametrize("code,name,number", VALID)
def test_valid_numbers_detected(code, name, number):
    assert code in {m.carrier for m in carriers.candidates(carriers.normalize(number))}
    assert any(c == code for c, _ in carriers._matching_formats(carriers.normalize(number)))


@pytest.mark.parametrize("code,name,number", INVALID)
def test_invalid_numbers_rejected(code, name, number):
    fmt_id = carriers._format_id(_format_ids(code, name))
    assert (code, fmt_id) not in carriers._matching_formats(carriers.normalize(number))


def test_carriers_table():
    assert set(carriers.CARRIERS) == set(CODES)
    assert carriers.CARRIERS["ups"] == "UPS"


def test_normalize_spaces_and_case():
    assert carriers.normalize("1z 999 aa1 01 2345 6784") == "1Z999AA10123456784"
    assert carriers.normalize("c-110.31 500") == "C11031500"


def test_candidates_carry_names():
    (m,) = [m for m in carriers.candidates("1Z999AA10123456784") if m.carrier == "ups"]
    assert m == carriers.Match("1Z999AA10123456784", "ups", "UPS", "ups")


def test_detect_in_prose():
    text = (
        "Hi sam, your order 112-1234567-1234567 has shipped.\n"
        "Track it with UPS: 1z 999 aa1 01 2345 6784 or the USPS number 9400 1112 0620 6406 2607 87.\n"
        "Repeat: 1Z999AA10123456784. Thanks!"
    )
    found = [(m.carrier, m.number) for m in carriers.detect(text)]
    assert ("ups", "1Z999AA10123456784") in found
    assert ("usps", "9400111206206406260787") in found
    assert found.index(("ups", "1Z999AA10123456784")) < found.index(("usps", "9400111206206406260787"))
    assert len(found) == len(set(found))
    assert not any("11212345671234567" in n for _, n in found)


def test_detect_nothing():
    assert carriers.detect("no numbers here, only words and 2026") == []


def test_ambiguous_number_returns_both_candidates():
    number = "4201028200009261290113185417468510"
    assert {m.carrier for m in carriers.candidates(number)} == {"fedex", "usps"}
    assert {m.carrier for m in carriers.detect(f"Parcel {number} shipped")} == {"fedex", "usps"}


@pytest.mark.parametrize(
    "code,number,url",
    [
        ("usps", "9400111206206406260787", "https://tools.usps.com/go/TrackConfirmAction?tLabels=9400111206206406260787"),
        ("ups", "1Z5R89390357567127", "https://www.ups.com/track?tracknum=1Z5R89390357567127"),
        ("fedex", "986578788855", "https://www.fedex.com/fedextrack/?trknbr=986578788855"),
        ("dhl", "3318810025", "https://www.dhl.com/us-en/home/tracking.html?tracking-id=3318810025"),
        ("ontrac", "C11031500001879", "https://www.ontrac.com/tracking/?number=C11031500001879"),
        ("amazon", "TBA000000000000", "https://track.amazon.com/tracking/TBA000000000000"),
    ],
)
def test_url_for_each_carrier(code, number, url):
    assert carriers.tracking_url(code, number) == url


def test_url_unknown_is_none():
    assert carriers.tracking_url("other", "X") is None


def test_url_quotes_number():
    assert carriers.tracking_url("ups", "1z 99/9&x") == "https://www.ups.com/track?tracknum=1Z99%2F9%26X"


def test_checksum_primitives():
    assert carriers._mod7("3318810025"[:-1], "5")
    assert carriers._luhn("7992739871", "3")
    assert not carriers._luhn("7992739871", "4")
    assert carriers._s10("12345678", "5")
    assert not carriers._s10("12345678", "6")
    assert carriers._mod_37_36("0", "2")
    assert not carriers._mod_37_36("0", "3")


def test_detect_long_lines_are_fast():
    import time
    for text in (" ".join(["word"] * 5000), " ".join(["1234", "ab"] * 2500)):
        t = time.perf_counter()
        carriers.detect(text)
        assert time.perf_counter() - t < 1
