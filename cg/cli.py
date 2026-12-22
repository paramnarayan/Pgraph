import argparse
import json
import os
from pathlib import Path
import sqlite3
import sys
from httpx import HTTPError
from ollama import ResponseError

from cg.db import connect
from cg.extract import model_name
from cg.workspace import backup_database, export_graph, restore_database, workspace_database


# Choose the named workspace or an explicitly provided database path.
def database_for(args) -> Path:
    if args.database:
        return args.database.expanduser().resolve()
    if args.workspace:
        return workspace_database(args.workspace).resolve()
    if args.command == "demo":
        return workspace_database("demo").resolve()
    if os.getenv("CG_DB"):
        return Path(os.environ["CG_DB"]).expanduser().resolve()
    return workspace_database("personal").resolve()


# Build a portable MCP configuration for this database and interpreter.
def mcp_config(database: Path) -> dict:
    config = {"mcpServers": {"pgraph": {
        "command": sys.executable,
        "args": ["-m", "cg.cli", "--db", str(database), "mcp"],
    }}}
    settings = {key: os.environ[key] for key in ("CG_MODEL", "CG_EMBED_MODEL", "OLLAMA_HOST") if os.getenv(key)}
    if settings:
        config["mcpServers"]["pgraph"]["env"] = settings
    return config


# Verify local prerequisites without requiring a running model.
def doctor(database: Path) -> int:
    print(f"Python: {sys.version.split()[0]}")
    with sqlite3.connect(":memory:") as db:
        db.execute("CREATE VIRTUAL TABLE probe USING fts5(text)")
    print(f"SQLite: {sqlite3.sqlite_version} (FTS5 available)")
    print(f"Database: {database}")
    try:
        from ollama import Client
        models = Client(timeout=4.0).list().models
        names = {model.model for model in models}
        print(f"Ollama: available; extraction model {model_name()}: "
              f"{'installed' if model_name() in names else 'not installed'}")
        embed_model = os.getenv("CG_EMBED_MODEL")
        if embed_model:
            print(f"Embedding model {embed_model}: {'installed' if embed_model in names else 'not installed'}")
    except Exception:
        print("Ollama: unavailable (optional; graph storage and retrieval still work)")
    return 0


# Parse user-facing commands and run them using the selected workspace.
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pgraph", description="Local graph memory for AI agents")
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument("--workspace", help="Named workspace (default: personal)")
    choice.add_argument("--db", dest="database", type=Path, help="Use an existing or new SQLite path")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init", help="Initialize an empty personal database")
    for command in ("serve", "demo"):
        sub = commands.add_parser(command, help=f"Start the {'sample' if command == 'demo' else 'personal'} explorer")
        sub.add_argument("--host", default="127.0.0.1")
        sub.add_argument("--port", default=8000, type=int)
    commands.add_parser("mcp", help="Start the MCP server over stdio")
    commands.add_parser("config", help="Print an MCP client configuration")
    commands.add_parser("doctor", help="Check local prerequisites")
    commands.add_parser("reindex", help="Rebuild the optional semantic search index")
    for command in ("backup", "export", "restore"):
        sub = commands.add_parser(command, help=f"{command.title()} a workspace")
        sub.add_argument("path", type=Path)
    args = parser.parse_args(argv)
    try:
        database = database_for(args)
        if args.command == "doctor":
            return doctor(database)
        if args.command == "config":
            print(json.dumps(mcp_config(database), indent=2))
            return 0
        if args.command == "restore":
            restore_database(args.path, database)
            print(f"Restored {database}")
            return 0
        database.parent.mkdir(parents=True, exist_ok=True)
        os.environ["CG_DB"] = str(database)
        os.environ["PGRAPH_WORKSPACE"] = args.workspace or database.parent.name
        if args.command == "mcp":
            from server import mcp
            mcp.run(transport="stdio")
            return 0
        if args.command == "reindex":
            from cg.embeddings import reindex
            count = reindex()
            print(f"Indexed {count} documents")
            return 0
        if args.command in {"serve", "demo"}:
            import uvicorn
            with connect() as db:
                if args.command == "demo":
                    marker_exists = db.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='metadata'"
                    ).fetchone()
                    already_seeded = marker_exists and db.execute(
                        "SELECT 1 FROM metadata WHERE key='demo_seeded'"
                    ).fetchone()
                    if not already_seeded and db.execute("SELECT 1 FROM facts LIMIT 1").fetchone():
                        raise ValueError("Choose a separate empty workspace for demo data")
            if args.command == "demo":
                from seed import seed_demo
                seed_demo()
            uvicorn.run("api:app", host=args.host, port=args.port)
        elif args.command == "backup":
            backup_database(args.path.expanduser().resolve())
            print(f"Backup saved to {args.path}")
        elif args.command == "export":
            path = args.path.expanduser().resolve()
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("x", encoding="utf-8") as stream:
                json.dump(export_graph(), stream, ensure_ascii=False, indent=2)
                stream.write("\n")
            print(f"Export saved to {path}")
        else:
            with connect():
                pass
            print(f"Workspace ready: {database}")
        return 0
    except (ValueError, OSError, sqlite3.Error, HTTPError, ResponseError) as error:
        print(f"Pgraph: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
