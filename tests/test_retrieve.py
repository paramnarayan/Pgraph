import json

import pytest

from cg.db import connect
from cg.retrieve import ContextResult, find_seeds, get_context, walk
from cg.store import add_alias, add_fact, resolve_entity, update_fact
from seed import FIXTURE_PATH, seed_demo


def test_new_deadline_hides_old_one():
    add_fact("Billing API", "deadline", "18 Dec", "a")
    add_fact("Billing API", "deadline", "20 Dec", "b")
    context = get_context("billing")
    assert "20 Dec" in context and "18 Dec" not in context


def test_follows_links():
    add_fact("Asha", "owns", "Billing API", "a", is_node=True)
    add_fact("Billing API", "depends_on", "Auth Service", "a", is_node=True)
    assert "Auth Service" in get_context("What is Asha working on?")


def test_respects_budget():
    for i in range(50):
        add_fact("Billing API", "note", f"note number {i}", "a")
    assert len(get_context("billing", max_tokens=50)) <= 200
    assert get_context("billing", max_tokens=0) == ""
    with pytest.raises(ValueError):
        get_context("billing", max_tokens=-1)


def test_odd_input_is_safe():
    assert get_context('"; DROP TABLE nodes; -- AND (') == ""
    assert get_context("") == ""
    assert get_context("___") == ""


def test_alias_only_fts_search():
    fact = add_fact("Billing API", "status", "in review", "standup")
    node = resolve_entity("Billing API")
    add_alias(node, "Invoicing")
    with connect() as db:
        assert find_seeds(db, "Invoicing") == [node]
    result = get_context("Invoicing", explain=True)
    assert result.seed_ids == [node]
    assert [f.fact_id for f in result.facts] == [fact]


def test_explanation_path():
    first = add_fact("Asha", "owns", "Billing API", "a", is_node=True)
    second = add_fact("Billing API", "depends_on", "Auth Service", "b", is_node=True)
    deadline = add_fact("Auth Service", "deadline", "19 Dec", "c")
    result = get_context("Asha", explain=True)
    nodes = [resolve_entity(name) for name in ("Asha", "Billing API", "Auth Service")]
    assert result.seed_ids == nodes[:1]
    facts = {fact.fact_id: fact for fact in result.facts}
    assert facts[deadline].distance == 2
    assert facts[deadline].path_node_ids == nodes
    assert facts[deadline].path_fact_ids == [first, second]
    assert facts[second].distance == 1
    assert facts[second].path_node_ids == nodes
    assert facts[second].path_fact_ids == [first, second]
    assert facts[first].match_score == 1
    assert result.context == "\n".join(f.line for f in result.facts)
    assert result.estimated_tokens == (len(result.context) + 3) // 4
    with connect() as db:
        assert walk(db, nodes[:1]) == dict(zip(nodes, range(3)))
        assert walk(db, []) == {}


def test_cycle_and_history():
    expired = add_fact("Asha", "owner", "Old Team", "a", is_node=True)
    first = update_fact(expired, "Billing API", "b", is_node=True)
    second = add_fact("Billing API", "depends_on", "Auth Service", "b", is_node=True)
    third = add_fact("Auth Service", "reports_to", "Asha", "c", is_node=True)
    add_fact("Old Team", "status", "retired", "d")
    result = get_context("Asha", explain=True)
    assert {f.fact_id for f in result.facts} == {first, second, third}
    assert len(result.facts) == 3
    assert all(expired not in f.path_fact_ids for f in result.facts)
    assert "Old Team" not in result.context


def test_busy_node_cap():
    for i in range(20):
        add_fact("Billing API", "note", f"note {i}", "meeting")
    add_fact("Billing API", "depends_on", "Auth Service", "design", is_node=True)
    status = add_fact("Auth Service", "status", "testing", "standup")
    result = get_context("Billing", explain=True)
    assert sum("Billing API |" in f.line for f in result.facts) <= 5
    assert status in {f.fact_id for f in result.facts}


def test_oversized_line_skipped():
    deadline = add_fact("Billing API", "deadline", "20 Dec", "standup")
    add_fact("Billing API", "note", "x" * 1000, "standup")
    result = get_context("Billing", max_tokens=20, explain=True)
    assert [f.fact_id for f in result.facts] == [deadline]
    assert len(result.context) <= 80


def test_empty_explanation():
    assert get_context("missing", explain=True) == ContextResult("", 0, [], [])


def test_labelled_questions():
    seed_demo()
    questions = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))["questions"]
    misses = []
    for question in questions:
        expected = question["expected"]
        triple = " | ".join(expected[key] for key in ("subject", "relation", "object"))
        context = get_context(question["query"])
        assert len(context) <= 2000
        if not any(f" {triple} [" in line for line in context.splitlines()):
            misses.append(question["query"])
    assert len(questions) == 15
    assert len(misses) <= 2, misses


def test_path_ties_use_seed_rank_then_fact_id():
    first = add_fact("Zeta", "owns", "Shared", "a", is_node=True)
    add_fact("Zeta", "depends_on", "Shared", "b", is_node=True)
    add_fact("Beta", "owns", "Shared", "c", is_node=True)
    deadline = add_fact("Shared", "deadline", "Tomorrow", "d")
    result = get_context("Zeta Beta", explain=True)
    assert result.seed_ids == [resolve_entity("Zeta"), resolve_entity("Beta")]
    fact = next(f for f in result.facts if f.fact_id == deadline)
    assert fact.path_node_ids == [resolve_entity("Zeta"), resolve_entity("Shared")]
    assert fact.path_fact_ids == [first]
    assert fact.distance == 1


def test_unicode_fts():
    fact = add_fact("Straße", "status", "open", "a")
    assert [f.fact_id for f in get_context("Straße", explain=True).facts] == [fact]


def test_unicode_fts_name_and_alias_survive_upgrade():
    fact = add_fact("Straße", "status", "open", "meeting")
    node = resolve_entity("Straße")
    add_alias(node, "Gru\u0308ße")
    for query in ["STRASSE", "GRÜSSE"]:
        assert [f.fact_id for f in get_context(query, explain=True).facts] == [fact]
    # Restore a pre-migration row with the original, unnormalized FTS text.
    with connect() as db:
        db.execute("PRAGMA user_version = 0")
        db.execute("UPDATE nodes_fts SET name = 'Straße', aliases = 'Grüße'")
    assert "Straße | status" in get_context("GRÜSSE")


def test_multiline_fields_fit_budget_as_one_line():
    add_fact("Main\nOffice", "note", "Floor\r\nTwo", "meeting\u2028minutes")
    line = get_context("Main")
    assert len(line.splitlines()) == 1
    assert line.endswith(r"Main\nOffice | note | Floor\r\nTwo [meeting\u2028minutes]")
    assert get_context("Main", (len(line) - 1) // 4) == ""


def test_populated_malformed_query_and_seed_limit():
    for index in range(5):
        add_fact(f"Group {index}", "status", "ready", "note")
    with connect() as db:
        assert find_seeds(db, 'Group" OR ( - ! :', 20) == [1, 2, 3]


def test_fact_incident_to_traversal_boundary():
    edge_ids = [add_fact(src, "links", dst, "path", True)
                for src, dst in zip("ABC", "BCD")]
    add_fact("D", "status", "beyond boundary", "meeting")
    result = get_context("A", explain=True)
    assert {f.fact_id for f in result.facts} == set(edge_ids)
    assert next(f for f in result.facts if f.fact_id == edge_ids[-1]).path_fact_ids == edge_ids
