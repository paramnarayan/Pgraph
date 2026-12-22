from collections import defaultdict, deque
from dataclasses import dataclass, field
import json
import os
import re
import sqlite3

from cg.db import connect, normalize_name
from cg.embeddings import semantic_candidates
from cg.store import AmbiguousEntityError, _resolve_entity

# Keep each fact on one physical line, including when a source has Unicode breaks.
LINE_ESCAPES = str.maketrans({
    char: ascii(char)[1:-1] for char in "\n\r\v\f\x1c\x1d\x1e\x85\u2028\u2029"
})


@dataclass(frozen=True)
class ExplainedFact:
    fact_id: int
    line: str
    distance: int
    path_node_ids: list[int]
    path_fact_ids: list[int]
    match_score: int


@dataclass(frozen=True)
class ContextResult:
    context: str
    estimated_tokens: int
    facts: list[ExplainedFact]
    seed_ids: list[int]
    resolved_entities: dict[str, str] = field(default_factory=dict)


# Extract normalized words for lexical ranking.
def _words(text: str) -> set[str]:
    return set(re.findall(r"[^\W_]+", normalize_name(text)))


# Match full entity names and aliases, resolving overlapping mentions.
def find_exact_entities(con: sqlite3.Connection, query: str) -> list[int] | None:
    query = normalize_name(query)
    names = defaultdict(set)
    aliases = defaultdict(set)
    for row in con.execute("SELECT id, name, aliases FROM nodes"):
        names[normalize_name(row["name"])].add(row["id"])
        for alias in json.loads(row["aliases"]):
            aliases[normalize_name(alias)].add(row["id"])

    mentions = []
    for name in names.keys() | aliases.keys():
        candidates = names.get(name) or aliases[name]
        for match in re.finditer(r"(?<!\w)" + re.escape(name) + r"(?!\w)", query):
            mentions.append((match.start(), match.end(), candidates))
    if not mentions:
        return None

    selected = []
    for start, end, candidates in sorted(mentions, key=lambda item: (-(item[1] - item[0]), item[0])):
        if any(start < other_end and end > other_start for other_start, other_end, _ in selected):
            continue
        selected.append((start, end, candidates))

    # An ambiguous alias occupies its mention but does not select an arbitrary entity.
    return list(dict.fromkeys(
        next(iter(candidates)) for _, _, candidates in sorted(selected)
        if len(candidates) == 1
    ))


# Choose exact matches first and use FTS when no mention matches.
def find_seeds(con: sqlite3.Connection, query: str, limit: int = 3) -> list[int]:
    if limit <= 0:
        return []
    exact = find_exact_entities(con, query)
    if exact is not None:
        return exact[:min(limit, 3)]
    return find_fts_seeds(con, query, limit)


# Rank partial name matches using SQLite full-text search.
def find_fts_seeds(con: sqlite3.Connection, query: str, limit: int = 3) -> list[int]:
    """Find up to three matching nodes using quoted FTS tokens."""
    words = _words(query)
    if not words or limit <= 0:
        return []
    match = " OR ".join(f'"{word}"' for word in sorted(words))
    return [
        row[0]
        for row in con.execute(
            """SELECT rowid FROM nodes_fts WHERE nodes_fts MATCH ?
               ORDER BY rank, rowid LIMIT ?""",
            (match, min(limit, 3)),
        )
    ]


# Find reachable nodes and their shortest distances from the seeds.
def walk(
    con: sqlite3.Connection, seeds: list[int], max_depth: int = 2
) -> dict[int, int]:
    """Return the shortest distance of each reachable node from any seed."""
    if not seeds:
        return {}
    placeholders = ", ".join("?" for _ in seeds)
    sql = f"""
        WITH RECURSIVE walk(node_id, depth) AS (
            SELECT id, 0 FROM nodes WHERE id IN ({placeholders})
            UNION
            SELECT CASE WHEN f.src = w.node_id THEN f.dst ELSE f.src END,
                   w.depth + 1
            FROM walk w
            JOIN facts f ON (f.src = w.node_id OR f.dst = w.node_id)
                AND f.dst IS NOT NULL AND f.valid_to IS NULL
            WHERE w.depth < ?
        )
        SELECT node_id, MIN(depth) FROM walk GROUP BY node_id
    """
    return dict(con.execute(sql, (*seeds, max_depth)))


@dataclass(frozen=True)
class _Path:
    seed_rank: int
    nodes: list[int]
    facts: list[int]


# Build paths of node and fact IDs for retrieval explanations.
def _shortest_paths(
    rows: list[sqlite3.Row], seeds: list[int], distances: dict[int, int]
) -> dict[int, _Path]:
    neighbors = defaultdict(list)
    # Rows arrive in ascending fact-ID order, including parallel edges.
    for row in rows:
        if row["dst"] is not None:
            neighbors[row["src"]].append((row["dst"], row["id"]))
            neighbors[row["dst"]].append((row["src"], row["id"]))

    paths = {node: _Path(rank, [node], []) for rank, node in enumerate(seeds)}
    pending = deque(seeds)
    while pending:
        node = pending.popleft()
        path = paths[node]
        for neighbor, fact in neighbors[node]:
            if neighbor in paths or neighbor not in distances:
                continue
            paths[neighbor] = _Path(
                path.seed_rank, path.nodes + [neighbor], path.facts + [fact]
            )
            pending.append(neighbor)
    return paths


# Recognize questions about the owner of a named entity's outgoing dependencies.
def _dependency_owner_mention(query: str) -> str | None:
    question = query.strip().rstrip("?").strip()
    prefix = (
        r"(?:who (?:owns|manages|is (?:the )?owner of|is responsible for)|"
        r"which (?:person|team) (?:owns|manages)|find the (?:person|team) responsible for) "
    )
    patterns = (
        prefix + r"(?:the )?(?:projects?|services?|tasks?|components?|systems?) "
        r"(?:that|which) (.+?) (?:depends? on|relies on)",
        prefix + r"(?:the )?(?:projects?|services?|tasks?|components?|systems?) (?:needed|required) by (.+)",
        prefix + r"(?:the )?dependenc(?:y|ies) of (.+)",
        prefix + r"(.+?)[’']s dependenc(?:y|ies)",
        r"for (.+?), (?:identify|find|name) the owner of its (?:dependency|prerequisite)",
        r"(.+?) needs another (?:system|service|component)\. who is responsible for that (?:system|service|component)",
    )
    for pattern in patterns:
        match = re.fullmatch(pattern, question, re.IGNORECASE)
        if match:
            return match.group(1).strip()
    return None


# Recognize requests for the person owning a named project's tasks.
def _task_owner_mention(query: str) -> str | None:
    question = query.strip().rstrip("?").strip()
    patterns = (
        r"who (?:owns|manages|is responsible for) (?:the )?tasks? (?:attached to|belonging to|of) (.+)",
        r"who (?:owns|manages|is responsible for) (.+?)[’']s tasks?",
    )
    for pattern in patterns:
        match = re.fullmatch(pattern, question, re.IGNORECASE)
        if match:
            return match.group(1).strip()
    return None


# Recognize common direct requests without interpreting multi-hop questions as direct ones.
def _direct_relation(query: str) -> str | None:
    question = normalize_name(query)
    if re.search(r"\b(?:dependencies|dependency|prerequisite|depends? on|relies on|needed by|attached to|report to)\b", question):
        if re.fullmatch(r"what does .+ depend on\??", question):
            return "depends_on"
        if re.match(r"(?:name (?:both|all)|what are) (?:the )?dependencies of ", question):
            return "depends_on"
        return None
    patterns = (
        ("deadline", r"\b(?:deadline|due|delivered|delivery date)\b"),
        ("status", r"\b(?:status|current state|progress)\b"),
        ("reviewed_by", r"\bwho reviewed\b"),
        ("owner", r"\b(?:who owns|which person owns|who is in charge|who took over|who manages|who is responsible for|who is (?:the )?owner|owner of)\b"),
        ("region", r"\bregion\b"),
        ("has_task", r"\b(?:which tasks? belongs? to|which tasks? (?:does|do))\b"),
    )
    matched = [relation for relation, pattern in patterns if re.search(pattern, question)]
    return matched[0] if len(matched) == 1 else None


# Expose exact alias resolutions so the model can connect its question to the canonical facts.
def _alias_resolutions(con: sqlite3.Connection, query: str, seeds: list[int]) -> dict[str, str]:
    matches = {}
    normalized = normalize_name(query)
    for seed in seeds:
        row = con.execute("SELECT name, aliases FROM nodes WHERE id=?", (seed,)).fetchone()
        if not row or re.search(r"(?<!\w)" + re.escape(normalize_name(row["name"])) + r"(?!\w)", normalized):
            continue
        for alias in json.loads(row["aliases"]):
            if re.search(r"(?<!\w)" + re.escape(normalize_name(alias)) + r"(?!\w)", normalized):
                try:
                    if _resolve_entity(con, alias) == seed:
                        matches[alias] = row["name"]
                except AmbiguousEntityError:
                    continue
    return matches


# Combine ranked lexical and semantic seed candidates, keeping both signals.
def _combined_seeds(lexical: list[int], semantic: list[int]) -> list[int]:
    if not semantic:
        return lexical[:3]
    scores = defaultdict(float)
    for candidates in (lexical, semantic):
        for rank, node in enumerate(candidates, 1):
            scores[node] += 1 / (60 + rank)
    return sorted(scores, key=lambda node: (-scores[node], node))[:3]


# Reserve context space for the mapping between an alias and its canonical entity.
def _resolved_context(result: ContextResult, aliases: dict[str, str], budget: int) -> ContextResult:
    if not aliases or not result.facts:
        return result
    header = _alias_header(aliases)
    context = header + "\n" + result.context
    if len(context) > budget * 4:
        return result
    return ContextResult(context, (len(context) + 3) // 4, result.facts, result.seed_ids, aliases)


# Render aliases as explicit metadata rather than fabricated source-attributed facts.
def _alias_header(aliases: dict[str, str]) -> str:
    return "\n".join(
        f"Resolved entity: {alias} refers to {name}".translate(LINE_ESCAPES)
        for alias, name in aliases.items()
    )


# Select facts for a recognized direct relation on one exact entity.
def _direct_context(
    rows: list[sqlite3.Row], seed: int, relation: str, query: str, max_tokens: int
) -> ContextResult:
    matches = [row for row in rows if row["src"] == seed and row["rel"] == relation]
    if relation == "owner" and not matches:
        matches = [row for row in rows if row["dst"] == seed and row["rel"] == "owns"]
    selected = []
    used = 0
    query_words = _words(query)
    for row in reversed(matches):
        if len(selected) >= 5:
            break
        line = _fact_line(row)
        cost = len(line) + bool(selected)
        if used + cost > max_tokens * 4:
            continue
        other = row["dst"] if row["src"] == seed else row["src"]
        nodes = [seed] if other is None else [seed, other]
        edges = [] if other is None else [row["id"]]
        selected.append(ExplainedFact(row["id"], line, 0, nodes, edges, _match_score(row, query_words)))
        used += cost
    return ContextResult("\n".join(fact.line for fact in selected), (used + 3) // 4, selected, [seed])


# Format a source-attributed fact as a single physical line.
def _fact_line(row: sqlite3.Row) -> str:
    return (
        f"#{row['id']} {row['subject']} | {row['rel']} | "
        f"{row['object']} [{row['source']}]"
    ).translate(LINE_ESCAPES)


# Count query words appearing in the fact's subject, relation and object.
def _match_score(row: sqlite3.Row, query_words: set[str]) -> int:
    return len(query_words & _words(f"{row['subject']} {row['rel']} {row['object']}"))


# Select complete dependency-owner paths without including unrelated incoming edges.
def _linked_owner_context(
    rows: list[sqlite3.Row], seed: int, query: str, max_tokens: int, edge_relation: str
) -> ContextResult:
    dependencies = []
    direct_owners = defaultdict(list)
    inverse_owners = defaultdict(list)
    for row in rows:
        if row["src"] == seed and row["rel"] == edge_relation and row["dst"] is not None:
            dependencies.append(row)
        elif row["rel"] == "owner":
            direct_owners[row["src"]].append(row)
        elif row["rel"] == "owns" and row["dst"] is not None:
            inverse_owners[row["dst"]].append(row)

    selected = []
    selected_ids = set()
    query_words = _words(query)
    used = 0
    dependency_count = 0
    for dependency in dependencies:
        if dependency_count >= 5:
            break
        target = dependency["dst"]
        owners = direct_owners[target] or inverse_owners[target]
        dependency_fact = ExplainedFact(
            dependency["id"], _fact_line(dependency), 0,
            [seed, target], [dependency["id"]], _match_score(dependency, query_words),
        )
        owner_count = 0
        for owner in owners:
            if owner_count >= 5:
                break
            other = owner["dst"] if owner["src"] == target else owner["src"]
            nodes = [seed, target]
            path_facts = [dependency["id"]]
            if other is not None:
                nodes.append(other)
                path_facts.append(owner["id"])
            owner_fact = ExplainedFact(
                owner["id"], _fact_line(owner), 1, nodes, path_facts,
                _match_score(owner, query_words),
            )
            bundle = [fact for fact in (dependency_fact, owner_fact)
                      if fact.fact_id not in selected_ids]
            cost = sum(len(fact.line) for fact in bundle) + len(bundle)
            if not selected:
                cost -= 1
            if used + cost > max_tokens * 4:
                continue
            if dependency["id"] not in selected_ids:
                dependency_count += 1
            selected.extend(bundle)
            selected_ids.update(fact.fact_id for fact in bundle)
            used += cost
            owner_count += 1

    context = "\n".join(fact.line for fact in selected)
    return ContextResult(context, (used + 3) // 4, selected, [seed])


# Select current facts within the requested context budget.
def get_context(
    query: str, max_tokens: int = 500, *, explain: bool = False
) -> str | ContextResult:
    """Retrieve current facts within the character-estimated token budget."""
    if max_tokens < 0:
        raise ValueError("max_tokens must be nonnegative")
    mention = _dependency_owner_mention(query)
    edge_relation = "depends_on"
    if mention is None:
        mention = _task_owner_mention(query)
        edge_relation = "has_task"
    relation = _direct_relation(query) if mention is None else None
    semantic_nodes, semantic_facts = [], []
    if os.getenv("CG_EMBED_MODEL") and mention is None and max_tokens:
        with connect() as con:
            exact_preview = find_exact_entities(con, query)
        if exact_preview is None or (exact_preview and not relation):
            semantic_nodes, semantic_facts = semantic_candidates(query)
    with connect() as con:
        # Keep the seed search, traversal and fact reads on one snapshot.
        con.execute("BEGIN")
        if mention is not None:
            try:
                seed = _resolve_entity(con, mention)
            except AmbiguousEntityError:
                seed = None
            seeds = [seed] if seed is not None else []
        else:
            exact = find_exact_entities(con, query)
            if exact is not None:
                seeds = exact[:3]
            else:
                for fact_id in semantic_facts:
                    row = con.execute("SELECT src FROM facts WHERE id=? AND valid_to IS NULL", (fact_id,)).fetchone()
                    if row is not None and row["src"] not in semantic_nodes:
                        semantic_nodes.append(row["src"])
                seeds = _combined_seeds(find_fts_seeds(con, query), semantic_nodes)
            distances = walk(con, seeds)
        aliases = _alias_resolutions(con, query, seeds) if seeds else {}
        remaining_budget = max_tokens
        if aliases:
            remaining_budget = max(0, (max_tokens * 4 - len(_alias_header(aliases)) - 1) // 4)
        rows = con.execute(
            """SELECT f.id, f.src, f.dst, s.name AS subject, f.rel,
                      COALESCE(d.name, f.value) AS object, f.source, f.valid_from
               FROM facts f
               JOIN nodes s ON s.id = f.src
               LEFT JOIN nodes d ON d.id = f.dst
               WHERE f.valid_to IS NULL
               ORDER BY f.id"""
        ).fetchall() if seeds and remaining_budget else []

    if mention is not None:
        result = (
            _linked_owner_context(rows, seeds[0], query, remaining_budget, edge_relation)
            if seeds else ContextResult("", 0, [], [])
        )
        result = _resolved_context(result, aliases, max_tokens)
        return result if explain else result.context

    if relation and exact is not None and len(seeds) == 1:
        result = _direct_context(rows, seeds[0], relation, query, remaining_budget)
        result = _resolved_context(result, aliases, max_tokens)
        return result if explain else result.context

    paths = _shortest_paths(rows, seeds, distances)
    query_words = _words(query)
    ranked = []
    for row in rows:
        endpoints = [node for node in (row["src"], row["dst"]) if node in distances]
        if not endpoints:
            continue
        assigned = min(
            endpoints, key=lambda node: (distances[node], paths[node].seed_rank, node)
        )
        score = _match_score(row, query_words)
        ranked.append((row, assigned, score))
    # Stable sorts keep the primary distance and match ranking together
    # while placing newer facts before older facts on ties.
    ranked.sort(key=lambda item: (item[0]["valid_from"], item[0]["id"]), reverse=True)
    exact_seeds = set(seeds) if exact is not None else set()
    semantic_rank = {fact_id: rank for rank, fact_id in enumerate(semantic_facts)}
    ranked.sort(key=lambda item: (
        distances[item[1]], item[0]["src"] not in exact_seeds,
        semantic_rank.get(item[0]["id"], len(semantic_rank)), -item[2]
    ))

    selected = []
    contributions = defaultdict(int)
    used = 0
    for row, assigned, score in ranked:
        if contributions[assigned] >= 5:
            continue
        line = _fact_line(row)
        cost = len(line) + bool(selected)
        if used + cost > remaining_budget * 4:
            continue
        path = paths[assigned]
        node_ids = path.nodes.copy()
        fact_ids = path.facts.copy()
        other = row["dst"] if assigned == row["src"] else row["src"]
        if other is not None and other not in node_ids:
            node_ids.append(other)
            fact_ids.append(row["id"])
        selected.append(ExplainedFact(
            row["id"], line, distances[assigned], node_ids, fact_ids, score
        ))
        used += cost
        contributions[assigned] += 1

    context = "\n".join(fact.line for fact in selected)
    result = _resolved_context(ContextResult(context, (used + 3) // 4, selected, seeds), aliases, max_tokens)
    return result if explain else result.context
