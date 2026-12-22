import hashlib
import json
import math
import os
from typing import NamedTuple

from httpx import HTTPError
from ollama import Client, ResponseError

from cg.db import connect


class Document(NamedTuple):
    kind: str
    id: int
    text: str
    digest: str


# Describe current entities and facts for the semantic index.
def _documents(db) -> list[Document]:
    documents = []
    for row in db.execute("SELECT id, name, type, aliases FROM nodes ORDER BY id"):
        text = f"{row['name']} ({row['type']}) " + " ".join(json.loads(row["aliases"]))
        documents.append(Document("node", row["id"], text, hashlib.sha256(text.encode()).hexdigest()))
    for row in db.execute(
        """SELECT f.id, s.name AS subject, f.rel, COALESCE(d.name,f.value) AS object
           FROM facts f JOIN nodes s ON s.id=f.src LEFT JOIN nodes d ON d.id=f.dst
           WHERE f.valid_to IS NULL ORDER BY f.id"""
    ):
        text = f"{row['subject']} {row['rel'].replace('_', ' ')} {row['object']}"
        documents.append(Document("fact", row["id"], text, hashlib.sha256(text.encode()).hexdigest()))
    return documents


# Load the model's identity so vectors from different model versions never mix.
def _model_identity(client: Client, name: str) -> str:
    qualified = name if ":" in name.rsplit("/", 1)[-1] else f"{name}:latest"
    for item in client.list().models:
        if item.model in {name, qualified}:
            if not item.digest:
                break
            return f"{item.model}@{item.digest}"
    raise ValueError(f"Embedding model {name!r} is not installed in Ollama")


# Read cached vectors and their document fingerprints.
def _cached(db, model: str) -> dict:
    result = {}
    for kind in ("node", "fact"):
        for row in db.execute(
            f"SELECT {kind}_id, content_hash, vector FROM {kind}_embeddings WHERE model=?", (model,)
        ):
            result[(kind, row[0])] = (row[1], json.loads(row[2]))
    return result


# Produce normalized vectors using the local model's query/document prefixes.
def _embed(client: Client, model: str, texts: list[str], *, query: bool = False) -> list[list[float]]:
    prefix = "search_query: " if query else "search_document: "
    vectors = client.embed(model=model, input=[prefix + text for text in texts]).embeddings
    if len(vectors) != len(texts):
        raise ValueError("Embedding response length did not match the request")
    normalized = []
    for vector in vectors:
        length = math.sqrt(sum(x * x for x in vector))
        if not length or not math.isfinite(length):
            raise ValueError("Invalid embedding vector")
        normalized.append([x / length for x in vector])
    return normalized


# Refresh a bounded batch of missing or changed documents without holding a lock during inference.
def _refresh(client: Client, name: str, identity: str, limit: int) -> int:
    with connect() as db:
        db.execute("BEGIN")
        documents = _documents(db)
        cached = _cached(db, identity)
    stale = [doc for doc in documents
             if cached.get((doc.kind, doc.id), (None,))[0] != doc.digest][:limit]
    if not stale:
        return 0
    vectors = _embed(client, name, [doc.text for doc in stale])
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        current = {(doc.kind, doc.id): doc.digest for doc in _documents(db)}
        db.execute("DELETE FROM fact_embeddings WHERE fact_id IN (SELECT id FROM facts WHERE valid_to IS NOT NULL)")
        for doc, vector in zip(stale, vectors):
            if current.get((doc.kind, doc.id)) != doc.digest:
                continue
            db.execute(
                f"""INSERT INTO {doc.kind}_embeddings({doc.kind}_id, model, content_hash, vector)
                    VALUES (?, ?, ?, ?) ON CONFLICT({doc.kind}_id) DO UPDATE SET
                    model=excluded.model, content_hash=excluded.content_hash, vector=excluded.vector""",
                (doc.id, identity, doc.digest, json.dumps(vector)),
            )
    return len(stale)


# Build or refresh the complete index on explicit request.
def reindex() -> int:
    name = os.getenv("CG_EMBED_MODEL", "nomic-embed-text")
    client = Client(timeout=60.0)
    identity = _model_identity(client, name)
    count = 0
    while refreshed := _refresh(client, name, identity, 64):
        count += refreshed
    return count


# Find semantically related current entities and facts when embeddings are enabled.
def semantic_candidates(query: str) -> tuple[list[int], list[int]]:
    name = os.getenv("CG_EMBED_MODEL")
    if not name or not query.strip():
        return [], []
    try:
        client = Client(timeout=15.0)
        identity = _model_identity(client, name)
        _refresh(client, name, identity, 64)
        query_vector = _embed(client, name, [query], query=True)[0]
        with connect() as db:
            db.execute("BEGIN")
            documents = _documents(db)
            cached = _cached(db, identity)
        candidates = {"node": [], "fact": []}
        for doc in documents:
            data = cached.get((doc.kind, doc.id))
            if not data or data[0] != doc.digest or len(data[1]) != len(query_vector):
                continue
            score = sum(a * b for a, b in zip(query_vector, data[1]))
            if score >= 0.50:
                candidates[doc.kind].append((score, doc.id))
        return tuple([
            item_id for _, item_id in sorted(candidates[kind], key=lambda item: (-item[0], item[1]))[:10]
        ] for kind in ("node", "fact"))
    except (ConnectionError, ResponseError, HTTPError, ValueError):
        return [], []
