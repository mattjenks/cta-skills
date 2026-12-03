import copy
import json

import pytest

import purchase_event as pe

EXAMPLE = {
    "schema": "cta.purchase.event",
    "version": 1,
    "id": "email:alex-mailbox:msg-0001",
    "channel": "email",
    "source_ref": "msg-0001",
    "mailbox": "alex-mailbox",
    "at": "2026-11-30T09:15:00",
    "kind": "order",
    "store": "Example Store",
    "order_number": "EX-1001",
    "ordered_on": "2026-11-30",
    "in_store": False,
    "status": "ORDERED",
    "exception": None,
    "lines": [{"name": "Widget Blue 1.75mm", "qty": 2, "unit_price": "$18.99", "sku": "W-175-BL"}],
    "totals": {"subtotal": "$37.98", "tax": "$3.04", "shipping": "$5.00", "discount": "$0.00",
               "total": "$46.02"},
    "shipment": {"carrier": "UPS", "tracking_number": "1Z999AA10123456784", "package_index": 1,
                 "package_count": 2, "eta": "2026-12-04",
                 "items": [{"name": "Widget Blue 1.75mm", "qty": None}]},
    "units": None,
    "detail": "Thanks for your order",
}


def ev(**changes):
    doc = copy.deepcopy(EXAMPLE)
    doc.update(changes)
    return doc


def code(excinfo) -> str:
    return str(excinfo.value)


def test_valid_event_round_trip():
    out = pe.validate(copy.deepcopy(EXAMPLE))
    for key, value in EXAMPLE.items():
        assert out[key] == value, key


def test_constants():
    assert pe.SCHEMA == "cta.purchase.event" and pe.VERSION == 1
    assert pe.KINDS == ("order", "status", "receipt", "confirm", "report")
    assert pe.CHANNELS == ("email", "chat", "photo")
    assert len(pe.LIFECYCLE) == 16
    assert pe.EXCEPTIONS == ("delayed", "on_hold", "attempted", "pickup", "lost", "damaged")


def test_rejects_unknown_key():
    with pytest.raises(pe.EventError):
        pe.validate(ev(surprise=1))


def test_rejects_url_in_name():
    doc = ev(lines=[{"name": "see https://example.com", "qty": 1, "unit_price": None, "sku": None}])
    with pytest.raises(pe.EventError):
        pe.validate(doc)
    with pytest.raises(pe.EventError):
        pe.validate(ev(detail="visit www.example.com"))


def test_rejects_bad_status():
    with pytest.raises(pe.EventError):
        pe.validate(ev(status="SHIPPING"))
    with pytest.raises(pe.EventError):
        pe.validate(ev(exception="stuck"))


def test_rejects_bad_money():
    doc = ev()
    doc["lines"][0]["unit_price"] = "18.99"
    with pytest.raises(pe.EventError):
        pe.validate(doc)


def test_rejects_oversized_money_without_echo():
    big = "$99999999999999999999999"
    for where in ("unit_price", "total"):
        doc = ev()
        if where == "unit_price":
            doc["lines"][0]["unit_price"] = big
        else:
            doc["totals"] = {"total": big}
        with pytest.raises(pe.EventError) as e:
            pe.validate(doc)
        assert "9999" not in str(e.value) and code(e).startswith("bad_value: ")
    doc = ev()
    doc["lines"][0]["unit_price"] = "$999999999.99"
    pe.validate(doc)  # nine integer digits is the largest accepted


def test_rejects_qty_zero():
    doc = ev()
    doc["lines"][0]["qty"] = 0
    with pytest.raises(pe.EventError) as e:
        pe.validate(doc)
    assert code(e) == "bad_value: lines[0].qty"
    for bad in (1000, True, "2", 1.5):
        doc["lines"][0]["qty"] = bad
        with pytest.raises(pe.EventError):
            pe.validate(doc)


def test_confirm_requires_units():
    base = ev(kind="confirm", id="chat:alex:c1", channel="chat", status=None, shipment=None, lines=None)
    with pytest.raises(pe.EventError):
        pe.validate(base)
    out = pe.validate({**base, "units": ["EX-1001:1", "0123456789abcdef0123456789abcdef"]})
    assert out["status"] == "RECEIVED"


def test_id_prefix_matches_channel():
    with pytest.raises(pe.EventError):
        pe.validate(ev(id="chat:alex-mailbox:msg-0001"))
    with pytest.raises(pe.EventError):
        pe.validate(ev(id="bad id"))


def test_order_requires_store_and_number():
    for key in ("store", "order_number"):
        for value in (None, ""):
            with pytest.raises(pe.EventError):
                pe.validate(ev(**{key: value}))
    with pytest.raises(pe.EventError):
        pe.validate(ev(store="™ ®"))
    with pytest.raises(pe.EventError):
        pe.validate(ev(kind="status", store=None))
    pe.validate(ev(kind="report", store=None, order_number=None, units=["EX-1001:1"], lines=None,
                   shipment=None))


def test_error_message_echoes_no_input():
    secret = "ZZ-SECRET-VALUE"
    for doc in (ev(status=secret), ev(order_number=secret + " x"), ev(**{secret: 1}),
                ev(detail="http://" + secret)):
        with pytest.raises(pe.EventError) as e:
            pe.validate(doc)
        assert secret not in code(e)
    with pytest.raises(pe.EventError) as e:
        pe.validate(ev(status=secret))
    assert code(e) == "bad_value: status"


def test_rejects_quote_in_order_number():
    with pytest.raises(pe.EventError):
        pe.validate(ev(order_number="EX'1:2"))
    with pytest.raises(pe.EventError):
        pe.validate(ev(order_number="EX 1"))


def test_rejects_future_at():
    with pytest.raises(pe.EventError):
        pe.validate(ev(at="2999-01-01T00:00:00"))
    with pytest.raises(pe.EventError):
        pe.validate(ev(ordered_on="2999-01-01"))
    with pytest.raises(pe.EventError):
        pe.validate(ev(at="not a time"))


def test_rejects_units_on_order_kind():
    with pytest.raises(pe.EventError):
        pe.validate(ev(units=["EX-1001:1"]))


def test_rejects_nested_unknown_key():
    for path, extra in (("lines", None), ("totals", None), ("shipment", None)):
        doc = ev()
        target = doc[path][0] if path == "lines" else doc[path]
        target["extra"] = 1
        with pytest.raises(pe.EventError):
            pe.validate(doc)
    doc = ev()
    doc["shipment"]["items"][0]["extra"] = 1
    with pytest.raises(pe.EventError):
        pe.validate(doc)


def test_text_is_cleaned_and_capped():
    out = pe.validate(ev(detail="a\x00b\x1bc" + "x" * 600, store="Example\x07 Store"))
    assert out["detail"].startswith("abc") and len(out["detail"]) == 500
    assert out["store"] == "Example Store"
    doc = ev()
    doc["lines"][0]["name"] = "n" * 300
    assert len(pe.validate(doc)["lines"][0]["name"]) == 200


def test_receipt_in_store_requires_lines():
    with pytest.raises(pe.EventError):
        pe.validate(ev(kind="receipt", in_store=True, lines=None))
    pe.validate(ev(kind="receipt", in_store=True))


def test_deep_nesting_is_event_error(tmp_path):
    path = tmp_path / "deep.json"
    path.write_text("[" * 100000)
    with pytest.raises(pe.EventError):
        pe.load_event(path)


def test_bad_bytes_and_json_are_event_errors(tmp_path):
    path = tmp_path / "bad.json"
    path.write_bytes(b"\xff\xfe\x00")
    with pytest.raises(pe.EventError):
        pe.load_event(path)
    path.write_text("{nope")
    with pytest.raises(pe.EventError):
        pe.load_event(path)
    path.write_text("[]")
    with pytest.raises(pe.EventError):
        pe.load_event(path)
    with pytest.raises(pe.EventError):
        pe.load_event(tmp_path / "missing.json")


def test_load_event_ok(tmp_path):
    path = tmp_path / "ok.json"
    path.write_text(json.dumps(EXAMPLE))
    assert pe.load_event(str(path))["order_number"] == "EX-1001"


def test_size_cap(tmp_path):
    path = tmp_path / "big.json"
    path.write_text(json.dumps(ev(detail="x" * (300 * 1024))))
    with pytest.raises(pe.EventError) as e:
        pe.load_event(path)
    assert code(e).startswith("too_large")


def test_normalize_name():
    assert pe.normalize_name("Widget™ - Blue, 1.75mm") == "widget blue 1 75mm"
    assert pe.normalize_name("EXAMPLE  Store®") == "example store"


def test_events_dir_env(monkeypatch, tmp_path):
    monkeypatch.setenv("CTA_PURCHASES_DIR", str(tmp_path / "ev"))
    assert pe.events_dir() == tmp_path / "ev"


def test_events_dir_config_and_default(monkeypatch, tmp_path):
    monkeypatch.delenv("CTA_PURCHASES_DIR", raising=False)
    cfg = tmp_path / "config.toml"
    cfg.write_text(f'[purchases]\ndir = "{tmp_path / "cfg"}"\n')
    monkeypatch.setenv("CTA_CONFIG", str(cfg))
    assert pe.events_dir() == tmp_path / "cfg"
    cfg.write_text('[purchases]\ndir = "relative/x"\n')
    assert str(pe.events_dir()).endswith(".local/share/cta/purchases/events")
    cfg.write_text('[purchases]\ndir = "/a/../b"\n')
    assert str(pe.events_dir()).endswith(".local/share/cta/purchases/events")


def photo(**changes):
    doc = {"schema": "cta.purchase.event", "version": 1, "id": "photo:alex:p1", "channel": "photo",
           "at": "2026-11-30T09:15:00", "kind": "confirm", "units": ["EX-1001:1"], "detail": "box of widgets"}
    doc.update(changes)
    return doc


def test_line_and_order_tags_accepted():
    doc = ev(tags=["personal"])
    doc["lines"][0]["tags"] = ["business", "business", "3d-printing"]
    out = pe.validate(doc)
    assert out["lines"][0]["tags"] == ["business", "3d-printing"]
    assert out["tags"] == ["personal"]
    assert pe.validate(ev())["tags"] is None


@pytest.mark.parametrize("bad", ["business", ["a"] * 9, ["Business"], ["-x"], ["a" * 33], 3])
def test_tags_shape_rejected(bad):
    with pytest.raises(pe.EventError, match=r"^bad_value: (tags|lines\[0\]\.tags)") as top:
        pe.validate(ev(tags=bad))
    doc = ev()
    doc["lines"][0]["tags"] = bad
    with pytest.raises(pe.EventError, match=r"^bad_value: (tags|lines\[0\]\.tags)") as line:
        pe.validate(doc)
    for exc in (top, line):
        assert "Business" not in code(exc) and "business" not in code(exc)


def test_unknown_tag_shape_ok():
    assert pe.validate(ev(tags=["office"]))["tags"] == ["office"]


def test_photo_allowed_kinds():
    assert pe.validate(photo())["channel"] == "photo"
    receipt = photo(kind="receipt", units=None, store="Example Store", order_number="EX-1", in_store=True,
                    lines=[{"name": "Widget", "qty": 1}])
    assert pe.validate(receipt)["kind"] == "receipt"
    for kind in ("order", "status", "report"):
        extra = {"units": ["EX-1001:1"]} if kind == "report" else {}
        with pytest.raises(pe.EventError, match="^not_allowed: channel"):
            pe.validate(photo(kind=kind, store="Example Store", order_number="EX-1", **extra))
    for in_store in (False, None):
        with pytest.raises(pe.EventError, match="^not_allowed: channel"):
            pe.validate(photo(kind="receipt", units=None, store="Example Store", order_number="EX-1",
                              in_store=in_store, lines=[{"name": "Widget", "qty": 1}]))


def test_photo_id_prefix():
    with pytest.raises(pe.EventError, match="^bad_value: id"):
        pe.validate(photo(id="chat:owner:1"))


def test_photo_text_rejects_image_names():
    with pytest.raises(pe.EventError, match="^image_ref_not_allowed: detail"):
        pe.validate(photo(detail="see IMG_0001.HEIC"))
    receipt = photo(kind="receipt", units=None, store="Example Store", order_number="EX-1", in_store=True,
                    lines=[{"name": "photo.jpg", "qty": 1}])
    with pytest.raises(pe.EventError, match=r"^image_ref_not_allowed: lines\[0\]\.name"):
        pe.validate(receipt)
    receipt["lines"][0]["name"] = "PNG adapter"
    assert pe.validate(receipt)
    assert pe.validate(photo(id="chat:alex:p1", channel="chat", detail="IMG_0001.HEIC"))


def test_configured_tags_default_and_warnings(tmp_path, monkeypatch):
    assert pe.configured_tags() == (list(pe.DEFAULT_TAGS), [])
    cfg = tmp_path / "cfg.toml"
    monkeypatch.setenv("CTA_CONFIG", str(cfg))
    cfg.write_text('[purchases]\ntags = ["business", "Bad Tag", "x"]\n')
    tags, warnings = pe.configured_tags()
    assert tags == ["business", "x"] and len(warnings) == 1 and "Bad Tag" not in warnings[0]
    cfg.write_text('[purchases]\ntags = "business"\n')
    tags, warnings = pe.configured_tags()
    assert tags == list(pe.DEFAULT_TAGS) and len(warnings) == 1
    cfg.write_text("[purchases]\ntags = [" + ", ".join(f'"t{i}"' for i in range(20)) + "]\n")
    assert pe.configured_tags()[0] == [f"t{i}" for i in range(16)]


def test_photos_dir_is_sibling(tmp_path, monkeypatch):
    monkeypatch.setenv("CTA_PURCHASES_DIR", str(tmp_path / "purchases-events"))
    assert pe.photos_dir() == (tmp_path / "photos").resolve()
    monkeypatch.setenv("CTA_PURCHASES_DIR", str(tmp_path / "x" / ".." / "events"))
    assert pe.photos_dir() == (tmp_path / "photos").resolve()
