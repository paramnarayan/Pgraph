from contextlib import contextmanager
import json
import os
import sqlite3
import unicodedata
from collections.abc import Iterator


SCHEMA = """
CREATE TABLE IF NOT EXISTS nodes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    type TEXT NOT NULL,
    name TEXT NOT NULL COLLATE UNICODE_NOCASE UNIQUE,
    aliases TEXT NOT NULL DEFAULT '[]'
);

CREATE TABLE IF NOT EXISTS facts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    src INTEGER NOT NULL REFERENCES nodes(id),
    rel TEXT NOT NULL,
    dst INTEGER REFERENCES nodes(id),
    value TEXT,
    source TEXT NOT NULL,
    valid_from TEXT NOT NULL,
    valid_to TEXT,
    CHECK ((dst IS NULL) <> (value IS NULL))
);

CREATE INDEX IF NOT EXISTS facts_src ON facts(src);
CREATE INDEX IF NOT EXISTS facts_dst ON facts(dst);
CREATE UNIQUE INDEX IF NOT EXISTS single_current_fact
    ON facts(src, rel)
    WHERE valid_to IS NULL AND rel IN ('deadline', 'status', 'owner');
CREATE VIRTUAL TABLE IF NOT EXISTS nodes_fts USING fts5(name, aliases);
CREATE TABLE IF NOT EXISTS node_embeddings (
    node_id INTEGER PRIMARY KEY REFERENCES nodes(id) ON DELETE CASCADE,
    model TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    vector TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS fact_embeddings (
    fact_id INTEGER PRIMARY KEY REFERENCES facts(id) ON DELETE CASCADE,
    model TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    vector TEXT NOT NULL
);
"""


# Normalize Unicode and case for entity identity.
def normalize_name(name: str) -> str:
    return unicodedata.normalize("NFC", name.casefold())


# Compare normalized names for SQLite's custom collation.
def _compare_names(left: str, right: str) -> int:
    left_key = normalize_name(left)
    right_key = normalize_name(right)
    return (left_key > right_key) - (left_key < right_key)


# Rebuild the search index once for older databases.
def _upgrade_search_index(db: sqlite3.Connection) -> None:
    if db.execute("PRAGMA user_version").fetchone()[0] >= 1:
        return
    with db:
        db.execute("BEGIN IMMEDIATE")
        # Another process may have completed the migration while we waited.
        if db.execute("PRAGMA user_version").fetchone()[0] < 1:
            db.execute("DELETE FROM nodes_fts")
            db.executemany(
                "INSERT INTO nodes_fts(rowid, name, aliases) VALUES (?, ?, ?)",
                ((row["id"], normalize_name(row["name"]),
                  normalize_name(" ".join(json.loads(row["aliases"]))))
                 for row in db.execute("SELECT id, name, aliases FROM nodes")),
            )
            db.execute("PRAGMA user_version = 1")


# Open a database connection and manage its transaction and cleanup.
@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    db = sqlite3.connect(os.environ.get("CG_DB", "context.db"), timeout=30)
    try:
        db.row_factory = sqlite3.Row
        db.create_collation("UNICODE_NOCASE", _compare_names)
        db.execute("PRAGMA foreign_keys = ON")
        db.executescript(SCHEMA)
        _upgrade_search_index(db)
        with db:
            yield db
    finally:
        db.close()
