import os
from collections import Counter
from types import SimpleNamespace

import pytest

import bench
from benchmark.dataset import build_dataset, render_notes, text_search


# Verify nested dataset and labels.
def test_nested_dataset_and_labels():
    small, medium, large = [build_dataset(size) for size in (50, 150, 1000)]
    assert [len(small), len(medium), len(large)] == [50, 150, 1000]
    assert small == medium[:50] == large[:50] == build_dataset(50)
    questions = bench.load_questions()
    assert len(questions) == len({q for q, _ in questions}) == 40
    assert all(expected and expected in render_notes(small) for _, expected in questions)


# Verify text search budget ranking and whole chunks.
def test_text_search_budget_ranking_and_whole_chunks():
    notes = render_notes(build_dataset(1000))
    result = text_search(notes, "What is Atlas API deadline?", 500)
    assert len(result) <= 2000
    assert "Atlas API" in result.splitlines()[0]
    assert all(line in notes.splitlines() for line in result.splitlines())
    assert text_search(notes, "Atlas API", 0) == ""


# Verify score.
def test_score():
    assert bench.score("20 Dec", "20 Dec")
    assert not bench.score("18 Dec", "20 Dec")


# Verify run all methods isolated.
def test_run_all_methods_isolated(monkeypatch, tmp_path):
    calls = []
    budgets = []
    original_db = os.environ["CG_DB"]
    graph = bench.get_context
    search = bench.text_search

    # Record the graph retrieval budget.
    def graph_context(question, max_tokens):
        budgets.append(("graph", max_tokens))
        return graph(question, max_tokens)

    # Record the lexical search budget.
    def lexical_context(notes, question, max_tokens):
        budgets.append(("text", max_tokens))
        return search(notes, question, max_tokens)

    # Capture benchmark calls without running a model.
    def ask(context, question):
        assert os.environ["CG_DB"] != original_db
        calls.append((question, context))
        return "unknown", 12, 0.1

    monkeypatch.setattr(bench, "ask", ask)
    monkeypatch.setattr(bench, "get_context", graph_context)
    monkeypatch.setattr(bench, "text_search", lexical_context)
    rows = bench.run_benchmark(50)
    assert len(rows) == len(calls) == 120
    assert os.environ["CG_DB"] == original_db
    assert not os.path.exists(original_db)
    for method in ("full", "text", "graph"):
        assert [(row.question, row.expected) for row in rows if row.method == method] == bench.load_questions()
    assert Counter(budgets) == {("graph", 500): 40, ("text", 500): 40}
    full = render_notes(build_dataset(50))
    assert sum(context == full for _, context in calls) == 40
    assert all(row.input_tokens == 12 and row.model_seconds == 0.1 for row in rows)


# Verify ask fixed settings.
def test_ask_fixed_settings(monkeypatch):
    calls = []
    # Return a controlled model response for the test.
    def chat(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(message=SimpleNamespace(content="20 Dec"), prompt_eval_count=80)
    monkeypatch.setenv("CG_MODEL", "qwen3.5:9b")
    monkeypatch.setattr(bench, "chat", chat)
    answer, tokens, seconds = bench.ask("notes", "deadline?")
    assert answer == "20 Dec" and tokens == 80 and seconds >= 0
    assert calls[0]["model"] == "qwen3.5:9b"
    assert calls[0]["think"] is False
    assert calls[0]["options"]["temperature"] == 0
    assert calls[0]["options"]["num_ctx"] >= 32768
    assert calls[0]["options"]["num_predict"] <= 64
