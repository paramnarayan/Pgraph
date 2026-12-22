from concurrent.futures import ThreadPoolExecutor
import sqlite3
from threading import Barrier

import pytest

from cg.db import connect
from cg.store import add_fact, forget, list_facts, update_fact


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


def test_multi_value_owns():
    first = add_fact("Asha", "owns", "Billing API", "standup", is_node=True)
    second = add_fact("Asha", "owns", "Auth Service", "standup", is_node=True)
    assert {f.id for f in list_facts()} == {first, second}
    assert add_fact("asha", " owns ", "billing api", "other", is_node=True) == first
    records = list_facts()
    assert {f.object for f in records} == {"Billing API", "Auth Service"}
    assert all(f.subject == "Asha" and f.dst is not None for f in records)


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


def test_concurrent_deadline_writes():
    barrier = Barrier(2)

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


@pytest.mark.parametrize("index", range(4))
def test_blank_fields_rollback(index):
    fields = ["Asha", "owns", "Billing API", "standup"]
    fields[index] = "  "
    with pytest.raises(ValueError):
        add_fact(*fields, is_node=True)
    with connect() as db:
        assert db.execute("SELECT count(*) FROM nodes").fetchone()[0] == 0
    assert list_facts(True) == []


def test_forget_removes_only_orphan_nodes_and_fts():
    old = add_fact("Asha", "status", "away", "note")
    new = add_fact("Asha", "status", "back", "note")
    edge = add_fact("Asha", "owns", "Billing API", "note", True)
    assert forget(edge)
    assert forget(new)
    with connect() as db:
        assert [tuple(row) for row in db.execute("SELECT name FROM nodes")] == [("Asha",)]
        assert [tuple(row) for row in db.execute("SELECT rowid, name FROM nodes_fts")] == [(list_facts(True)[0].src, "Asha")]
    assert forget(old)
    with connect() as db:
        assert db.execute("SELECT count(*) FROM nodes").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM nodes_fts").fetchone()[0] == 0


def test_normalizes_relation_and_trims():
    add_fact(" Billing API ", "Depends On", " Auth Service ", " design ", True)
    fact, = list_facts()
    assert (fact.subject, fact.rel, fact.object, fact.source) == (
        "Billing API", "depends_on", "Auth Service", "design"
    )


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
