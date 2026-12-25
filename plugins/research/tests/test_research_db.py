import sqlite3
from pathlib import Path

import pytest

import research_db

INSERT = "INSERT INTO article(article_key, title, url, source_type, added_at) VALUES (?, 't', 'u', 's', 'a')"


def test_path_uses_the_environment_first(tmp_path):
    assert research_db.db_path() == tmp_path / "research" / "research.db"


def test_path_uses_the_config_then_the_default(tmp_path, monkeypatch):
    monkeypatch.delenv("CTA_RESEARCH_DIR")
    default = Path.home() / ".local/share/cta/research/research.db"
    assert research_db.db_path() == default
    config = tmp_path / "config.toml"
    monkeypatch.setenv("CTA_CONFIG", str(config))
    config.write_text(f'[research]\ndir = "{tmp_path}/configured"\n')
    assert research_db.db_path() == tmp_path / "configured" / "research.db"
    config.write_text('[research]\ndir = "~/notes"\n')
    assert research_db.db_path() == Path.home() / "notes" / "research.db"
    for bad in ('"relative/path"', '"/a/../b"', '"~nosuchuser-cta/x"', "3"):
        config.write_text(f"[research]\ndir = {bad}\n")
        assert research_db.db_path() == default, bad


def test_folder_is_private(tmp_path):
    research_db.connect().close()
    assert (tmp_path / "research").stat().st_mode & 0o777 == 0o700


def test_new_row_has_the_defaults():
    conn = research_db.connect()
    conn.execute(INSERT, ("k",))
    row = conn.execute("SELECT * FROM article").fetchone()
    assert (row["id"], row["status"], row["suggestions"]) == (1, "unread", "[]")
    assert row["first_shown_on"] is None and row["status_at"] is None
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 2
    conn.close()


def test_key_is_unique_and_status_is_checked():
    conn = research_db.connect()
    conn.execute(INSERT, ("k",))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(INSERT, ("k",))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE article SET status = 'archived'")
    for status in ("read", "deleted", "unread"):
        conn.execute("UPDATE article SET status = ?", (status,))
    assert "article_status" in [r["name"] for r in conn.execute("PRAGMA index_list(article)")]
    conn.close()


def test_readonly_connection_cannot_write():
    research_db.connect().close()
    conn = research_db.connect(readonly=True)
    with pytest.raises(sqlite3.OperationalError):
        conn.execute(INSERT, ("k",))
    conn.close()


def test_version_one_database_upgrades_and_keeps_its_rows():
    path = research_db.db_path()
    path.parent.mkdir(parents=True)
    old = sqlite3.connect(path)
    initial = Path(research_db.__file__).parent / "migrations" / "001-initial.sql"
    old.executescript(initial.read_text() + "PRAGMA user_version = 1;")
    with old:
        old.execute(INSERT, ("k",))
    old.close()
    conn = research_db.connect()
    row = conn.execute("SELECT * FROM article").fetchone()
    assert (row["article_key"], row["mail_from"], row["mail_subject"]) == ("k", None, None)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 2
    conn.close()
