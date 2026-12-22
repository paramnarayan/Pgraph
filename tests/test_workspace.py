import json
import os
from pathlib import Path

from cg.cli import main
from cg.store import add_fact, list_facts
from cg.workspace import workspace_database


# Verify personal and work databases remain separate and are initialized empty.
def test_named_workspaces(tmp_path, monkeypatch):
    monkeypatch.setenv("PGRAPH_HOME", str(tmp_path / "pgraph"))
    assert main(["--workspace", "work", "init"]) == 0
    assert list_facts() == []
    add_fact("Project", "status", "ready", "meeting")
    assert main(["--workspace", "personal", "init"]) == 0
    assert list_facts() == []
    assert main(["--workspace", "work", "init"]) == 0
    assert list_facts()[0].object == "ready"
    assert main(["--workspace", "../outside", "init"]) == 1


# Verify backup/restore keeps history without overwriting a database.
def test_backup_export_restore(tmp_path, monkeypatch):
    source = Path(os.environ["CG_DB"])
    add_fact("Project", "deadline", "Monday", "old")
    add_fact("Project", "deadline", "Friday", "revision")
    backup = tmp_path / "backup.db"
    exported = tmp_path / "export.json"
    assert main(["--db", str(source), "backup", str(backup)]) == 0
    assert main(["--db", str(source), "export", str(exported)]) == 0
    assert main(["--db", str(source), "backup", str(backup)]) == 1
    data = json.loads(exported.read_text())
    assert len(data["facts"]) == 2
    assert data["facts"][0]["valid_to"] is not None
    restored = tmp_path / "restored.db"
    assert main(["--db", str(restored), "restore", str(backup)]) == 0
    monkeypatch.setenv("CG_DB", str(restored))
    assert [fact.object for fact in list_facts()] == ["Friday"]
    assert len(list_facts(include_history=True)) == 2
    assert main(["--db", str(restored), "restore", str(backup)]) == 1


# Verify configuration points to the exact selected workspace.
def test_mcp_configuration(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("PGRAPH_HOME", str(tmp_path / "pgraph"))
    main(["--workspace", "personal", "config"])
    config = json.loads(capsys.readouterr().out)
    args = config["mcpServers"]["pgraph"]["args"]
    assert args == ["-m", "cg.cli", "--db", str(workspace_database("personal")), "mcp"]
