"""Populate a database with the reproducible demo fixture once."""

import json
from pathlib import Path

from cg.db import connect
from cg.store import _add_alias, _add_fact, _resolve_entity, _set_node_type

FIXTURE_PATH = Path(__file__).resolve().parent / "tests/data/retrieval.json"


def seed_demo() -> bool:
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        if db.execute("SELECT 1 FROM metadata WHERE key = ?", ("demo_seeded",)).fetchone():
            return False
        fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
        for fact in fixture["facts"]:
            _add_fact(db, **fact)
        for item in fixture["aliases"]:
            _add_alias(db, _resolve_entity(db, item["name"]), item["alias"])
        for item in fixture["types"]:
            _set_node_type(db, _resolve_entity(db, item["name"]), item["type"])
        db.execute("INSERT INTO metadata(key, value) VALUES (?, ?)", ("demo_seeded", "1"))
        return True


if __name__ == "__main__":
    print("saved" if seed_demo() else "demo already seeded")
