"""Every list, search and one order answer within two seconds on a large database."""
import json
import os
import subprocess
import sys
import time
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

import pytest

import orders_db

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "orders.py"
ORDERS, LINKS, LOG_ROWS = 10_000, 100_000, 250_000
LIMIT_S = 2.0
STATUSES = ("requested", "designing", "printing", "ready", "delivered", "requested", "printing", "closed",
            "cancelled", "on_hold")
TYPES = ("sale", "gift", "rnd")


def day(offset: int) -> str:
    return (date.today() + timedelta(days=offset)).isoformat()


@pytest.fixture(scope="module")
def big(tmp_path_factory) -> Path:
    """An orders folder with many orders, two items each, their links, history and log. Built once."""
    folder = tmp_path_factory.mktemp("big")
    orders = [(n, TYPES[n % 3], f"Sam Rivera {n % 200}", day(-(n % 400)), None if n % 5 == 0 else day(n % 90 - 45),
               STATUSES[n % 10]) for n in range(1, ORDERS + 1)]
    items = [(i, (i - 1) // 2 + 1, f"widget {i}") for i in range(1, ORDERS * 2 + 1)]
    with closing(orders_db.connect(folder / "orders.db")) as conn, conn:
        conn.executemany("INSERT INTO print_order (id, type, display_name, asked_on, due_on, status)"
                         " VALUES (?,?,?,?,?,?)", orders)
        conn.executemany("INSERT INTO item (id, order_id, description) VALUES (?,?,?)", items)
        conn.executemany("INSERT INTO item_color (item_id, color) VALUES (?, 'green')",
                         ((i,) for i, _, _ in items[::2]))
        conn.executemany("INSERT INTO item_design (item_id, design_id, title) VALUES (?,?, 'Dragon lamp')",
                         ((i, f"d-{i % 100}") for i, _, _ in items))
        conn.executemany("INSERT INTO item_job (item_id, job_label, role) VALUES (?, 'a', 'prototype')",
                         ((i,) for i, _, _ in items[::4]))
        conn.executemany("INSERT INTO link (order_id, url) VALUES (?, ?)",
                         ((n % ORDERS + 1, f"https://example.com/m/{n}") for n in range(LINKS)))
        conn.executemany("INSERT INTO status_change (order_id, new_status, on_date) VALUES (?,?,?)",
                         ((n, s, day(-(n % 30))) for n, *_, status in orders for s in ("requested", status)))
        conn.executemany("INSERT INTO change_log (table_name, row_id, op, at, batch)"
                         " VALUES ('link', ?, 'insert', '2026-01-01T00:00:00', ?)",
                         ((n, n) for n in range(LOG_ROWS)))
    return folder


@pytest.mark.parametrize("argv,filters", [
    (("list", "open"), None), (("list", "sales"), None), (("list", "gifts"), None), (("list", "rnd"), None),
    (("list", "due"), None), (("list", "finished"), None), (("list", "missing"), None),
    (("list", "design"), {"design": "d-7"}), (("list", "search"), {"text": "widget 12", "person": "Sam"}),
    (("list", "health"), None), (("show", "5000"), None), (("links", "5000"), None),
], ids=lambda value: value[-1] if isinstance(value, tuple) else "")
def test_ten_thousand_orders_answer_within_two_seconds(big, tmp_path, argv, filters):
    if filters:
        path = tmp_path / "filter.json"
        path.write_text(json.dumps({"schema": "cta.orders.filter", **filters}))
        argv = (*argv, "--file", str(path))
    env = {**os.environ, "CTA_ORDERS_DIR": str(big), "CTA_CONFIG": str(tmp_path / "config.toml")}
    started = time.monotonic()
    done = subprocess.run([sys.executable, str(SCRIPT), *argv], env=env, capture_output=True, text=True, timeout=60)
    took = time.monotonic() - started
    assert done.returncode == 0, done.stderr
    answer = json.loads(done.stdout)
    assert answer.get("total", 1) > 0, "the command must have rows to work on"
    assert took < LIMIT_S, f"took {took:.2f}s"
