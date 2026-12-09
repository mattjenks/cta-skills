#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""Meshy generation ledger: pricing, quotes, approvals and the one-call-per-quote spend. Standard library only.

A quote records the exact tool, the exact parameters (canonical JSON, hashed) and the credits it will cost.
Approval comes from the approve hook (never from a CLI command); `consume` turns one approved quote into one
call. The API key is never read or stored here.

Exit codes for callers: FabError is bad input (2); FabDbError is a database or tool failure (1).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

import fab_db
from fab_db import FabError

GENERATION_TOOLS = frozenset({"meshy_text_to_image", "meshy_image_to_image", "meshy_text_to_3d",
                              "meshy_image_to_3d", "meshy_multi_image_to_3d"})
IMAGE_TOOLS = frozenset({"meshy_text_to_image", "meshy_image_to_image"})
FREE_TOOLS = frozenset({"meshy_check_balance", "meshy_list_usage", "meshy_get_task_status", "meshy_list_tasks",
                        "meshy_list_models", "meshy_list_animations", "meshy_download_model",
                        "meshy_analyze_printability", "meshy_cancel_task"})

APPROVED_TTL = timedelta(minutes=60)   # an approved quote or budget
UNAPPROVED_TTL = timedelta(hours=24)   # a quote or budget request nobody approved
PROMPT_MAX = 800
TASK_ID_RE = re.compile(r"^[A-Za-z0-9-]{8,64}$")
REF_RE = re.compile(r"^([qb])([0-9]+)$")
IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp"})
SPEND_STATUSES = ("spent", "succeeded", "failed")

# ---------------------------------------------------------------- allowed parameters
# Per-tool keys from the @meshy-ai/meshy-mcp-server 0.6.13 schemas.

_IMAGE_COMMON = ("ai_model", "prompt", "generate_multi_view", "aspect_ratio", "remove_background", "response_format")
_COMMON_3D = ("ai_model", "geometry_resolution", "model_type", "pose_mode", "texture_model", "enable_pbr",
              "topology", "target_polycount", "decimation_mode", "should_remesh", "should_texture",
              "texture_prompt", "texture_resolution", "image_enhancement", "remove_lighting",
              "save_pre_remeshed_model", "target_formats", "alpha_thumbnail", "multi_view_thumbnails",
              "auto_size", "origin_at", "response_format")
ALLOWED_KEYS: dict[str, frozenset[str]] = {
    "meshy_text_to_image": frozenset(_IMAGE_COMMON + ("pose_mode",)),
    "meshy_image_to_image": frozenset(_IMAGE_COMMON + ("input_task_id", "reference_image_urls",
                                                       "reference_file_paths")),
    "meshy_text_to_3d": frozenset({"prompt", "ai_model", "model_type", "geometry_resolution", "topology",
                                   "target_polycount", "decimation_mode", "should_remesh", "pose_mode",
                                   "target_formats", "alpha_thumbnail", "auto_size", "origin_at",
                                   "response_format"}),
    "meshy_image_to_3d": frozenset(_COMMON_3D + ("image_url", "file_path", "input_task_id",
                                                 "texture_image_url")),
    "meshy_multi_image_to_3d": frozenset(_COMMON_3D + ("image_urls", "file_paths", "input_task_id",
                                                       "texture_image_urls")),
}
DEPRECATED_KEYS = frozenset({"ultra_mode", "hd_texture", "symmetry_mode"})
URL_KEYS = ("image_url", "reference_image_urls", "texture_image_url", "texture_image_urls", "image_urls")
PATH_KEYS = ("reference_file_paths", "file_path", "file_paths")

# ---------------------------------------------------------------- pricing
# Source: Meshy API pricing page and @meshy-ai/meshy-mcp-server 0.6.13 tool descriptions, read 2026-12-09.
# Anything not in these tables is unpriced and refused.

_TEXT_TO_IMAGE = {"nano-banana": 3, "nano-banana-2": 6, "nano-banana-2-lite": 3, "nano-banana-2-1": 4,
                  "nano-banana-pro": 9, "gpt-image-2": 9, "gpt-image-2-5-flare": 9, "gpt-image-2-5-sunburst": 9}
_IMAGE_TO_IMAGE = {**_TEXT_TO_IMAGE, "gpt-image-2": 12, "gpt-image-2-5-flare": 12, "gpt-image-2-5-sunburst": 12}
_TEXT_TO_3D = {"latest": 20, "meshy-7.1": 20, "meshy-6": 20, "meshy-6-lite": 5}
_IMAGE_TO_3D_TEXTURED = {"latest": 30, "meshy-7.1": 30, "meshy-6": 30, "meshy-6-lite": 15}
_IMAGE_TO_3D_PLAIN = {"latest": 20, "meshy-7.1": 20, "meshy-6": 20, "meshy-6-lite": 5}
_GEOMETRY_EXTRA = {None: 0, "standard": 0, "2k": 5, "4k": 5}
_TEXTURE_EXTRA = {None: 0, "2k": 0, "4k": 0, "8k": 5}
# Texture model is the same price whichever; the allowed values differ per tool.
_TEXTURE_MODELS = {"meshy_image_to_3d": frozenset({"meshy-7", "meshy-n1", "meshy-6-lite"}),
                   "meshy_multi_image_to_3d": frozenset({"meshy-7", "meshy-n1"})}


# ---------------------------------------------------------------- small helpers

def canonical(params: dict) -> str:
    return json.dumps(params, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def params_hash(params: dict) -> str:
    return hashlib.sha256(canonical(params).encode("utf-8")).hexdigest()


def _utc(now: datetime | None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    return now.replace(tzinfo=timezone.utc) if now.tzinfo is None else now.astimezone(timezone.utc)


def _iso(dt: datetime) -> str:
    return _utc(dt).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(text: str) -> datetime:
    return _utc(datetime.fromisoformat(text))


def parse_ref(ref: str) -> tuple[str, int]:
    m = REF_RE.match(ref) if isinstance(ref, str) else None
    if not m:
        raise FabError(f"bad reference {ref!r}: expected q<id> or b<id>")
    return m.group(1), int(m.group(2))


@contextmanager
def _immediate(conn: sqlite3.Connection):
    """One write transaction that takes the write lock up front."""
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def _row(conn, row_id: int) -> dict | None:
    r = conn.execute("SELECT * FROM generation WHERE id=?", (row_id,)).fetchone()
    return dict(r) if r else None


def _budget_row(conn, budget_id: int) -> dict | None:
    r = conn.execute("SELECT * FROM generation_budget WHERE id=?", (budget_id,)).fetchone()
    return dict(r) if r else None


def _require_design(conn, design_id: str) -> None:
    if not conn.execute("SELECT 1 FROM design WHERE design_id=?", (design_id,)).fetchone():
        raise FabError(f"unknown design: {design_id}")


# ---------------------------------------------------------------- pricing and checks

def _validate_keys(tool: str, params: dict) -> None:
    if tool not in GENERATION_TOOLS:
        raise FabError(f"{tool} cannot be quoted: only the five generation tools are priced")
    if not isinstance(params, dict):
        raise FabError("params must be an object")
    allowed = ALLOWED_KEYS[tool]
    for key in params:
        if key in DEPRECATED_KEYS:
            raise FabError(f"{key} is deprecated and refused")
        if key not in allowed:
            raise FabError(f"{tool}: unknown parameter {key!r}")


def _lookup(table: dict, key, what: str) -> int:
    try:
        return table[key]
    except (KeyError, TypeError):
        raise FabError(f"unpriced {what}: {key!r}") from None


def price(tool: str, params: dict) -> int:
    _validate_keys(tool, params)
    if tool in IMAGE_TOOLS:
        table = _TEXT_TO_IMAGE if tool == "meshy_text_to_image" else _IMAGE_TO_IMAGE
        return _lookup(table, params.get("ai_model"), "ai_model")
    if params.get("model_type") not in (None, "standard"):
        raise FabError(f"unpriced model_type: {params['model_type']!r}")
    if "texture_model" in params and not (isinstance(params["texture_model"], str)
                                          and params["texture_model"] in _TEXTURE_MODELS.get(tool, ())):
        raise FabError(f"unpriced texture_model: {params['texture_model']!r}")
    model = params.get("ai_model", "latest")
    extra = _lookup(_GEOMETRY_EXTRA, params.get("geometry_resolution"), "geometry_resolution")
    if tool == "meshy_text_to_3d":
        return _lookup(_TEXT_TO_3D, model, "ai_model") + extra
    texture = params.get("should_texture", True)
    if not isinstance(texture, bool):
        raise FabError("should_texture must be true or false")
    if not texture:
        return _lookup(_IMAGE_TO_3D_PLAIN, model, "ai_model") + extra
    return (_lookup(_IMAGE_TO_3D_TEXTURED, model, "ai_model") + extra
            + _lookup(_TEXTURE_EXTRA, params.get("texture_resolution"), "texture_resolution"))


def _as_list(value, key: str) -> list:
    items = value if isinstance(value, list) else [value]
    if not items:
        raise FabError(f"{key} is empty")
    return items


def check_local_paths(conn, design_id: str, params: dict) -> None:
    """Every local file named in `params` must be a real, absolute, registered image of this design."""
    root = fab_db.workspace().resolve()
    registered = None
    for key in PATH_KEYS:
        if key not in params:
            continue
        for item in _as_list(params[key], key):
            if not isinstance(item, str) or not item:
                raise FabError(f"{key}: each path must be a string")
            if not os.path.isabs(item):
                raise FabError(f"{key}: {item!r} must be an absolute path")
            if os.path.realpath(item) != item:
                raise FabError(f"{key}: {item!r} must be a real path with no symlink or '..'")
            path = Path(item)
            if path != root and not path.is_relative_to(root):
                raise FabError(f"{key}: {item!r} is outside the workspace")
            if path.suffix.lower() not in IMAGE_EXTS:
                raise FabError(f"{key}: {item!r} must be .png, .jpg, .jpeg or .webp")
            if not path.is_file():
                raise FabError(f"{key}: {item!r} is not a file")
            if registered is None:
                registered = {(root / r["path"]).resolve()
                              for r in conn.execute("SELECT path FROM asset WHERE design_id=?", (design_id,))}
            if path.resolve() not in registered:
                raise FabError(f"{key}: {item!r} is not a registered asset of {design_id}; capture it first")


def check_params(conn, design_id: str, tool: str, params: dict) -> dict:
    """Validate `params` for a quote and return them with the 3D `ai_model` defaulted."""
    _validate_keys(tool, params)
    out = dict(params)
    if tool not in IMAGE_TOOLS and "ai_model" not in out:
        out["ai_model"] = "latest"
    price(tool, out)
    for key in ("prompt", "texture_prompt"):
        if key in out:
            if not isinstance(out[key], str):
                raise FabError(f"{key} must be a string")
            if len(out[key]) > PROMPT_MAX:
                raise FabError(f"{key} is over {PROMPT_MAX} characters")
    for key in URL_KEYS:
        if key in out:
            for url in _as_list(out[key], key):
                if not isinstance(url, str) or not url.startswith("https://"):
                    raise FabError(f"{key}: only https URLs are allowed")
    if "input_task_id" in out:
        tid = out["input_task_id"]
        found = conn.execute("SELECT 1 FROM generation WHERE task_id=? AND design_id=? AND status='succeeded'",
                             (tid, design_id)).fetchone() if isinstance(tid, str) else None
        if not found:
            raise FabError("input_task_id is not a succeeded task of this design's ledger")
    check_local_paths(conn, design_id, out)
    return out


# ---------------------------------------------------------------- budgets and quotes

def request_budget(conn, design_id: str, credits: int, now: datetime | None = None) -> dict:
    if isinstance(credits, bool) or not isinstance(credits, int) or credits < 1:
        raise FabError("credits must be a positive whole number")
    _require_design(conn, design_id)
    cur = conn.execute("INSERT INTO generation_budget (design_id, credits, credits_left, status, requested_at) "
                       "VALUES (?,?,?,?,?)", (design_id, credits, credits, "requested", _iso(_utc(now))))
    conn.commit()
    return {"budget": f"b{cur.lastrowid}", "credits": credits, "status": "requested"}


def close_budget(conn, budget_id: int) -> dict:
    with _immediate(conn):
        budget = _budget_row(conn, budget_id)
        if not budget:
            raise FabError(f"no budget b{budget_id}")
        conn.execute("UPDATE generation_budget SET status='closed' WHERE id=?", (budget_id,))
        conn.execute("UPDATE generation SET status='expired' WHERE budget_id=? AND status='approved'",
                     (budget_id,))
    return {"budget": f"b{budget_id}", "status": "closed", "credits_left": budget["credits_left"]}


def _draw_budget(conn, design_id: str, tool: str, credits: int, budget_id: int, now: datetime):
    """Check a budget for one more image quote. Returns (budget row, None) or (None, error message)."""
    if tool not in IMAGE_TOOLS:
        return None, "meshes need their own approval: quote this without a budget"
    budget = _budget_row(conn, budget_id)
    if not budget:
        return None, f"no budget b{budget_id}"
    if budget["design_id"] != design_id:
        return None, f"budget b{budget_id} is for another design"
    if budget["status"] == "approved" and now > _parse(budget["approved_at"]) + APPROVED_TTL:
        conn.execute("UPDATE generation_budget SET status='expired' WHERE id=?", (budget_id,))
        return None, f"budget b{budget_id} expired; ask for a new budget"
    if budget["status"] != "approved":
        return None, f"budget b{budget_id} is {budget['status']}, not approved"
    if not budget["session_id"]:
        return None, f"budget b{budget_id} has no approving session"
    if credits > budget["credits_left"]:
        return None, (f"over budget: this round costs {credits} credits and b{budget_id} has "
                      f"{budget['credits_left']} left")
    return budget, None


def quote(conn, design_id: str, tool: str, params: dict, budget_id: int | None = None,
          now: datetime | None = None) -> dict:
    _require_design(conn, design_id)
    checked = check_params(conn, design_id, tool, params)
    credits = price(tool, checked)
    stamp = _utc(now)
    text, digest = canonical(checked), params_hash(checked)
    error = None
    with _immediate(conn):
        if budget_id is None:
            cur = conn.execute(
                "INSERT INTO generation (design_id, tool, params_json, params_hash, credits, status, quoted_at) "
                "VALUES (?,?,?,?,?,'quoted',?)", (design_id, tool, text, digest, credits, _iso(stamp)))
            status, left = "quoted", None
        else:
            budget, error = _draw_budget(conn, design_id, tool, credits, budget_id, stamp)
            if error is None:
                left = budget["credits_left"] - credits
                conn.execute("UPDATE generation_budget SET credits_left=? WHERE id=?", (left, budget_id))
                cur = conn.execute(
                    "INSERT INTO generation (design_id, tool, params_json, params_hash, credits, status, "
                    "quoted_at, approved_at, budget_id, session_id) VALUES (?,?,?,?,?,'approved',?,?,?,?)",
                    (design_id, tool, text, digest, credits, _iso(stamp), _iso(stamp), budget_id,
                     budget["session_id"]))
                status = "approved"
    if error:
        raise FabError(error)
    return {"quote": f"q{cur.lastrowid}", "credits": credits, "status": status, "tool": tool,
            "params": checked, "canonical": text, "budget_left": left}


def approve(conn, ref: str, session_id: str, now: datetime | None = None) -> dict:
    """Mark a pending quote or budget approved for `session_id`. Called only by the approve hook."""
    kind, row_id = parse_ref(ref)
    stamp = _utc(now)
    with _immediate(conn):
        if kind == "q":
            row = _row(conn, row_id)
            pending, made = "quoted", row and row["quoted_at"]
        else:
            row = _budget_row(conn, row_id)
            pending, made = "requested", row and row["requested_at"]
        if not row:
            result = "not found"
        elif row["status"] != pending:
            result = "not pending"
        elif stamp > _parse(made) + UNAPPROVED_TTL:
            result = "expired"
        else:
            result = "approved"
        if result in ("expired", "approved") and kind == "q":
            conn.execute("UPDATE generation SET status=?, approved_at=?, session_id=? WHERE id=?",
                         (result, _iso(stamp) if result == "approved" else None,
                          session_id if result == "approved" else None, row_id))
        elif result in ("expired", "approved"):
            conn.execute("UPDATE generation_budget SET status=?, approved_at=?, session_id=? WHERE id=?",
                         (result, _iso(stamp) if result == "approved" else None,
                          session_id if result == "approved" else None, row_id))
    return {"ref": ref, "result": result}


def consume(conn, tool: str, params: dict, session_id: str, verify: Callable[[dict], str | None],
            now: datetime | None = None) -> dict:
    """Spend the oldest approved, unexpired quote that matches this exact call, or raise FabError."""
    stamp = _utc(now)
    digest = params_hash(params)
    expired: list[int] = []
    chosen = None
    error = None
    if session_id:
        with _immediate(conn):
            rows = conn.execute("SELECT * FROM generation WHERE tool=? AND params_hash=? AND status='approved' "
                                "AND session_id=? ORDER BY id", (tool, digest, session_id)).fetchall()
            for row in rows:
                if stamp > _parse(row["approved_at"]) + APPROVED_TTL:
                    conn.execute("UPDATE generation SET status='expired' WHERE id=?", (row["id"],))
                    expired.append(row["id"])
                    continue
                chosen = dict(row)
                break
            if chosen:
                error = verify(chosen)
                if not error:
                    cur = conn.execute("UPDATE generation SET status='spent', spent_at=? "
                                       "WHERE id=? AND status='approved'", (_iso(stamp), chosen["id"]))
                    if cur.rowcount != 1:
                        error = "the approved quote was already used"
            if error is None and chosen:
                chosen = _row(conn, chosen["id"])
    if error:
        raise FabError(error)
    if chosen:
        return chosen
    if expired:
        raise FabError(f"approved quote q{expired[0]} expired (approvals last 60 minutes): quote it again")
    other = None
    if session_id:
        other = conn.execute("SELECT id FROM generation WHERE tool=? AND status='approved' AND session_id=? "
                             "ORDER BY id", (tool, session_id)).fetchone()
    if other:
        raise FabError(f"parameters differ from approved quote q{other['id']}: quote exactly the call you "
                       "will make, then wait for its approval")
    raise FabError("no approved quote for this tool and these parameters: run 'fab.py generate quote', "
                   "show the quote, and wait for 'approve q<id>'")


# ---------------------------------------------------------------- ledger bookkeeping

def record_task(conn, tool: str, params: dict, task_id: str) -> int | None:
    if not isinstance(task_id, str) or not TASK_ID_RE.match(task_id):
        raise FabError("task_id must match ^[A-Za-z0-9-]{8,64}$")
    with _immediate(conn):
        row = conn.execute("SELECT id FROM generation WHERE tool=? AND params_hash=? AND status='spent' "
                           "AND task_id IS NULL ORDER BY id DESC LIMIT 1",
                           (tool, params_hash(params))).fetchone()
        if row:
            conn.execute("UPDATE generation SET task_id=? WHERE id=?", (task_id, row["id"]))
    return row["id"] if row else None


def update(conn, quote_id: int, *, status: str | None = None, task_id: str | None = None,
           asset_id: int | None = None) -> dict:
    """Bookkeeping after a spend. It can never approve or spend a quote."""
    new_status = finished = new_task = new_asset = None
    with _immediate(conn):
        row = _row(conn, quote_id)
        if not row:
            raise FabError(f"no quote q{quote_id}")
        if status is not None:
            if status not in ("succeeded", "failed"):
                raise FabError("status can only be set to succeeded or failed")
            if row["status"] not in SPEND_STATUSES:
                raise FabError(f"q{quote_id} is {row['status']}: only a spent quote can be finished")
            new_status, finished = status, _iso(_utc(None))
        if task_id is not None:
            if not TASK_ID_RE.match(task_id):
                raise FabError("task_id must match ^[A-Za-z0-9-]{8,64}$")
            if row["task_id"] is not None:
                raise FabError(f"q{quote_id} already has a task id")
            new_task = task_id
        if asset_id is not None:
            owner = conn.execute("SELECT design_id FROM asset WHERE id=?", (asset_id,)).fetchone()
            if not owner or owner["design_id"] != row["design_id"]:
                raise FabError(f"asset {asset_id} is not an asset of {row['design_id']}")
            new_asset = asset_id
        conn.execute("UPDATE generation SET status=COALESCE(?,status), finished_at=COALESCE(?,finished_at), "
                     "task_id=COALESCE(?,task_id), asset_id=COALESCE(?,asset_id) WHERE id=?",
                     (new_status, finished, new_task, new_asset, quote_id))
        out = _row(conn, quote_id)
    return out


def list_rows(conn, design_id: str) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM generation WHERE design_id=? ORDER BY id", (design_id,))]


def show(conn, quote_id: int) -> dict:
    row = _row(conn, quote_id)
    if not row:
        raise FabError(f"no quote q{quote_id}")
    return row


def spend(conn, design_id: str) -> dict:
    by_status = {r["status"]: r["total"] for r in conn.execute(
        "SELECT status, SUM(credits) AS total FROM generation WHERE design_id=? "
        "AND status IN ('spent','succeeded','failed') GROUP BY status", (design_id,))}
    quotes = conn.execute("SELECT COUNT(*) FROM generation WHERE design_id=?", (design_id,)).fetchone()[0]
    return {"design_id": design_id, "credits_spent": sum(by_status.values()), "by_status": by_status,
            "quotes": quotes}
