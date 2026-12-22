from dataclasses import dataclass
from random import Random
import re

from cg.db import normalize_name

SEED = 20261222
SIZES = (50, 150, 1000)
PROJECTS = ("Atlas API", "Atlas UI", "Beacon API", "Beacon UI", "Cedar Core",
            "Cedar Edge", "Delta Core", "Delta Edge", "Ember API", "Ember UI")
OWNERS = ("Maya Rao", "Liam Chen", "Nora Patel", "Omar Ali", "Isha Shah",
          "Eva Kim", "Noah Singh", "Ava Bose", "Leo Das", "Zoe Roy")
STATUSES = ("blocked", "in progress", "ready", "in review", "paused",
            "deployed", "testing", "planned", "approved", "cancelled")


@dataclass(frozen=True)
class FactInput:
    subject: str
    rel: str
    obj: str
    source: str
    is_node: bool = False


# Generate nested benchmark datasets with deterministic distractors.
def build_dataset(size: int) -> list[FactInput]:
    if size not in SIZES:
        raise ValueError(f"size must be one of {SIZES}")
    facts = []

    # Append a sourced fact with its sequential note number.
    def append(subject, rel, obj, is_node=False):
        facts.append(FactInput(subject, rel, obj, f"note-{len(facts) + 1:04}", is_node))

    for i, project in enumerate(PROJECTS):
        append(project, "deadline", f"{10 + i} Dec")
        append(project, "owner", OWNERS[i], True)
        append(project, "status", STATUSES[i])
        append(project, "depends_on", PROJECTS[(i + 1) % len(PROJECTS)], True)
        append(project, "deadline", f"{20 + i} Dec")

    rng = Random(SEED)
    for i in range((size - len(facts)) // 5):
        project = f"{PROJECTS[i % len(PROJECTS)]} Sandbox {i + 1:03}"
        append(project, "deadline", f"{rng.randint(1, 31)} Jan")
        append(project, "owner", f"Reviewer {i + 1:03}", True)
        append(project, "status", rng.choice(STATUSES))
        append(project, "depends_on", PROJECTS[i % len(PROJECTS)], True)
        append(project, "region", rng.choice(("north", "south", "east", "west")))
    return facts


# Render the facts as chronological Markdown lines.
def render_notes(facts: list[FactInput]) -> str:
    """Render one sourced Markdown statement per line in ingestion order."""
    return "\n".join(
        f"- {fact.subject} | {fact.rel} | {fact.obj} [{fact.source}]"
        for fact in facts
    )


# Normalize and tokenize text for lexical comparison.
def _words(text: str) -> set[str]:
    return set(re.findall(r"[^\W_]+", normalize_name(text)))


# Select relevant note lines within the character-estimated budget.
def text_search(notes: str, query: str, max_tokens: int = 500) -> str:
    if max_tokens < 0:
        raise ValueError("max_tokens must be nonnegative")
    words = _words(query)
    ranked = sorted(notes.splitlines(), key=lambda line: -len(words & _words(line)))
    selected = []
    used = 0
    for chunk in ranked:
        cost = len(chunk) + bool(selected)
        if words & _words(chunk) and used + cost <= max_tokens * 4:
            selected.append(chunk)
            used += cost
    return "\n".join(selected)
