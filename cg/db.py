"""SQLite schema and connection lifecycle."""

from contextlib import contextmanager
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
"""


def normalize_name(name: str) -> str:
    return unicodedata.normalize("NFC", name.casefold())


def _compare_names(left: str, right: str) -> int:
    left_key = normalize_name(left)
    right_key = normalize_name(right)
    return (left_key > right_key) - (left_key < right_key)


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    db = sqlite3.connect(os.environ.get("CG_DB", "context.db"), timeout=30)
    try:
        db.row_factory = sqlite3.Row
        db.create_collation("UNICODE_NOCASE", _compare_names)
        db.execute("PRAGMA foreign_keys = ON")
        db.executescript(SCHEMA)
        with db:
            yield db
    finally:
        db.close()
