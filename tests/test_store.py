from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sqlite3
from threading import Barrier

import pytest

from cg.db import connect
from cg.store import add_fact, forget, list_facts, update_fact


# Verify temporal deadline.
def test_temporal_deadline():
    old = add_fact("Billing API", "deadline", "18 Dec", "standup 10 Dec")
    new = add_fact("Billing API", "deadline", "20 Dec", "standup 12 Dec")
    assert [f.id for f in list_facts()] == [new]
    assert next(f for f in list_facts(True) if f.id == old).valid_to is not None
    assert add_fact("billing api", "deadline", "20 Dec", "standup 12 Dec") == new
    assert add_fact("billing api", "deadline", "20 Dec", "duplicate source") == new
    assert list_facts()[0].source == "standup 12 Dec"
    assert forget(new) is True
    assert forget(new) is False
    assert list_facts() == []
    assert [f.id for f in list_facts(True)] == [old]


# Verify multi value owns.
def test_multi_value_owns():
    first = add_fact("Asha", "owns", "Billing API", "standup", is_node=True)
    second = add_fact("Asha", "owns", "Auth Service", "standup", is_node=True)
    assert {f.id for f in list_facts()} == {first, second}
    assert add_fact("asha", " owns ", "billing api", "other", is_node=True) == first
    records = list_facts()
    assert {f.object for f in records} == {"Billing API", "Auth Service"}
    assert all(f.subject == "Asha" and f.dst is not None for f in records)


# Verify update preserves history.
def test_update_preserves_history():
    old = add_fact("Asha", "owns", "Billing API", "standup", True)
    unrelated = add_fact("Asha", "owns", "Auth Service", "standup", True)
    new = update_fact(old, "Search", "review", True)
    current = {f.id: f for f in list_facts()}
    assert set(current) == {unrelated, new}
    assert current[new].object == "Search"
    assert current[new].source == "review"
    historical = {f.id: f for f in list_facts(True)}
    assert historical[old].valid_to == current[new].valid_from
    assert historical[old].source == "standup"
    with pytest.raises(KeyError):
        update_fact(old, "Other", "review", True)
    with pytest.raises(KeyError):
        update_fact(999, "Other", "review", True)


# Verify concurrent deadline writes.
def test_concurrent_deadline_writes():
    barrier = Barrier(2)

    # Save a deadline from a concurrent worker.
    def write(value):
        barrier.wait(timeout=5)
        return add_fact("Billing API", "deadline", value, "standup")

    with ThreadPoolExecutor(max_workers=2) as pool:
        ids = set(pool.map(write, ["18 Dec", "20 Dec"]))
    current = list_facts()
    history = list_facts(True)
    assert len(current) == 1
    assert len(history) == 2
    assert {f.id for f in history} == ids
    assert sum(f.valid_to is not None for f in history) == 1


# Verify blank fields rollback.
@pytest.mark.parametrize("index", range(4))
def test_blank_fields_rollback(index):
    fields = ["Asha", "owns", "Billing API", "standup"]
    fields[index] = "  "
    with pytest.raises(ValueError):
        add_fact(*fields, is_node=True)
    with connect() as db:
        assert db.execute("SELECT count(*) FROM nodes").fetchone()[0] == 0
    assert list_facts(True) == []


# Verify forget removes only orphan nodes and fts.
def test_forget_removes_only_orphan_nodes_and_fts():
    old = add_fact("Asha", "status", "away", "note")
    new = add_fact("Asha", "status", "back", "note")
    edge = add_fact("Asha", "owns", "Billing API", "note", True)
    assert forget(edge)
    assert forget(new)
    with connect() as db:
        assert [tuple(row) for row in db.execute("SELECT name FROM nodes")] == [("Asha",)]
        assert [tuple(row) for row in db.execute("SELECT rowid, name FROM nodes_fts")] == [(list_facts(True)[0].src, "asha")]
    assert forget(old)
    with connect() as db:
        assert db.execute("SELECT count(*) FROM nodes").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM nodes_fts").fetchone()[0] == 0


# Verify normalizes relation and trims.
def test_normalizes_relation_and_trims():
    add_fact(" Billing API ", "Depends On", " Auth Service ", " design ", True)
    fact, = list_facts()
    assert (fact.subject, fact.rel, fact.object, fact.source) == (
        "Billing API", "depends_on", "Auth Service", "design"
    )


# Verify unicode names share identity.
def test_unicode_names_share_identity():
    old = add_fact("Élodie", "deadline", "18 Dec", "standup")
    new = add_fact("élodie", "deadline", "20 Dec", "review")
    assert [f.id for f in list_facts()] == [new]
    history = list_facts(True)
    assert {f.id for f in history} == {old, new}
    assert {f.src for f in history} == {history[0].src}
    assert {f.subject for f in history} == {"Élodie"}
    assert add_fact("ÉLODIE", "deadline", "20 Dec", "duplicate") == new
    assert add_fact("E\u0301lodie", "deadline", "20 Dec", "duplicate") == new

    edge = add_fact("Élodie", "owns", "Straße", "review", True)
    assert add_fact("élodie", "owns", "STRASSE", "duplicate", True) == edge
    with connect() as db:
        assert db.execute("SELECT count(*) FROM nodes").fetchone()[0] == 2
        assert db.execute("SELECT count(*) FROM nodes_fts").fetchone()[0] == 2
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("INSERT INTO nodes(type, name) VALUES ('entity', 'ÉLODIE')")


# Verify alias identity.
def test_alias_identity():
    from cg.store import add_alias, resolve_entity, set_node_type

    add_fact("Billing API", "status", "planned", "standup")
    node_id = resolve_entity("billing api")
    add_alias(node_id, "Billing")
    add_alias(node_id, "billing")
    add_alias(node_id, "Straße")
    set_node_type(node_id, "project")
    add_fact("BILLING", "deadline", "20 Dec", "review")
    assert {fact.src for fact in list_facts()} == {node_id}
    assert resolve_entity("STRASSE") == node_id
    assert resolve_entity("unknown") is None
    with connect() as db:
        node = db.execute("SELECT type, aliases FROM nodes WHERE id = ?", (node_id,)).fetchone()
        assert node["type"] == "project"
        assert json.loads(node["aliases"]) == ["Billing", "Straße"]
        assert db.execute(
            "SELECT rowid FROM nodes_fts WHERE nodes_fts MATCH ?", ("Billing",)
        ).fetchone()[0] == node_id


# Verify alias collision.
def test_alias_collision():
    from cg.store import AmbiguousEntityError, add_alias, resolve_entity

    for name in ("Billing API", "Payments API"):
        add_fact(name, "status", "planned", "standup")
        add_alias(resolve_entity(name), "API")
    before = list_facts(True)
    with pytest.raises(AmbiguousEntityError) as error:
        resolve_entity("API")
    assert set(error.value.candidates) == {"Billing API", "Payments API"}
    with pytest.raises(AmbiguousEntityError):
        add_fact("New developer", "owns", "API", "standup", True)
    assert resolve_entity("New developer") is None
    assert list_facts(True) == before
    with pytest.raises(AmbiguousEntityError):
        add_fact("API", "status", "done", "review")
    assert list_facts(True) == before


# Verify exact name precedes alias.
def test_exact_name_precedes_alias():
    from cg.store import add_alias, resolve_entity

    add_fact("Billing", "status", "planned", "standup")
    add_fact("Billing API", "status", "planned", "standup")
    billing_id = resolve_entity("Billing")
    add_alias(resolve_entity("Billing API"), "Billing")
    assert resolve_entity("BILLING") == billing_id


# Verify demo fixture.
def test_demo_fixture():
    from seed import seed_demo

    assert seed_demo() is True
    facts = list_facts(True)
    assert len(facts) == 30
    assert len(facts) > len(list_facts())
    fixture = json.loads((Path(__file__).resolve().parents[1] / "cg/assets/data/demo.json").read_text())
    assert len(fixture["questions"]) == 15
    triples = {(f.subject, f.rel, f.object) for f in list_facts()}
    for question in fixture["questions"]:
        expected = question["expected"]
        assert (expected["subject"], expected["relation"], expected["object"]) in triples
    assert seed_demo() is False
    assert list_facts(True) == facts
    assert forget(facts[0].id)
    assert seed_demo() is False
    assert len(list_facts(True)) == 29



# Verify seed rollback.
def test_seed_rollback(tmp_path, monkeypatch):
    import seed

    fixture = json.loads(seed.FIXTURE_PATH.read_text())
    fixture["aliases"].append({"name": "Missing entity", "alias": "Missing"})
    invalid = tmp_path / "invalid.json"
    invalid.write_text(json.dumps(fixture))
    with monkeypatch.context() as patch:
        patch.setattr(seed, "FIXTURE_PATH", invalid)
        with pytest.raises(KeyError):
            seed.seed_demo()
    assert list_facts(True) == []
    with connect() as db:
        assert db.execute("SELECT count(*) FROM nodes").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM nodes_fts").fetchone()[0] == 0
    assert seed.seed_demo() is True
    assert len(list_facts(True)) == 30


# Verify seed concurrent.
def test_seed_concurrent():
    from seed import seed_demo

    barrier = Barrier(2)

    # Run demo seeding from a concurrent worker.
    def seed_once():
        barrier.wait(timeout=5)
        return seed_demo()

    with ThreadPoolExecutor(max_workers=2) as pool:
        calls = [pool.submit(seed_once) for _ in range(2)]
        assert sorted(call.result() for call in calls) == [False, True]
    assert len(list_facts(True)) == 30


# Verify out of range fact id is unknown.
@pytest.mark.parametrize("fact_id", [-(2**63)-1, 2**63])
def test_out_of_range_fact_id_is_unknown(fact_id):
    add_fact("Billing API", "deadline", "20 Dec", "meeting")
    before = list_facts(True)
    with pytest.raises(KeyError):
        update_fact(fact_id, "22 Dec", "review")
    assert forget(fact_id) is False
    assert list_facts(True) == before


# Verify relation acronym and repeated underscores.
def test_relation_acronym_and_repeated_underscores():
    fact = add_fact("Main", "HTTPServer__Status", "online", "meeting")
    with connect() as db:
        assert db.execute("SELECT rel FROM facts WHERE id = ?", (fact,)).fetchone()[0] == "http_server_status"
