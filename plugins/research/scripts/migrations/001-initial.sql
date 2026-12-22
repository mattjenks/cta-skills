CREATE TABLE article (
    id             INTEGER PRIMARY KEY,
    article_key    TEXT NOT NULL UNIQUE,
    title          TEXT NOT NULL,
    url            TEXT NOT NULL,
    repo_url       TEXT,
    source_type    TEXT NOT NULL,
    source         TEXT,
    score          REAL,
    need_id        TEXT,
    need_text      TEXT,
    project        TEXT,
    reason         TEXT,
    suggestions    TEXT NOT NULL DEFAULT '[]',
    added_at       TEXT NOT NULL,
    first_shown_on TEXT,
    status         TEXT NOT NULL DEFAULT 'unread' CHECK (status IN ('unread', 'read', 'deleted')),
    status_at      TEXT
);

CREATE INDEX article_status ON article(status);
