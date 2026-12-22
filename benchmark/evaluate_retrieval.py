from dataclasses import asdict
import os
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory
from time import perf_counter

from bench import load_questions
from benchmark.dataset import PROJECTS, SIZES, build_dataset
from cg.retrieve import get_context
from cg.store import add_fact, resolve_entity


# Measure entity selection and complete evidence recall without calling an LLM.
def evaluate(size: int) -> dict:
    original_db = os.environ.get("CG_DB")
    with TemporaryDirectory() as directory:
        os.environ["CG_DB"] = str(Path(directory) / "evaluation.db")
        try:
            ids = {
                (fact.subject, fact.rel, fact.obj): add_fact(**asdict(fact))
                for fact in build_dataset(size)
            }
            exact_matches = evidence_hits = 0
            token_counts, extra_facts, latencies = [], [], []
            for index, (question, expected) in enumerate(load_questions()):
                project = PROJECTS[index // 4]
                kind = index % 4
                if kind == 3:
                    dependency = PROJECTS[(index // 4 + 1) % len(PROJECTS)]
                    gold = {ids[(project, "depends_on", dependency)],
                            ids[(dependency, "owner", expected)]}
                else:
                    relation = ("deadline", "owner", "status")[kind]
                    gold = {ids[(project, relation, expected)]}
                node = resolve_entity(project)
                start = perf_counter()
                result = get_context(question, explain=True)
                latencies.append((perf_counter() - start) * 1000)
                returned = {fact.fact_id for fact in result.facts}
                exact_matches += result.seed_ids == [node]
                evidence_hits += gold <= returned
                extra_facts.append(len(returned - gold))
                token_counts.append(result.estimated_tokens)
            return {
                "facts": size, "exact_seeds": exact_matches, "evidence_hits": evidence_hits,
                "mean_extra_facts": round(mean(extra_facts), 2),
                "mean_estimated_tokens": round(mean(token_counts), 1),
                "mean_retrieval_ms": round(mean(latencies), 2),
            }
        finally:
            if original_db is None:
                os.environ.pop("CG_DB", None)
            else:
                os.environ["CG_DB"] = original_db


if __name__ == "__main__":
    for size in SIZES:
        print(evaluate(size))
