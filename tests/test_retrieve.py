import json

import pytest

from cg.db import connect
from cg.retrieve import ContextResult, find_seeds, get_context, walk
from cg.store import add_alias, add_fact, resolve_entity, update_fact
from seed import FIXTURE_PATH, seed_demo


# Verify new deadline hides old one.
def test_new_deadline_hides_old_one():
    add_fact("Billing API", "deadline", "18 Dec", "a")
    add_fact("Billing API", "deadline", "20 Dec", "b")
    context = get_context("billing")
    assert "20 Dec" in context and "18 Dec" not in context


# Verify follows links.
def test_follows_links():
    add_fact("Asha", "owns", "Billing API", "a", is_node=True)
    add_fact("Billing API", "depends_on", "Auth Service", "a", is_node=True)
    assert "Auth Service" in get_context("What is Asha working on?")


# Verify respects budget.
def test_respects_budget():
    for i in range(50):
        add_fact("Billing API", "note", f"note number {i}", "a")
    assert len(get_context("billing", max_tokens=50)) <= 200
    assert get_context("billing", max_tokens=0) == ""
    with pytest.raises(ValueError):
        get_context("billing", max_tokens=-1)


# Verify odd input is safe.
def test_odd_input_is_safe():
    assert get_context('"; DROP TABLE nodes; -- AND (') == ""
    assert get_context("") == ""
    assert get_context("___") == ""


# Verify alias only fts search.
def test_alias_only_fts_search():
    fact = add_fact("Billing API", "status", "in review", "standup")
    node = resolve_entity("Billing API")
    add_alias(node, "Invoicing")
    with connect() as db:
        assert find_seeds(db, "Invoicing") == [node]
    result = get_context("Invoicing", explain=True)
    assert result.seed_ids == [node]
    assert [f.fact_id for f in result.facts] == [fact]


# Verify explanation path.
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


# Verify cycle and history.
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


# Verify busy node cap.
def test_busy_node_cap():
    for i in range(20):
        add_fact("Billing API", "note", f"note {i}", "meeting")
    add_fact("Billing API", "depends_on", "Auth Service", "design", is_node=True)
    status = add_fact("Auth Service", "status", "testing", "standup")
    result = get_context("Billing", explain=True)
    assert sum("Billing API |" in f.line for f in result.facts) <= 5
    assert status in {f.fact_id for f in result.facts}


# Verify oversized line skipped.
def test_oversized_line_skipped():
    deadline = add_fact("Billing API", "deadline", "20 Dec", "standup")
    add_fact("Billing API", "note", "x" * 1000, "standup")
    result = get_context("Billing", max_tokens=20, explain=True)
    assert [f.fact_id for f in result.facts] == [deadline]
    assert len(result.context) <= 80


# Verify empty explanation.
def test_empty_explanation():
    assert get_context("missing", explain=True) == ContextResult("", 0, [], [])


# Verify labelled questions.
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


# Verify path ties use seed rank then fact id.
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


# Verify unicode fts.
def test_unicode_fts():
    fact = add_fact("Straße", "status", "open", "a")
    assert [f.fact_id for f in get_context("Straße", explain=True).facts] == [fact]


# Verify unicode fts name and alias survive upgrade.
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


# Verify multiline fields fit budget as one line.
def test_multiline_fields_fit_budget_as_one_line():
    add_fact("Main\nOffice", "note", "Floor\r\nTwo", "meeting\u2028minutes")
    line = get_context("Main")
    assert len(line.splitlines()) == 1
    assert line.endswith(r"Main\nOffice | note | Floor\r\nTwo [meeting\u2028minutes]")
    assert get_context("Main", (len(line) - 1) // 4) == ""


# Verify populated malformed query and seed limit.
def test_populated_malformed_query_and_seed_limit():
    for index in range(5):
        add_fact(f"Group {index}", "status", "ready", "note")
    with connect() as db:
        assert find_seeds(db, 'Group" OR ( - ! :', 20) == [1, 2, 3]


# Verify fact incident to traversal boundary.
def test_fact_incident_to_traversal_boundary():
    edge_ids = [add_fact(src, "links", dst, "path", True)
                for src, dst in zip("ABC", "BCD")]
    add_fact("D", "status", "beyond boundary", "meeting")
    result = get_context("A", explain=True)
    assert {f.fact_id for f in result.facts} == set(edge_ids)
    assert next(f for f in result.facts if f.fact_id == edge_ids[-1]).path_fact_ids == edge_ids


# Verify exact entity beats similar names.
def test_exact_entity_beats_similar_names():
    add_fact("Atlas API", "owner", "Maya", "note", True)
    add_fact("Atlas API Sandbox 001", "owner", "Reviewer", "note", True)
    add_fact("Atlas API Sandbox 011", "status", "ready", "note")
    result = get_context("Who owns ATLAS API?", explain=True)
    assert result.seed_ids == [resolve_entity("Atlas API")]
    assert "Maya" in result.context


# Verify longest names and multiple mentions.
def test_longest_names_and_multiple_mentions():
    for name in ["Atlas", "Atlas API", "Atlas API Sandbox 001", "Billing API"]:
        add_fact(name, "status", "ready", "note")
    result = get_context("Compare Atlas API Sandbox 001 and Billing API", explain=True)
    assert result.seed_ids == [
        resolve_entity("Atlas API Sandbox 001"), resolve_entity("Billing API")
    ]


# Verify exact alias precedence and ambiguity.
def test_exact_alias_precedence_and_ambiguity():
    add_fact("Atlas API", "status", "ready", "note")
    add_fact("Billing API", "status", "blocked", "note")
    atlas = resolve_entity("Atlas API")
    billing = resolve_entity("Billing API")
    add_alias(atlas, "Billing API")
    add_alias(atlas, "API")
    add_alias(billing, "API")
    assert get_context("Billing API", explain=True).seed_ids == [billing]
    with connect() as con:
        assert find_seeds(con, "Who owns API?") == []


# Verify exact boundary and fts fallback.
def test_exact_boundary_and_fts_fallback():
    add_fact("Auth", "status", "ready", "note")
    add_fact("Author", "status", "blocked", "note")
    add_fact("Billing API", "status", "testing", "note")
    with connect() as con:
        assert find_seeds(con, "Author status") == [resolve_entity("Author")]
        assert find_seeds(con, "Billing") == [resolve_entity("Billing API")]


# Verify exact subject facts survive incoming distractors.
def test_exact_subject_facts_survive_incoming_distractors():
    owner = add_fact("Atlas API", "owner", "Maya", "note", True)
    for index in range(8):
        add_fact(f"Atlas API Sandbox {index}", "depends_on", "Atlas API", "note", True)
    result = get_context("Who owns Atlas API?", explain=True)
    assert owner in {fact.fact_id for fact in result.facts}
    assert result.seed_ids == [resolve_entity("Atlas API")]


@pytest.mark.parametrize("query", [
    "Who owns the project that Atlas API depends on?",
    "Who owns Atlas API's dependencies?",
    "Who is the owner of the dependency of Atlas API?",
    "Who owns the service that Atlas depends on?",
])
# Verify directed dependency queries return the two required facts.
def test_dependency_owner_returns_directed_evidence(query):
    dependency = add_fact("Atlas API", "depends_on", "Auth Service", "design", True)
    obsolete = add_fact("Auth Service", "owner", "Old Owner", "old", True)
    owner = update_fact(obsolete, "Maya", "meeting", True)
    add_alias(resolve_entity("Atlas API"), "Atlas")
    add_fact("Incoming Project", "depends_on", "Atlas API", "note", True)
    add_fact("Incoming Project", "owner", "Wrong Person", "note", True)
    add_fact("Atlas API", "owner", "Atlas Owner", "note", True)
    for index in range(8):
        add_fact(f"Sandbox {index}", "depends_on", "Auth Service", "note", True)
    result = get_context(query, explain=True)
    assert [fact.fact_id for fact in result.facts] == [dependency, owner]
    assert result.seed_ids == [resolve_entity("Atlas API")]
    assert result.facts[1].path_node_ids == [
        resolve_entity("Atlas API"), resolve_entity("Auth Service"), resolve_entity("Maya")
    ]
    assert result.facts[1].path_fact_ids == [dependency, owner]
    assert result.facts[1].distance == 1
    assert get_context(query) == result.context


# Verify direct owners take precedence and inverse ownership is a fallback.
def test_dependency_owner_inverse_and_multiple_dependencies():
    first = add_fact("Atlas API", "depends_on", "Auth Service", "design", True)
    inverse = add_fact("Maya", "owns", "Auth Service", "planning", True)
    second = add_fact("Atlas API", "depends_on", "Payments", "design", True)
    literal = add_fact("Payments", "owner", "Liam", "planning")
    add_fact("Wrong", "owns", "Payments", "old", True)
    result = get_context("Who owns the dependencies of Atlas API?", explain=True)
    assert [fact.fact_id for fact in result.facts] == [first, inverse, second, literal]
    assert result.facts[1].path_fact_ids == [first, inverse]
    assert result.facts[3].path_fact_ids == [second]


# Verify an incomplete or oversized path never returns a misleading partial answer.
def test_dependency_owner_requires_complete_current_bundle():
    dependency = add_fact("Atlas API", "depends_on", "Old Service", "design", True)
    add_fact("Old Service", "owner", "Old Owner", "note", True)
    update_fact(dependency, "New Service", "revision", True)
    add_fact("Atlas API", "owner", "Wrong Person", "note", True)
    query = "Who owns the project that Atlas API depends on?"
    assert get_context(query) == ""
    owner = add_fact("New Service", "owner", "Maya", "note", True)
    result = get_context(query, explain=True)
    assert len(result.facts) == 2 and result.facts[1].fact_id == owner
    assert get_context(query, max_tokens=(len(result.context) - 1) // 4) == ""
    assert get_context(query, max_tokens=0) == ""


# Verify ambiguous dependency subjects do not silently pick a project.
def test_dependency_owner_ambiguous_alias():
    for project in ("Atlas API", "Atlas UI"):
        add_fact(project, "depends_on", "Auth Service", "note", True)
        add_alias(resolve_entity(project), "Atlas")
    add_fact("Auth Service", "owner", "Maya", "note", True)
    assert get_context("Who owns the project that Atlas depends on?") == ""


# Verify a limited budget selects whole paths and deduplicates shared dependency evidence.
def test_dependency_owner_bundles_multiple_inverse_owners():
    dependency = add_fact("Atlas", "depends_on", "Auth", "design", True)
    first = add_fact("Maya", "owns", "Auth", "planning", True)
    second = add_fact("Liam", "owns", "Auth", "planning", True)
    query = "Who owns Atlas's dependencies?"
    result = get_context(query, explain=True)
    assert [fact.fact_id for fact in result.facts] == [dependency, first, second]
    assert result.context.count(f"#{dependency} ") == 1
    first_bundle = "\n".join(fact.line for fact in result.facts[:2])
    limited = get_context(query, max_tokens=(len(first_bundle) + 3) // 4, explain=True)
    assert [fact.fact_id for fact in limited.facts] == [dependency, first]
    assert limited.context == first_bundle


# Verify unrelated reverse-dependency questions retain the general search.
def test_reverse_dependency_question_uses_general_retrieval():
    incoming = add_fact("Other Project", "depends_on", "Atlas", "note", True)
    owner = add_fact("Other Project", "owner", "Maya", "note", True)
    result = get_context("Who owns the project that depends on Atlas?", explain=True)
    assert {incoming, owner} <= {fact.fact_id for fact in result.facts}


# Verify alias hints and direct facts remain within the character budget.
def test_direct_relation_with_alias_context():
    target = add_fact("Cold Chain Monitor", "status", "ready", "meeting")
    add_fact("Cold Chain Monitor", "deadline", "Friday", "meeting")
    add_alias(resolve_entity("Cold Chain Monitor"), "Chill Watch")
    result = get_context("Tell me the current state of Chill Watch.", explain=True)
    assert [fact.fact_id for fact in result.facts] == [target]
    assert result.resolved_entities == {"Chill Watch": "Cold Chain Monitor"}
    assert result.context.startswith("Resolved entity: Chill Watch refers to Cold Chain Monitor")
    assert result.estimated_tokens == (len(result.context) + 3) // 4
    assert get_context("Tell me the current state of Chill Watch.", 1) == ""


# Verify a task-owner question returns the task link and its owner's fact together.
def test_task_owner_evidence():
    task = add_fact("Release", "has_task", "Checklist", "planning", True)
    owner = add_fact("Checklist", "owner", "Maya", "planning", True)
    add_fact("Release", "owner", "Sam", "planning", True)
    result = get_context("Who is responsible for Release's tasks?", explain=True)
    assert [fact.fact_id for fact in result.facts] == [task, owner]
    assert result.facts[1].path_fact_ids == [task, owner]
