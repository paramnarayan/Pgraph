"""Local HTTP interface for the shared context graph."""

from dataclasses import asdict
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, ValidationError

from cg import extract, retrieve, store
from cg.db import connect
from cg.extract import NonBlank, ProposedFact


app = FastAPI(title="Context Graph")


class NewFact(ProposedFact):
    source: NonBlank
    object_is_entity: bool = False


class FactUpdate(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    object: NonBlank
    source: NonBlank
    object_is_entity: bool = False


class ProposalRequest(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    text: NonBlank


class ApprovalRequest(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    proposal: ProposedFact
    source: NonBlank
    subject_name: NonBlank | None = None
    object_name: NonBlank | None = None


@app.exception_handler(store.AmbiguousEntityError)
async def ambiguous_entity(request: Request, error: store.AmbiguousEntityError):
    return JSONResponse(status_code=409, content={
        "detail": {"mention": error.name, "candidates": error.candidates},
    })


@app.exception_handler(ValueError)
async def invalid_value(request: Request, error: ValueError):
    return JSONResponse(status_code=422, content={"detail": str(error)})


@app.get("/facts")
def facts(include_history: bool = False):
    return [asdict(fact) for fact in store.list_facts(include_history)]


@app.post("/facts")
def create_fact(fact: NewFact):
    return {"id": store.add_fact(
        fact.subject, fact.relation, fact.object, fact.source, fact.object_is_entity
    )}


@app.patch("/facts/{fact_id}")
def update_fact(fact_id: int, fact: FactUpdate):
    try:
        return {"id": store.update_fact(
            fact_id, fact.object, fact.source, fact.object_is_entity
        )}
    except KeyError:
        raise HTTPException(status_code=404, detail="No such active fact") from None


@app.delete("/facts/{fact_id}")
def delete_fact(fact_id: int):
    if not store.forget(fact_id):
        raise HTTPException(status_code=404, detail="No such fact")
    return {"deleted": True}


@app.get("/context")
def context(q: str, max_tokens: Annotated[int, Query(ge=0)] = 500, explain: bool = False):
    result = retrieve.get_context(q, max_tokens, explain=explain)
    if isinstance(result, retrieve.ContextResult):
        return asdict(result)
    return {"context": result}


@app.get("/graph")
def graph():
    with connect() as db:
        db.execute("BEGIN")
        nodes = [
            {"data": {"id": str(row["id"]), "label": row["name"], "type": row["type"]}}
            for row in db.execute("SELECT id, name, type FROM nodes ORDER BY id")
        ]
        edges = [
            {"data": {"id": f"e{row['id']}", "source": str(row["src"]),
                      "target": str(row["dst"]), "label": row["rel"]}}
            for row in db.execute(
                """SELECT id, src, dst, rel FROM facts
                   WHERE dst IS NOT NULL AND valid_to IS NULL ORDER BY id"""
            )
        ]
    return nodes + edges


@app.post("/proposals")
def proposals(request: ProposalRequest):
    try:
        proposed = extract.extract(request.text)
    except extract.ExtractionError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except ValidationError as error:
        raise HTTPException(
            status_code=502, detail="The extraction model returned an invalid fact response"
        ) from error
    return {"facts": [fact.model_dump() for fact in proposed]}


@app.post("/proposals/approve")
def approve_proposal(request: ApprovalRequest):
    return {"id": extract.approve(
        request.proposal, request.source,
        subject_name=request.subject_name, object_name=request.object_name,
    )}


@app.get("/")
def home():
    index = Path(__file__).resolve().parent / "static" / "index.html"
    if not index.is_file():
        raise HTTPException(status_code=404, detail="Graph page is unavailable")
    return FileResponse(index)


@app.get("/static/cytoscape.min.js", include_in_schema=False)
def cytoscape_asset():
    asset = Path(__file__).resolve().parent / "static" / "cytoscape.min.js"
    return FileResponse(asset, media_type="text/javascript")
