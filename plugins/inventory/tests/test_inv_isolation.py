"""The autouse fixture keeps every test off the real logistics and purchases folders."""
import os
from pathlib import Path

import inv_db
import purchase_event


def test_data_dirs_resolve_under_tmp_path(tmp_path):
    assert Path(os.environ["CTA_LOGISTICS_DIR"]).parent == tmp_path
    assert inv_db.logistics_db_path() is None
    assert purchase_event.events_dir().parent == tmp_path
