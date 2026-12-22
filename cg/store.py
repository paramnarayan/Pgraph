from dataclasses import dataclass
from datetime import datetime, timezone
import json
import re
import sqlite3

from cg.db import connect, normalize_name


SINGLE_VALUE_RELATIONS = frozenset({"deadline", "status", "owner"})


@dataclass(frozen=True)
class FactRecord:
    id: int
    src: int
    dst: int | None
    subject: str
    rel: str
    object: str
    source: str
    valid_from: str
    valid_to: str | None


# Trim a required value and reject blank input.
def _required(value: str, field: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError(f"{field} must not be blank")
    return value


# Convert relation names to consistent snake_case.
def _normalize_relation(rel: str) -> str:
    rel = re.sub(r"([A-Z])([A-Z][a-z])", r"\1_\2", rel)
    rel = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", rel)
    rel = re.sub(r"[\W_]+", "_", rel.lower()).strip("_")
    return _required(rel, "relation")


# Return the current UTC timestamp.
def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class AmbiguousEntityError(ValueError):
    # Record the ambiguous mention and its candidate names.
    def __init__(self, name: str, candidates: list[str]):
        self.name = name
        self.candidates = candidates
        super().__init__(f"Ambiguous entity {name!r}: {', '.join(candidates)}")


# Resolve a name or alias using the current transaction.
def _resolve_entity(db: sqlite3.Connection, name: str) -> int | None:
    name = _required(name, "name")
    row = db.execute(
        "SELECT id FROM nodes WHERE name = ?", (name,)
    ).fetchone()
    if row is not None:
        return row["id"]
    key = normalize_name(name)
    matches = [
        row for row in db.execute("SELECT id, name, aliases FROM nodes ORDER BY name")
        if any(normalize_name(alias) == key for alias in json.loads(row["aliases"]))
    ]
    if len(matches) > 1:
        raise AmbiguousEntityError(name, [row["name"] for row in matches])
    return matches[0]["id"] if matches else None


# Look up an existing entity without creating it.
def resolve_entity(name: str) -> int | None:
    with connect() as db:
        return _resolve_entity(db, name)


# Update an entity's aliases and its search index together.
def _add_alias(db: sqlite3.Connection, node_id: int, alias: str) -> None:
    alias = _required(alias, "alias")
    row = db.execute("SELECT aliases FROM nodes WHERE id = ?", (node_id,)).fetchone()
    if row is None:
        raise KeyError(node_id)
    aliases = json.loads(row["aliases"])
    if any(normalize_name(existing) == normalize_name(alias) for existing in aliases):
        return
    aliases.append(alias)
    db.execute(
        "UPDATE nodes SET aliases = ? WHERE id = ?",
        (json.dumps(aliases, ensure_ascii=False), node_id),
    )
    db.execute(
        "UPDATE nodes_fts SET aliases = ? WHERE rowid = ?",
        (normalize_name(" ".join(aliases)), node_id),
    )


# Add an alias in a write transaction.
def add_alias(node_id: int, alias: str) -> None:
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        _add_alias(db, node_id, alias)


# Update the stored type of an existing node.
def _set_node_type(db: sqlite3.Connection, node_id: int, node_type: str) -> None:
    node_type = _required(node_type, "node type")
    result = db.execute("UPDATE nodes SET type = ? WHERE id = ?", (node_type, node_id))
    if result.rowcount == 0:
        raise KeyError(node_id)


# Set an entity type in a write transaction.
def set_node_type(node_id: int, node_type: str) -> None:
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        _set_node_type(db, node_id, node_type)


# List entities with their canonical names, types and aliases.
def list_entities() -> list[dict]:
    with connect() as db:
        return [
            {**dict(row), "aliases": json.loads(row["aliases"])}
            for row in db.execute("SELECT id, name, type, aliases FROM nodes ORDER BY name, id")
        ]


# Edit an entity and rebuild its matching search entry in the same transaction.
def update_entity(node_id: int, name: str, node_type: str, aliases: list[str]) -> None:
    if not -(2**63) <= node_id < 2**63:
        raise KeyError(node_id)
    name = _required(name, "name")
    node_type = _required(node_type, "type")
    unique_aliases = {}
    for alias in aliases:
        alias = _required(alias, "alias")
        unique_aliases.setdefault(normalize_name(alias), alias)
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("SELECT 1 FROM nodes WHERE id=?", (node_id,)).fetchone():
            raise KeyError(node_id)
        existing = db.execute("SELECT id FROM nodes WHERE name=?", (name,)).fetchone()
        if existing and existing["id"] != node_id:
            raise ValueError("An entity with this name already exists")
        db.execute(
            "UPDATE nodes SET name=?, type=?, aliases=? WHERE id=?",
            (name, node_type, json.dumps(list(unique_aliases.values()), ensure_ascii=False), node_id),
        )
        db.execute("UPDATE nodes_fts SET name=?, aliases=? WHERE rowid=?",
                   (normalize_name(name), normalize_name(" ".join(unique_aliases.values())), node_id))
        db.execute("DELETE FROM node_embeddings WHERE node_id=?", (node_id,))
        db.execute("DELETE FROM fact_embeddings WHERE fact_id IN (SELECT id FROM facts WHERE src=? OR dst=?)",
                   (node_id, node_id))


# Reuse an existing entity or insert and index a new one.
def _get_or_create_node(db: sqlite3.Connection, name: str) -> int:
    existing = _resolve_entity(db, name)
    if existing is not None:
        return existing
    node_id = db.execute(
        "INSERT INTO nodes(type, name) VALUES ('entity', ?)", (name,)
    ).lastrowid
    db.execute(
        "INSERT INTO nodes_fts(rowid, name, aliases) VALUES (?, ?, '')",
        (node_id, normalize_name(name)),
    )
    return node_id


# Find an identical active fact to avoid duplicates.
def _matching_fact(
    db: sqlite3.Connection, src: int, rel: str, dst: int | None, value: str | None
) -> sqlite3.Row | None:
    return db.execute(
        """SELECT id FROM facts WHERE src = ? AND rel = ?
           AND dst IS ? AND value IS ? AND valid_to IS NULL""",
        (src, rel, dst, value),
    ).fetchone()


# Insert a new current fact and return its ID.
def _insert_fact(
    db: sqlite3.Connection,
    src: int,
    rel: str,
    dst: int | None,
    value: str | None,
    source: str,
    valid_from: str,
) -> int:
    return db.execute(
        """INSERT INTO facts(src, rel, dst, value, source, valid_from)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (src, rel, dst, value, source, valid_from),
    ).lastrowid


# Save a fact inside a write transaction.
def add_fact(subject: str, rel: str, obj: str, source: str, is_node: bool = False) -> int:
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        return _add_fact(db, subject, rel, obj, source, is_node)


# Validate and save a fact, expiring previous single-value facts if needed.
def _add_fact(
    db: sqlite3.Connection,
    subject: str,
    rel: str,
    obj: str,
    source: str,
    is_node: bool = False,
) -> int:
    subject = _required(subject, "subject")
    rel = _normalize_relation(rel)
    obj = _required(obj, "object")
    source = _required(source, "source")
    src = _get_or_create_node(db, subject)
    dst = _get_or_create_node(db, obj) if is_node else None
    value = None if is_node else obj
    existing = _matching_fact(db, src, rel, dst, value)
    if existing is not None:
        return existing["id"]
    now = _utc_now()
    if rel in SINGLE_VALUE_RELATIONS:
        db.execute(
            """UPDATE facts SET valid_to = ?
               WHERE src = ? AND rel = ? AND valid_to IS NULL""",
            (now, src, rel),
        )
    return _insert_fact(db, src, rel, dst, value, source, now)


# Replace an active fact while preserving its previous version.
def update_fact(fact_id: int, obj: str, source: str, is_node: bool = False) -> int:
    if not -(2**63) <= fact_id < 2**63:
        raise KeyError(fact_id)
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        old = db.execute(
            "SELECT * FROM facts WHERE id = ? AND valid_to IS NULL", (fact_id,)
        ).fetchone()
        if old is None:
            raise KeyError(fact_id)
        obj = _required(obj, "object")
        source = _required(source, "source")
        dst = _get_or_create_node(db, obj) if is_node else None
        value = None if is_node else obj
        existing = _matching_fact(db, old["src"], old["rel"], dst, value)
        if existing is not None and existing["id"] == fact_id:
            return fact_id
        now = _utc_now()
        db.execute("UPDATE facts SET valid_to = ? WHERE id = ?", (now, fact_id))
        if existing is not None:
            return existing["id"]
        return _insert_fact(db, old["src"], old["rel"], dst, value, source, now)


# Return current facts or include historical versions when requested.
def list_facts(include_history: bool = False) -> list[FactRecord]:
    query = """
        SELECT f.id, f.src, f.dst, s.name AS subject, f.rel,
               COALESCE(d.name, f.value) AS object, f.source,
               f.valid_from, f.valid_to
        FROM facts f
        JOIN nodes s ON s.id = f.src
        LEFT JOIN nodes d ON d.id = f.dst
    """
    if not include_history:
        query += " WHERE f.valid_to IS NULL"
    query += " ORDER BY f.id"
    with connect() as db:
        return [FactRecord(**row) for row in db.execute(query)]


# Delete a fact and clean up any unreferenced entities.
def forget(fact_id: int) -> bool:
    if not -(2**63) <= fact_id < 2**63:
        return False
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        fact = db.execute("SELECT src, dst FROM facts WHERE id = ?", (fact_id,)).fetchone()
        if fact is None:
            return False
        db.execute("DELETE FROM facts WHERE id = ?", (fact_id,))
        for node_id in {fact["src"], fact["dst"]} - {None}:
            referenced = db.execute(
                "SELECT 1 FROM facts WHERE src = ? OR dst = ? LIMIT 1",
                (node_id, node_id),
            ).fetchone()
            if referenced is None:
                db.execute("DELETE FROM nodes_fts WHERE rowid = ?", (node_id,))
                db.execute("DELETE FROM nodes WHERE id = ?", (node_id,))
        return True
