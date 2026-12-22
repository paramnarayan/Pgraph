import argparse
from collections import Counter
import json
from pathlib import Path
import sys
from time import perf_counter

from pydantic import ValidationError

from cg.db import normalize_name
from cg.extract import ExtractionError, ProposedFact, approve, extract, model_name
from cg.store import AmbiguousEntityError, _normalize_relation, resolve_entity


NOTES = Path(__file__).parent / "tests" / "data" / "notes.json"


# Prompt for a canonical name when an alias is ambiguous.
def select_name(mention: str) -> str | None:
    try:
        resolve_entity(mention)
    except AmbiguousEntityError as error:
        print(f"Ambiguous entity {mention!r}. Choose a canonical name:")
        for candidate in error.candidates:
            print(f"  {candidate}")
        selected = input("Canonical name (blank to skip): ").strip()
        if not selected:
            raise ValueError("No name selected")
        return selected
    return None


# Show extracted proposals and save only approved facts.
def review(path: Path) -> None:
    for proposal in extract(path.read_text(encoding="utf-8")):
        print(f"{proposal.subject} | {proposal.relation} | {proposal.object}")
        object_kind = "entity" if proposal.object_is_entity else "literal"
        print(f"Object kind: {object_kind}")
        print(f"Source: {path}")
        if input("save? [y/N] ").strip().lower() != "y":
            continue
        try:
            subject_name = select_name(proposal.subject)
            object_name = select_name(proposal.object) if proposal.object_is_entity else None
            fact_id = approve(
                proposal, str(path), subject_name=subject_name, object_name=object_name
            )
        except ValueError as error:
            print(f"Skipped proposal: {error}", file=sys.stderr)
        else:
            print(f"Saved fact {fact_id}")


# Normalize a fact for evaluation.
def normalized_triple(fact: ProposedFact) -> tuple[str, str, str]:
    return (
        normalize_name(fact.subject),
        _normalize_relation(fact.relation),
        normalize_name(fact.object),
    )


# Compare model proposals against the labelled notes.
def evaluate() -> None:
    notes = json.loads(NOTES.read_text(encoding="utf-8"))
    total_expected = total_proposed = total_correct = 0
    elapsed = 0.0
    for note in notes:
        expected = Counter(
            normalized_triple(ProposedFact.model_validate(fact)) for fact in note["facts"]
        )
        start = perf_counter()
        proposals = extract(note["text"])
        elapsed += perf_counter() - start
        proposed = Counter(normalized_triple(fact) for fact in proposals)
        correct = (expected & proposed).total()
        total_correct += correct
        total_expected += expected.total()
        total_proposed += proposed.total()
        print(f"{note['id']}: {correct}/{expected.total()} correct", flush=True)
        for triple, count in (expected - proposed).items():
            print(f"  Missed ({count}): {triple}", flush=True)
        for triple, count in (proposed - expected).items():
            print(f"  Incorrect ({count}): {triple}", flush=True)
    precision = total_correct / total_proposed if total_proposed else 0
    recall = total_correct / total_expected if total_expected else 0
    print(f"Model: {model_name()}")
    print(f"Notes: {len(notes)}")
    print(f"Expected: {total_expected}; proposals: {total_proposed}; true positives: {total_correct}")
    print(f"Precision: {precision:.2%}; recall: {recall:.2%}")
    print(f"Elapsed extraction time: {elapsed:.3f} seconds")


# Parse the CLI arguments and run review or evaluation.
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path, nargs="?")
    parser.add_argument("--evaluate", action="store_true")
    args = parser.parse_args(argv)
    if args.evaluate == (args.path is not None):
        parser.error("Provide either a note file or --evaluate")
    try:
        if args.evaluate:
            evaluate()
        else:
            review(args.path)
    except (ExtractionError, ValidationError, OSError, EOFError) as error:
        print(f"Extraction failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
