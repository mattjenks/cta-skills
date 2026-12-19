import os
from datetime import datetime, timedelta, timezone

import pytest

import fab_db
import fab_meshy
from fab_db import FabError

T0 = datetime(2026, 12, 9, 12, 0, 0, tzinfo=timezone.utc)
D = "2026-01-01-demo"
IMG = {"ai_model": "nano-banana-2", "prompt": "a small teapot"}
MESH = {"image_url": "https://example.com/a.png", "ai_model": "latest"}


def mins(n):
    return T0 + timedelta(minutes=n)


@pytest.fixture
def conn():
    c = fab_db.connect()
    fab_db.write(c, "design", "insert", {"design_id": D, "title": "Demo", "kind": "toy"})
    fab_db.write(c, "design", "insert", {"design_id": "2026-01-02-other", "title": "Other", "kind": "toy"})
    c.commit()
    return c


def approved(conn, tool="meshy_image_to_3d", params=None, session="s1"):
    params = MESH if params is None else params
    q = fab_meshy.quote(conn, D, tool, params, now=T0)
    fab_meshy.approve(conn, q["quote"], session, T0)
    return q


def reg_asset(conn, rel, design_id=D, kind="reference"):
    path = fab_db.workspace().resolve() / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")
    fab_db.write(conn, "asset", "insert", {"design_id": design_id, "kind": kind, "path": rel})
    conn.commit()
    return str(path)


# ---------------------------------------------------------------- migration

def test_migration_creates_tables(conn):
    cols = lambda t: [r[0] for r in conn.execute("SELECT name FROM pragma_table_info(?)", (t,))]
    assert cols("generation") == ["id", "design_id", "tool", "params_json", "params_hash", "credits", "status",
                                  "task_id", "source_url", "asset_id", "quoted_at", "approved_at", "spent_at",
                                  "finished_at", "budget_id", "session_id"]
    assert cols("generation_budget") == ["id", "design_id", "credits", "credits_left", "status", "requested_at",
                                         "approved_at", "session_id"]
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 10
    assert "generation" not in fab_db.TABLES and "generation_budget" not in fab_db.TABLES


# ---------------------------------------------------------------- canonical and hash

def test_canonical_is_order_independent():
    assert fab_meshy.canonical({"b": 1, "a": "é"}) == '{"a":"é","b":1}'
    assert fab_meshy.params_hash({"b": 1, "a": 2}) == fab_meshy.params_hash({"a": 2, "b": 1})
    assert fab_meshy.params_hash({"a": 1}) != fab_meshy.params_hash({"a": 2})


# ---------------------------------------------------------------- price

def test_price_table():
    p = fab_meshy.price
    t2i = {"nano-banana": 3, "nano-banana-2": 6, "nano-banana-2-lite": 3, "nano-banana-2-1": 4,
           "nano-banana-pro": 9, "gpt-image-2": 9}
    for model, credits in t2i.items():
        assert p("meshy_text_to_image", {"ai_model": model, "prompt": "x"}) == credits
    for model, credits in t2i.items():
        want = 12 if model == "gpt-image-2" else credits
        assert p("meshy_image_to_image", {"ai_model": model, "prompt": "x"}) == want
    for model in ("gpt-image-2-5-flare", "gpt-image-2-5-sunburst"):
        assert p("meshy_image_to_image", {"ai_model": model, "prompt": "x"}) == 12
    assert p("meshy_text_to_3d", {"prompt": "x", "ai_model": "latest"}) == 20
    assert p("meshy_text_to_3d", {"prompt": "x", "ai_model": "meshy-6-lite"}) == 5
    assert p("meshy_text_to_3d", {"prompt": "x", "ai_model": "latest", "geometry_resolution": "2k"}) == 25
    for tool, img in (("meshy_image_to_3d", {"image_url": "https://e.com/a.png"}),
                      ("meshy_multi_image_to_3d", {"image_urls": ["https://e.com/a.png"]})):
        assert p(tool, {**img, "ai_model": "latest"}) == 30
        assert p(tool, {**img, "ai_model": "latest", "should_texture": False}) == 20
        assert p(tool, {**img, "ai_model": "latest", "texture_resolution": "8k"}) == 35
        assert p(tool, {**img, "ai_model": "latest", "geometry_resolution": "4k"}) == 35
        assert p(tool, {**img, "ai_model": "meshy-6-lite"}) == 15


def test_price_refuses_unpriced():
    with pytest.raises(FabError):
        fab_meshy.price("meshy_rig", {})
    with pytest.raises(FabError):
        fab_meshy.price("meshy_text_to_3d", {"prompt": "x", "ai_model": "meshy-7"})
    with pytest.raises(FabError):
        fab_meshy.price("meshy_text_to_3d", {"prompt": "x", "model_type": "smart-topology"})
    with pytest.raises(FabError):
        fab_meshy.price("meshy_text_to_3d", {"prompt": "x", "foo": 1})
    with pytest.raises(FabError):
        fab_meshy.price("meshy_text_to_image", {"prompt": "x"})
    with pytest.raises(FabError):
        fab_meshy.price("meshy_image_to_3d", {"image_url": "https://e.com/a.png", "ultra_mode": True})


# ---------------------------------------------------------------- check_params

def test_paths_confined(conn, tmp_path):
    good = reg_asset(conn, "concepts/ref.jpg")
    ok = {"ai_model": "nano-banana", "prompt": "x", "reference_file_paths": [good]}
    fab_meshy.check_params(conn, D, "meshy_image_to_image", ok)
    ws = fab_db.workspace().resolve()

    outside = tmp_path / "outside.jpg"
    outside.write_bytes(b"x")
    link = ws / "link.jpg"
    link.symlink_to(outside)
    unregistered = ws / "loose.jpg"
    unregistered.write_bytes(b"x")
    gif = reg_asset(conn, "concepts/a.gif")
    other = reg_asset(conn, "concepts/other.jpg", design_id="2026-01-02-other")
    real_dir = ws / "realdir"
    real_dir.mkdir()
    dir_link = ws / "dirlink"
    dir_link.symlink_to(real_dir)
    (real_dir / "x.jpg").write_bytes(b"x")
    fab_db.write(conn, "asset", "insert", {"design_id": D, "kind": "reference", "path": "dirlink/x.jpg"})
    conn.commit()

    for bad in (str(outside), str(link), str(unregistered), gif, "concepts/ref.jpg", other,
                str(ws / "dirlink" / "x.jpg"), str(ws / "concepts" / ".." / "concepts" / "ref.jpg")):
        with pytest.raises(FabError):
            fab_meshy.check_params(conn, D, "meshy_image_to_image",
                                   {"ai_model": "nano-banana", "prompt": "x", "reference_file_paths": [bad]})
    with pytest.raises(FabError):
        fab_meshy.check_params(conn, D, "meshy_image_to_3d", {"file_path": str(outside)})
    with pytest.raises(FabError):
        fab_meshy.check_params(conn, D, "meshy_multi_image_to_3d", {"file_paths": [good, str(outside)]})
    fab_meshy.check_params(conn, D, "meshy_image_to_3d", {"file_path": good})
    fab_meshy.check_params(conn, D, "meshy_multi_image_to_3d", {"file_paths": [good]})
    fab_meshy.check_local_paths(conn, D, {"file_path": good})
    with pytest.raises(FabError):
        fab_meshy.check_local_paths(conn, D, {"file_path": str(outside)})


def test_urls_https_only(conn):
    cases = [("meshy_image_to_3d", "image_url", None), ("meshy_image_to_image", "reference_image_urls", list),
             ("meshy_image_to_3d", "texture_image_url", None), ("meshy_multi_image_to_3d", "texture_image_urls", list),
             ("meshy_multi_image_to_3d", "image_urls", list)]
    for tool, key, shape in cases:
        base = {"ai_model": "nano-banana", "prompt": "x"} if tool == "meshy_image_to_image" else {}
        for bad in ("http://e.com/a.png", "file:///etc/passwd", "data:image/png;base64,AAAA"):
            val = [bad] if shape else bad
            with pytest.raises(FabError):
                fab_meshy.check_params(conn, D, tool, {**base, key: val})
    fab_meshy.check_params(conn, D, "meshy_image_to_3d", {"image_url": "https://e.com/a.png"})
    fab_meshy.check_params(conn, D, "meshy_image_to_image",
                           {"ai_model": "nano-banana", "prompt": "x", "reference_image_urls": ["https://e.com/a.png"]})


def test_input_task_id_must_be_ledgered(conn):
    tid = "0190abcd-1234-aaaa"
    params = {"ai_model": "nano-banana", "prompt": "x", "input_task_id": tid}
    with pytest.raises(FabError):
        fab_meshy.check_params(conn, D, "meshy_image_to_image", params)
    q = approved(conn, "meshy_text_to_image", IMG)
    fab_meshy.consume(conn, "meshy_text_to_image", IMG, "s1", lambda r: None, mins(1))
    fab_meshy.update(conn, int(q["quote"][1:]), task_id=tid)
    with pytest.raises(FabError):  # spent, not succeeded
        fab_meshy.check_params(conn, D, "meshy_image_to_image", params)
    fab_meshy.update(conn, int(q["quote"][1:]), status="succeeded")
    fab_meshy.check_params(conn, D, "meshy_image_to_image", params)
    with pytest.raises(FabError):  # same task, other design
        fab_meshy.check_params(conn, "2026-01-02-other", "meshy_image_to_image", params)


def test_prompt_limit(conn):
    fab_meshy.check_params(conn, D, "meshy_text_to_image", {**IMG, "prompt": "x" * 800})
    with pytest.raises(FabError):
        fab_meshy.check_params(conn, D, "meshy_text_to_image", {**IMG, "prompt": "x" * 801})


def test_check_params_defaults_3d_model(conn):
    out = fab_meshy.check_params(conn, D, "meshy_text_to_3d", {"prompt": "a teapot"})
    assert out == {"prompt": "a teapot", "ai_model": "latest"}
    with pytest.raises(FabError):
        fab_meshy.check_params(conn, D, "meshy_rig", {})
    with pytest.raises(FabError):
        fab_meshy.check_params(conn, D, "meshy_text_to_3d", {"prompt": "x", "ai_model": "meshy-7"})


# ---------------------------------------------------------------- quote, approve, consume

def test_quote_then_approve_then_consume(conn):
    q = fab_meshy.quote(conn, D, "meshy_image_to_3d", MESH)
    assert q["quote"] == "q1" and q["status"] == "quoted" and q["credits"] == 30
    assert q["canonical"] == fab_meshy.canonical(MESH) and q["budget_left"] is None
    assert fab_meshy.approve(conn, "q1", "s1", mins(0)) == {"ref": "q1", "result": "approved"}
    assert fab_meshy.approve(conn, "q1", "s1", mins(0))["result"] == "not pending"
    assert fab_meshy.approve(conn, "q99", "s1", mins(0))["result"] == "not found"

    with pytest.raises(FabError):
        fab_meshy.consume(conn, "meshy_image_to_3d", MESH, "s2", lambda r: None, mins(1))
    with pytest.raises(FabError, match="refused here") as exc:
        fab_meshy.consume(conn, "meshy_image_to_3d", MESH, "s1", lambda r: "refused here", mins(1))
    assert "refused here" in str(exc.value)
    assert conn.execute("SELECT status FROM generation WHERE id=1").fetchone()[0] == "approved"

    row = fab_meshy.consume(conn, "meshy_image_to_3d", MESH, "s1", lambda r: None, mins(1))
    assert row["status"] == "spent" and row["id"] == 1 and row["design_id"] == D and row["spent_at"]
    with pytest.raises(FabError, match="no approved quote"):
        fab_meshy.consume(conn, "meshy_image_to_3d", MESH, "s1", lambda r: None, mins(1))


def test_consume_mismatch_message(conn):
    approved(conn)
    with pytest.raises(FabError, match="parameters differ"):
        fab_meshy.consume(conn, "meshy_image_to_3d", {**MESH, "enable_pbr": True}, "s1", lambda r: None, mins(1))
    assert conn.execute("SELECT status FROM generation WHERE id=1").fetchone()[0] == "approved"


def test_null_session_never_matches(conn):
    fab_meshy.quote(conn, D, "meshy_image_to_3d", MESH)
    conn.execute("UPDATE generation SET status='approved', approved_at=?, session_id=NULL",
                 (fab_meshy._iso(T0),))
    conn.commit()
    for session in ("s1", "", None):
        with pytest.raises(FabError):
            fab_meshy.consume(conn, "meshy_image_to_3d", MESH, session, lambda r: None, mins(1))
    # budget with NULL session: the drawn quote carries no session either
    fab_meshy.request_budget(conn, D, 10)
    conn.execute("UPDATE generation_budget SET status='approved', approved_at=?, credits_left=10, session_id=NULL",
                 (fab_meshy._iso(T0),))
    conn.commit()
    with pytest.raises(FabError, match="no approving session"):
        fab_meshy.quote(conn, D, "meshy_text_to_image", IMG, budget_id=1, now=mins(1))


def test_two_identical_quotes_consume_oldest_first(conn):
    approved(conn)
    approved(conn)
    first = fab_meshy.consume(conn, "meshy_image_to_3d", MESH, "s1", lambda r: None, mins(1))
    second = fab_meshy.consume(conn, "meshy_image_to_3d", MESH, "s1", lambda r: None, mins(1))
    assert (first["id"], second["id"]) == (1, 2)
    with pytest.raises(FabError, match="no approved quote"):
        fab_meshy.consume(conn, "meshy_image_to_3d", MESH, "s1", lambda r: None, mins(1))


def test_expiry(conn):
    approved(conn)
    with pytest.raises(FabError, match="expired"):
        fab_meshy.consume(conn, "meshy_image_to_3d", MESH, "s1", lambda r: None, mins(61))
    assert conn.execute("SELECT status FROM generation WHERE id=1").fetchone()[0] == "expired"
    approved(conn)  # q2: just inside the window
    assert fab_meshy.consume(conn, "meshy_image_to_3d", MESH, "s1", lambda r: None, mins(60))["id"] == 2

    q = fab_meshy.quote(conn, D, "meshy_image_to_3d", MESH, now=T0)  # q3
    assert fab_meshy.approve(conn, q["quote"], "s1", T0 + timedelta(hours=25))["result"] == "expired"
    assert conn.execute("SELECT status FROM generation WHERE id=3").fetchone()[0] == "expired"

    fab_meshy.request_budget(conn, D, 10, now=T0)
    assert fab_meshy.approve(conn, "b1", "s1", T0 + timedelta(hours=25))["result"] == "expired"


def test_budget_flow(conn):
    b = fab_meshy.request_budget(conn, D, 10)
    assert b == {"budget": "b1", "credits": 10, "status": "requested"}
    with pytest.raises(FabError):
        fab_meshy.quote(conn, D, "meshy_text_to_image", IMG, budget_id=1)
    assert fab_meshy.approve(conn, "b1", "s1", T0)["result"] == "approved"

    q = fab_meshy.quote(conn, D, "meshy_text_to_image", IMG, budget_id=1, now=mins(1))
    assert q["status"] == "approved" and q["budget_left"] == 4 and q["credits"] == 6
    row = conn.execute("SELECT budget_id, session_id, approved_at FROM generation WHERE id=1").fetchone()
    assert (row["budget_id"], row["session_id"]) == (1, "s1") and row["approved_at"]
    with pytest.raises(FabError, match="over budget"):
        fab_meshy.quote(conn, D, "meshy_text_to_image", IMG, budget_id=1, now=mins(2))
    with pytest.raises(FabError, match="meshes need their own approval"):
        fab_meshy.quote(conn, D, "meshy_image_to_3d", MESH, budget_id=1, now=mins(2))
    assert conn.execute("SELECT credits_left FROM generation_budget").fetchone()[0] == 4
    assert fab_meshy.consume(conn, "meshy_text_to_image", IMG, "s1", lambda r: None, mins(3))["id"] == 1

    other = fab_meshy.request_budget(conn, "2026-01-02-other", 10)
    fab_meshy.approve(conn, other["budget"], "s1", T0)
    with pytest.raises(FabError):
        fab_meshy.quote(conn, D, "meshy_text_to_image", IMG, budget_id=2, now=mins(2))
    with pytest.raises(FabError, match="expired"):
        fab_meshy.quote(conn, D, "meshy_text_to_image", IMG, budget_id=1, now=mins(61))
    assert conn.execute("SELECT status FROM generation_budget WHERE id=1").fetchone()[0] == "expired"


def test_close_budget(conn):
    fab_meshy.request_budget(conn, D, 20)
    fab_meshy.approve(conn, "b1", "s1", T0)
    fab_meshy.quote(conn, D, "meshy_text_to_image", IMG, budget_id=1, now=mins(1))
    out = fab_meshy.close_budget(conn, 1)
    assert out["status"] == "closed"
    assert conn.execute("SELECT status FROM generation WHERE id=1").fetchone()[0] == "expired"
    with pytest.raises(FabError):
        fab_meshy.quote(conn, D, "meshy_text_to_image", IMG, budget_id=1, now=mins(2))
    with pytest.raises(FabError):
        fab_meshy.close_budget(conn, 99)


def test_quote_refuses_unknown_design_and_tool(conn):
    with pytest.raises(FabError):
        fab_meshy.quote(conn, "2026-01-03-nope", "meshy_image_to_3d", MESH)
    with pytest.raises(FabError):
        fab_meshy.quote(conn, D, "meshy_rig", {})
    with pytest.raises(FabError):
        fab_meshy.request_budget(conn, D, 0)


# ---------------------------------------------------------------- update, record_task, listing

def test_update_cannot_approve(conn):
    approved(conn)
    with pytest.raises(FabError):
        fab_meshy.update(conn, 1, status="approved")
    with pytest.raises(FabError):
        fab_meshy.update(conn, 1, status="spent")
    with pytest.raises(FabError):  # approved, not yet spent
        fab_meshy.update(conn, 1, status="succeeded")
    fab_meshy.consume(conn, "meshy_image_to_3d", MESH, "s1", lambda r: None, mins(1))
    for bad in ("short", "has space!!", "x" * 65, "a;b-12345678"):
        with pytest.raises(FabError):
            fab_meshy.update(conn, 1, task_id=bad)
    assert fab_meshy.update(conn, 1, task_id="0190abcd-1234")["task_id"] == "0190abcd-1234"
    with pytest.raises(FabError):
        fab_meshy.update(conn, 1, task_id="0190abcd-9999")  # only when NULL
    assert fab_meshy.update(conn, 1, status="succeeded")["status"] == "succeeded"
    for flip in ("failed", "succeeded"):  # a finished quote cannot flip
        with pytest.raises(FabError):
            fab_meshy.update(conn, 1, status=flip)
    assert fab_meshy.show(conn, 1)["status"] == "succeeded"
    with pytest.raises(FabError):
        fab_meshy.update(conn, 99, status="failed")


def test_update_asset_must_belong_to_design(conn):
    approved(conn)
    fab_meshy.consume(conn, "meshy_image_to_3d", MESH, "s1", lambda r: None, mins(1))
    reg_asset(conn, "concepts/a.jpg")
    reg_asset(conn, "concepts/b.jpg", design_id="2026-01-02-other")
    aid = conn.execute("SELECT id FROM asset WHERE path='concepts/a.jpg'").fetchone()[0]
    bid = conn.execute("SELECT id FROM asset WHERE path='concepts/b.jpg'").fetchone()[0]
    with pytest.raises(FabError):
        fab_meshy.update(conn, 1, asset_id=bid)
    with pytest.raises(FabError):
        fab_meshy.update(conn, 1, asset_id=9999)
    assert fab_meshy.update(conn, 1, asset_id=aid)["asset_id"] == aid


def test_record_task(conn):
    approved(conn)
    assert fab_meshy.record_task(conn, "meshy_image_to_3d", MESH, "0190abcd-1234") is None  # nothing spent yet
    fab_meshy.consume(conn, "meshy_image_to_3d", MESH, "s1", lambda r: None, mins(1))
    assert fab_meshy.record_task(conn, "meshy_image_to_3d", MESH, "0190abcd-1234") == 1
    assert conn.execute("SELECT task_id FROM generation WHERE id=1").fetchone()[0] == "0190abcd-1234"
    assert fab_meshy.record_task(conn, "meshy_image_to_3d", MESH, "0190abcd-5678") is None


def test_list_show_parse_ref(conn):
    approved(conn)
    assert [r["id"] for r in fab_meshy.list_rows(conn, D)] == [1]
    assert fab_meshy.list_rows(conn, "2026-01-02-other") == []
    assert fab_meshy.show(conn, 1)["tool"] == "meshy_image_to_3d"
    with pytest.raises(FabError):
        fab_meshy.show(conn, 5)
    assert fab_meshy.parse_ref("q12") == ("q", 12) and fab_meshy.parse_ref("b3") == ("b", 3)
    for bad in ("12", "x1", "q", "q1a", "Q1", ""):
        with pytest.raises(FabError):
            fab_meshy.parse_ref(bad)


def test_spend_sums(conn):
    for _ in range(3):
        approved(conn)
    approved(conn, "meshy_text_to_image", IMG)
    for _ in range(3):
        fab_meshy.consume(conn, "meshy_image_to_3d", MESH, "s1", lambda r: None, mins(1))
    fab_meshy.update(conn, 2, status="succeeded")
    fab_meshy.update(conn, 3, status="failed")
    fab_meshy.quote(conn, D, "meshy_image_to_3d", MESH)  # quoted only: not spend
    out = fab_meshy.spend(conn, D)
    assert out["design_id"] == D and out["credits_spent"] == 90 and out["quotes"] == 5
    assert out["by_status"] == {"spent": 30, "succeeded": 30, "failed": 30}
    assert fab_meshy.spend(conn, "2026-01-02-other")["credits_spent"] == 0


def test_tool_sets():
    assert fab_meshy.IMAGE_TOOLS < fab_meshy.GENERATION_TOOLS
    assert len(fab_meshy.GENERATION_TOOLS) == 5
    assert not fab_meshy.GENERATION_TOOLS & fab_meshy.FREE_TOOLS
    assert "meshy_download_model" in fab_meshy.FREE_TOOLS


# ---------------------------------------------------------------- fix round 1

IMG3D = (("meshy_image_to_3d", {"image_url": "https://e.com/a.png"}),
         ("meshy_multi_image_to_3d", {"image_urls": ["https://e.com/a.png"]}))


def test_texture_resolution_prices():
    for tool, img in IMG3D:
        for res, want in (("2k", 30), ("4k", 30), ("8k", 35)):
            assert fab_meshy.price(tool, {**img, "ai_model": "latest", "texture_resolution": res}) == want
    with pytest.raises(FabError):
        fab_meshy.price("meshy_image_to_3d", {"image_url": "https://e.com/a.png", "texture_resolution": "16k"})


def test_meshy_6_and_7_1_priced_like_latest():
    for model in ("meshy-6", "meshy-7.1"):
        assert fab_meshy.price("meshy_text_to_3d", {"prompt": "x", "ai_model": model}) == 20
        assert fab_meshy.price("meshy_text_to_3d", {"prompt": "x", "ai_model": model,
                                                    "geometry_resolution": "2k"}) == 25
        for tool, img in IMG3D:
            p = {**img, "ai_model": model}
            assert fab_meshy.price(tool, p) == 30
            assert fab_meshy.price(tool, {**p, "should_texture": False}) == 20
            assert fab_meshy.price(tool, {**p, "texture_resolution": "8k"}) == 35
            assert fab_meshy.price(tool, {**p, "geometry_resolution": "4k"}) == 35
    for model in ("meshy-7", "meshy-t2", "meshy-t2.5"):
        with pytest.raises(FabError):
            fab_meshy.price("meshy_text_to_3d", {"prompt": "x", "ai_model": model})
    with pytest.raises(FabError):
        fab_meshy.price("meshy_image_to_3d", {"image_url": "https://e.com/a.png", "ai_model": "meshy-t2.5"})


def test_gpt_image_2_5_text_to_image_is_9():
    for model in ("gpt-image-2-5-flare", "gpt-image-2-5-sunburst"):
        assert fab_meshy.price("meshy_text_to_image", {"ai_model": model, "prompt": "x"}) == 9


def test_texture_model_does_not_change_price():
    for tool, img in IMG3D:
        base = fab_meshy.price(tool, {**img, "ai_model": "latest"})
        for tm in ("meshy-6-lite", "meshy-7", "meshy-n1"):
            if tool == "meshy_multi_image_to_3d" and tm == "meshy-6-lite":
                with pytest.raises(FabError):  # the server has no lite texture model for multi-image
                    fab_meshy.price(tool, {**img, "ai_model": "latest", "texture_model": tm})
                continue
            assert fab_meshy.price(tool, {**img, "ai_model": "latest", "texture_model": tm}) == base
    with pytest.raises(FabError):
        fab_meshy.price("meshy_image_to_3d", {"image_url": "https://e.com/a.png", "texture_model": "bogus"})
