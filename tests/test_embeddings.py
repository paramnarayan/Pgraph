from types import SimpleNamespace

from cg import embeddings
from cg.db import connect
from cg.retrieve import get_context
from cg.store import add_fact, forget, resolve_entity, update_fact


# Simulate a deterministic local embedding model without network requests.
class FakeClient:
    def __init__(self, **kw):
        pass

    def list(self):
        return SimpleNamespace(models=[SimpleNamespace(model="nomic-embed-text:latest", digest="test-digest")])

    def embed(self, model, input):
        vectors = [[1.0, 0.0] if any(word in value.lower() for word in ("invoice", "billing"))
                   else [0.0, 1.0] for value in input]
        return SimpleNamespace(embeddings=vectors)


# Verify semantic search, incremental updates and permanent deletion of cached vectors.
def test_semantic_index_refresh_and_forget(monkeypatch):
    monkeypatch.setenv("CG_EMBED_MODEL", "nomic-embed-text")
    monkeypatch.setattr(embeddings, "Client", FakeClient)
    old = add_fact("Invoice Hub", "status", "ready", "note")
    add_fact("Weather Station", "status", "testing", "note")
    result = get_context("billing", explain=True)
    assert old in {fact.fact_id for fact in result.facts}
    assert resolve_entity("Invoice Hub") in result.seed_ids
    active = update_fact(old, "blocked", "update")
    result = get_context("billing", explain=True)
    assert active in {fact.fact_id for fact in result.facts}
    assert old not in {fact.fact_id for fact in result.facts}
    forget(active)
    forget(old)
    with connect() as db:
        assert not db.execute("SELECT 1 FROM fact_embeddings WHERE fact_id IN (?,?)",
                              (old, active)).fetchone()


# Verify model outage leaves ordinary retrieval available.
def test_embedding_failure_falls_back(monkeypatch):
    class OfflineClient:
        def __init__(self, **kwargs):
            raise ConnectionError("offline")
    monkeypatch.setenv("CG_EMBED_MODEL", "nomic-embed-text")
    monkeypatch.setattr(embeddings, "Client", OfflineClient)
    fact = add_fact("Invoice Hub", "status", "ready", "note")
    assert fact in {f.fact_id for f in get_context("Invoice", explain=True).facts}
