import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter
from types import ModuleType

from bench import OPTIONS, PROMPT, ask
from cg.db import normalize_name
from cg.extract import model_name
from cg.retrieve import get_context
from cg.store import add_alias, add_fact, resolve_entity


FIXTURE = Path(__file__).with_name("holdout.json")
ROOT = Path(__file__).resolve().parents[1]
REVISIONS = {"original": "013258d", "exact_only": "6034601"}


# Load the frozen retrieval code from an earlier local commit for a fair comparison.
def historical_retriever(label: str, revision: str):
    source = subprocess.check_output(
        ["git", "show", f"{revision}:cg/retrieve.py"], cwd=ROOT, text=True
    )
    module = ModuleType(f"holdout_{label}")
    sys.modules[module.__name__] = module
    exec(compile(source, f"cg/retrieve.py@{revision}", "exec"), module.__dict__)
    return module.get_context


# Save raw evidence and answer results after each model request.
def save_results(path: Path, payload: dict):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    temporary.replace(path)


# Check whether every expected answer value appears; final answers are reviewed manually.
def answer_matches(answer: str, expected: list[str]) -> bool:
    normalized = normalize_name(answer.strip())
    return all(normalize_name(value) in normalized for value in expected)


# Compare three retrieval versions against the same newly authored graph and gold facts.
def evaluate(output: Path, run_answers: bool = False, fixture_path: Path = FIXTURE, current_only: bool = False):
    fixture = json.loads(fixture_path.read_text())
    retrievers = {} if current_only else {
        label: historical_retriever(label, revision) for label, revision in REVISIONS.items()
    }
    retrievers["current"] = get_context
    metadata = {
        "fixture_sha256": hashlib.sha256(fixture_path.read_bytes()).hexdigest(),
        "historical_revisions": {} if current_only else REVISIONS,
        "current_retrieval_sha256": hashlib.sha256((ROOT / "cg/retrieve.py").read_bytes()).hexdigest(),
        "fact_statements": len(fixture["facts"]),
        "questions": len(fixture["cases"]),
        "model_questions": sum(case["model"] for case in fixture["cases"]) if run_answers else 0,
        "estimated_context_budget": 500,
        "model": model_name() if run_answers else None,
        "embedding_model": os.getenv("CG_EMBED_MODEL"),
        "model_options": OPTIONS if run_answers else None,
        "model_prompt": PROMPT if run_answers else None,
    }
    payload = {"metadata": metadata, "retrieval": [], "answers": []}
    original_db = os.environ.get("CG_DB")
    with TemporaryDirectory(prefix="pgraph-holdout-") as directory:
        os.environ["CG_DB"] = str(Path(directory) / "holdout.db")
        try:
            ids = {
                (f["subject"], f["rel"], f["obj"]): add_fact(**f)
                for f in fixture["facts"]
            }
            for name, alias in fixture["aliases"]:
                add_alias(resolve_entity(name), alias)
            contexts = {}
            for case in fixture["cases"]:
                gold_ids = {ids[tuple(triple)] for triple in case["evidence"]}
                for label, retrieve in retrievers.items():
                    start = perf_counter()
                    result = retrieve(case["question"], explain=True)
                    elapsed = perf_counter() - start
                    returned = {fact.fact_id for fact in result.facts}
                    contexts[(case["id"], label)] = result.context
                    payload["retrieval"].append({
                        "id": case["id"], "category": case["category"], "question": case["question"],
                        "version": label, "expected": case["expected"],
                        "gold_fact_ids": sorted(gold_ids), "returned_fact_ids": sorted(returned),
                        "complete_evidence": gold_ids <= returned if gold_ids else None,
                        "estimated_tokens": result.estimated_tokens, "retrieval_seconds": elapsed,
                        "context": result.context,
                    })
            save_results(output, payload)
            for label in retrievers:
                rows = [r for r in payload["retrieval"]
                        if r["version"] == label and r["complete_evidence"] is not None]
                print(label, sum(r["complete_evidence"] for r in rows), "/", len(rows), flush=True)

            if run_answers:
                answer_versions = ("current",) if current_only else ("original", "current")
                for case in fixture["cases"]:
                    if not case["model"]:
                        continue
                    for label in answer_versions:
                        answer, tokens, elapsed = ask(contexts[(case["id"], label)], case["question"])
                        payload["answers"].append({
                            "id": case["id"], "category": case["category"], "question": case["question"],
                            "expected": case["expected"], "version": label, "answer": answer,
                            "input_tokens": tokens, "seconds": elapsed,
                            "raw_match": answer_matches(answer, case["expected"]),
                            "adjudicated_correct": None,
                        })
                        save_results(output, payload)
                        print(f"{len(payload['answers'])}/{metadata['model_questions'] * len(answer_versions)} "
                              f"{case['id']} {label}: {answer!r}", flush=True)
        finally:
            if original_db is None:
                os.environ.pop("CG_DB", None)
            else:
                os.environ["CG_DB"] = original_db


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run a frozen independent holdout comparison.")
    parser.add_argument("--answers", action="store_true", help="Also evaluate preselected model questions.")
    parser.add_argument("--fixture", type=Path, default=FIXTURE, help="Evaluate a separate labelled fixture.")
    parser.add_argument("--current-only", action="store_true", help="Skip historical retrieval and model calls.")
    parser.add_argument("--output", type=Path, default=Path(__file__).with_name("holdout-results.json"))
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Output already exists; preserve the previous run and choose another path.")
    evaluate(args.output, args.answers, args.fixture, args.current_only)
