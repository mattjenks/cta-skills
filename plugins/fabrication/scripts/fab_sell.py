"""`sell show | set | list`: whether a design may be sold.

Only the owner gives an answer. It is saved with the license and source links it was based on, and
it needs another look when those change.
"""
from __future__ import annotations

import json
import unicodedata
from datetime import date

import fab_db
from fab_db import FabError

ANSWERS = ("yes", "no", "needs_license", "not_checked")
NOTE_MAX = 500
_BAD_CATEGORIES = {"Cc", "Cf", "Zl", "Zp"}
_PARTS = {"license": "license", "source": "source_url", "links": "links"}  # name -> basis key


def _design(conn, design_id: str) -> dict:
    row = conn.execute("SELECT * FROM design WHERE design_id=?", (design_id,)).fetchone()
    if row is None:
        raise FabError(f"no design {design_id!r}")
    return dict(row)


def _links(conn, design_id: str) -> list[dict]:
    """The links that say where the design came from."""
    return [dict(r) for r in conn.execute(
        "SELECT url, label, role FROM design_link WHERE design_id=? "
        "AND role IN ('original', 'part', 'remix_of') ORDER BY id", (design_id,))]


def _trimmed(value) -> str | None:
    return (value or "").strip() or None


def basis(conn, design: dict) -> dict:
    return {"license": _trimmed(design["license"]), "source_url": _trimmed(design["source_url"]),
            "links": sorted([link["role"], link["url"]] for link in _links(conn, design["design_id"]))}


def changed(conn, design: dict) -> list[str]:
    """What differs from the saved basis. A basis that cannot be read counts as all of it."""
    if design["sell_answer"] == "not_checked":
        return []
    try:
        saved = json.loads(design["sell_basis"])
    except (TypeError, ValueError):
        saved = None
    if not isinstance(saved, dict) or set(saved) != set(_PARTS.values()):
        return list(_PARTS)
    now = basis(conn, design)
    return [name for name, key in _PARTS.items() if saved[key] != now[key]]


def summary(conn, design: dict) -> dict:
    return {"answer": design["sell_answer"], "checked_on": design["sell_checked_on"],
            "note": design["sell_note"], "recheck": bool(changed(conn, design))}


def show(conn, design_id: str) -> dict:
    design = _design(conn, design_id)
    return {"design_id": design_id, "title": design["title"], **summary(conn, design),
            "changed": changed(conn, design), "license": design["license"],
            "source_url": design["source_url"], "links": _links(conn, design_id)}


def _check_answer(answer: str) -> None:
    if answer not in ANSWERS:
        raise FabError(f"answer must be one of {', '.join(ANSWERS)}")


def _check_note(note) -> None:
    if (not isinstance(note, str) or len(note) > NOTE_MAX
            or any(unicodedata.category(ch) in _BAD_CATEGORIES for ch in note)):
        raise FabError(f"note must be plain text of at most {NOTE_MAX} characters")


def set_answer(conn, design_id: str, answer: str, note) -> dict:
    """Replace the whole answer. `not_checked` clears the date, the note and the basis."""
    _check_answer(answer)
    if note is not None:
        _check_note(note)
    note = _trimmed(note)
    checked = answer != "not_checked"
    if note and not checked:
        raise FabError("not_checked takes no note")
    design = _design(conn, design_id)
    fab_db.write(conn, "design", "update", {
        "sell_answer": answer,
        "sell_checked_on": date.today().isoformat() if checked else None,
        "sell_note": note,
        "sell_basis": json.dumps(basis(conn, design)) if checked else None,
    }, design["id"])
    return show(conn, design_id)


def listing(conn, answer: str | None, recheck: bool) -> dict:
    """Designs, those to check again first. `counts` covers every design, whatever the filter."""
    if answer is not None:
        _check_answer(answer)
    counts = dict.fromkeys(ANSWERS, 0)
    designs = []
    for row in conn.execute("SELECT * FROM design ORDER BY design_id").fetchall():
        design = dict(row)
        found = summary(conn, design)
        counts[found["answer"]] += 1
        if (answer is None or found["answer"] == answer) and (found["recheck"] or not recheck):
            designs.append({"design_id": design["design_id"], "title": design["title"],
                            "status": design["status"], "answer": found["answer"],
                            "checked_on": found["checked_on"], "recheck": found["recheck"]})
    designs.sort(key=lambda d: not d["recheck"])
    return {"total": len(designs), "counts": counts, "designs": designs}
