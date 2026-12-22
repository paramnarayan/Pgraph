import json
import os
from pathlib import Path
import re
import sqlite3
import sys

from cg.db import _compare_names, connect


# Return a stable per-user data directory, with an override for portable installations.
def data_directory() -> Path:
    if os.getenv("PGRAPH_HOME"):
        return Path(os.environ["PGRAPH_HOME"]).expanduser().resolve()
    if sys.platform == "win32":
        root = Path(os.getenv("LOCALAPPDATA", Path.home() / "AppData/Local"))
        return root / "Pgraph"
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/Pgraph"
    return Path(os.getenv("XDG_DATA_HOME", Path.home() / ".local/share")) / "pgraph"


# Keep each named workspace in its own SQLite file.
def workspace_database(name: str) -> Path:
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}", name):
        raise ValueError("Workspace names must contain 1–64 letters, numbers, underscores or hyphens")
    return data_directory() / "workspaces" / name.lower() / "context.db"


# Export entities, aliases and all fact versions from one consistent snapshot.
def export_graph() -> dict:
    with connect() as db:
        db.execute("BEGIN")
        nodes = [dict(row) for row in db.execute("SELECT * FROM nodes ORDER BY id")]
        for node in nodes:
            node["aliases"] = json.loads(node["aliases"])
        facts = [dict(row) for row in db.execute("SELECT * FROM facts ORDER BY id")]
    return {"format": "pgraph-export-v1", "nodes": nodes, "facts": facts}


# Copy a database using SQLite's backup API without overwriting a destination.
def copy_database(source: sqlite3.Connection, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("xb"):
        pass
    try:
        target = sqlite3.connect(destination)
        try:
            source.backup(target)
        finally:
            target.close()
    except BaseException:
        destination.unlink(missing_ok=True)
        raise


# Create a consistent backup of the active workspace.
def backup_database(destination: Path) -> None:
    with connect() as source:
        copy_database(source, destination)


# Restore a validated Pgraph backup to a new database path.
def restore_database(source_path: Path, destination: Path) -> None:
    if not source_path.is_file():
        raise ValueError("Backup file does not exist")
    source = sqlite3.connect(source_path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        source.create_collation("UNICODE_NOCASE", _compare_names)
        tables = {row[0] for row in source.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"nodes", "facts", "nodes_fts"} <= tables:
            raise ValueError("File is not a Pgraph database")
        if source.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise ValueError("Backup failed SQLite's integrity check")
        if source.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("Backup contains inconsistent entity references")
        copy_database(source, destination)
    finally:
        source.close()
