from fastapi.testclient import TestClient
import pytest

import api
from cg import extract, store


client = TestClient(api.app)


# Verify fact lifecycle.
def test_fact_lifecycle():
    created = client.post("/facts", json={
        "subject": "Orion", "relation": "deadline", "object": "Monday",
        "source": "meeting",
    })
    assert created.status_code == 200
    fact_id = created.json()["id"]
    updated = client.patch(f"/facts/{fact_id}", json={
        "object": "Tuesday", "source": "follow-up",
    })
    assert updated.status_code == 200
    new_id = updated.json()["id"]
    assert fact_id != new_id
    history = client.get("/facts", params={"include_history": True}).json()
    assert [(f["id"], f["object"], f["source"]) for f in history] == [
        (fact_id, "Monday", "meeting"), (new_id, "Tuesday", "follow-up"),
    ]
    assert history[0]["valid_to"] is not None
    assert history[1]["valid_to"] is None
    assert client.get("/facts").json() == [history[1]]
    assert client.patch(f"/facts/{fact_id}", json={
        "object": "Wednesday", "source": "note",
    }).status_code == 404
    assert client.delete("/facts/999").status_code == 404
    assert client.delete(f"/facts/{new_id}").json() == {"deleted": True}
    assert client.get("/facts").json() == []


# Verify context and graph.
def test_context_and_graph():
    old = store.add_fact("Orion", "owner", "Ava", "meeting", True)
    edge = store.add_fact("Orion", "owner", "Ben", "follow-up", True)
    scalar = store.add_fact("Orion", "deadline", "Tuesday", "meeting")
    store.set_node_type(store.resolve_entity("Orion"), "project")

    response = client.get("/context", params={"q": "Orion", "explain": True})
    assert response.status_code == 200
    result = response.json()
    assert {f["fact_id"] for f in result["facts"]} == {edge, scalar}
    paths = {f["fact_id"]: f for f in result["facts"]}
    orion = store.resolve_entity("Orion")
    ben = store.resolve_entity("Ben")
    assert paths[edge]["path_node_ids"] == [orion, ben]
    assert paths[edge]["path_fact_ids"] == [edge]
    assert result["seed_ids"] == [orion]
    assert client.get("/context", params={"q": "Orion"}).json() == {
        "context": result["context"],
    }
    assert client.get("/context", params={"q": "Orion", "max_tokens": -1}).status_code == 422
    assert client.get("/context", params={"q": ""}).json() == {"context": ""}

    graph = [element["data"] for element in client.get("/graph").json()]
    assert [element for element in graph if "source" in element] == [{
        "id": f"e{edge}", "source": str(orion), "target": str(ben), "label": "owner",
    }]
    assert {"id": str(orion), "label": "Orion", "type": "project"} in graph
    assert f"e{old}" not in {element["id"] for element in graph}


# Verify extraction is read only until approval.
def test_extraction_is_read_only_until_approval(monkeypatch):
    proposal = extract.ProposedFact(
        subject="Orion", relation="owner", object="Ben", object_is_entity=True,
    )
    monkeypatch.setattr(extract, "extract", lambda text: [proposal])
    response = client.post("/proposals", json={"text": "Ben owns Orion"})
    assert response.status_code == 200
    assert response.json() == {"facts": [proposal.model_dump()]}
    assert client.get("/facts").json() == []
    approved = client.post("/proposals/approve", json={
        "proposal": response.json()["facts"][0], "source": "meeting",
    })
    assert approved.status_code == 200
    facts = client.get("/facts").json()
    assert len(facts) == 1
    assert facts[0]["id"] == approved.json()["id"]
    assert facts[0]["object"] == "Ben"


# Verify ambiguous approval requires canonical name.
def test_ambiguous_approval_requires_canonical_name():
    store.add_fact("Alex Smith", "status", "active", "note")
    store.add_fact("Alex Jones", "status", "active", "note")
    for name in ("Alex Smith", "Alex Jones"):
        store.add_alias(store.resolve_entity(name), "Alex")
    body = {
        "proposal": {"subject": "Alex", "relation": "status",
                     "object": "away", "object_is_entity": False},
        "source": "meeting",
    }
    ambiguous = client.post("/proposals/approve", json=body)
    assert ambiguous.status_code == 409
    assert ambiguous.json()["detail"] == {
        "mention": "Alex", "candidates": ["Alex Jones", "Alex Smith"],
    }
    assert len(client.get("/facts", params={"include_history": True}).json()) == 2
    assert client.post("/proposals/approve", json={
        **body, "subject_name": "Other",
    }).status_code == 422
    approved = client.post("/proposals/approve", json={
        **body, "subject_name": "Alex Smith",
    })
    assert approved.status_code == 200
    assert any(f["subject"] == "Alex Smith" and f["object"] == "away"
               for f in client.get("/facts").json())


# Verify rejects invalid input.
@pytest.mark.parametrize(("route", "body"), [
    ("/facts", {"subject": " ", "relation": "status", "object": "on", "source": "note"}),
    ("/facts", {"subject": "Orion", "relation": "!!!", "object": "on", "source": "note"}),
    ("/facts", {"subject": "Orion", "relation": "status", "object": "on", "source": ""}),
    ("/proposals", {"text": "   "}),
    ("/proposals/approve", {"proposal": {"subject": "Orion"}, "source": "note"}),
])
def test_rejects_invalid_input(route, body):
    assert client.post(route, json=body).status_code == 422
    assert client.get("/facts").json() == []


# Verify model failure.
def test_model_failure(monkeypatch):
    # Simulate an unavailable model.
    def unavailable(text):
        raise extract.ExtractionError("Start Ollama and retry")

    monkeypatch.setattr(extract, "extract", unavailable)
    response = client.post("/proposals", json={"text": "Ben owns Orion"})
    assert response.status_code == 503
    assert response.json()["detail"] == "Start Ollama and retry"


# Verify malformed model response.
def test_malformed_model_response(monkeypatch):
    # Simulate an invalid model response.
    def malformed(text):
        return extract.ProposedFacts.model_validate_json("{}").facts

    monkeypatch.setattr(extract, "extract", malformed)
    response = client.post("/proposals", json={"text": "Ben owns Orion"})
    assert response.status_code == 502
    assert "invalid" in response.json()["detail"].lower()
    assert client.get("/facts").json() == []


# Verify home resolves relative to api module.
def test_home_resolves_relative_to_api_module(tmp_path, monkeypatch):
    module_dir = tmp_path / "module"
    (module_dir / "static").mkdir(parents=True)
    (module_dir / "static" / "index.html").write_text("<h1>Graph</h1>")
    monkeypatch.setattr(api, "__file__", str(module_dir / "api.py"))
    monkeypatch.chdir(tmp_path)
    response = client.get("/")
    assert response.status_code == 200
    assert "<h1>Graph</h1>" in response.text


# Verify home explorer.
def test_home_explorer():
    response = client.get("/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "<title>Pgraph</title>" in response.text
    assert '<label for="query">Search</label>' in response.text
    assert '<label for="budget">Token budget</label>' in response.text
    assert '>Propose facts</button>' in response.text
    assert 'src="/static/cytoscape.min.js"' in response.text
    asset = client.get("/static/cytoscape.min.js")
    assert asset.status_code == 200
    assert asset.headers["content-type"].startswith("text/javascript")


# Verify out of range fact id returns not found.
@pytest.mark.parametrize("fact_id", [-(2**63)-1, 2**63])
def test_out_of_range_fact_id_returns_not_found(fact_id):
    assert client.patch(f"/facts/{fact_id}", json={
        "object": "Wednesday", "source": "note",
    }).status_code == 404
    assert client.delete(f"/facts/{fact_id}").status_code == 404


# Verify graph has keyboard navigation affordance.
def test_graph_has_keyboard_navigation_affordance():
    html = client.get("/").text
    assert 'id="graph" role="img" tabindex="0"' in html
    assert 'aria-describedby="graph-controls"' in html
    assert 'id="graph-controls"' in html
    assert 'Arrow keys to pan' in html
    assert '+/− to zoom' in html


# Verify extraction transport timeout returns 503.
def test_extraction_transport_timeout_returns_503(monkeypatch):
    import httpx

    # Simulate a transport timeout.
    def timeout(transport, request):
        assert 0 < request.extensions["timeout"]["read"] <= 120
        raise httpx.ReadTimeout("model read timed out")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", timeout)
    assert client.post("/proposals", json={"text": "A note"}).status_code == 503


# Verify personal graph management updates canonical metadata and preserves fact IDs.
def test_entity_edit_and_export():
    fact = store.add_fact("Old Name", "deadline", "Friday", "meeting")
    node = store.resolve_entity("Old Name")
    assert client.get("/entities").json()[0]["name"] == "Old Name"
    response = client.patch(f"/entities/{node}", json={
        "name": "New Name", "type": "project", "aliases": ["Old Name", "NN"]
    })
    assert response.status_code == 200
    assert client.get("/facts").json()[0]["id"] == fact
    context = client.get("/context", params={"q": "When is NN due?"}).json()["context"]
    assert "NN refers to New Name" in context and "Friday" in context
    data = client.get("/export").json()
    assert data["nodes"][0]["aliases"] == ["Old Name", "NN"]
    assert data["facts"][0]["id"] == fact
    assert client.patch("/entities/9999", json={"name": "Missing", "type": "entity", "aliases": []}).status_code == 404
