from collections import defaultdict, deque
from dataclasses import dataclass
import json
import re
import sqlite3

from cg.db import connect, normalize_name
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
    prefix = r"who (?:owns|is (?:the )?owner of) "
    patterns = (
        prefix + r"(?:the )?(?:projects?|services?|tasks?|components?|systems?) "
        r"(?:that|which) (.+?) (?:depends? on|relies on)",
        prefix + r"(?:the )?dependenc(?:y|ies) of (.+)",
        prefix + r"(.+?)[’']s dependenc(?:y|ies)",
    )
    for pattern in patterns:
        match = re.fullmatch(pattern, question, re.IGNORECASE)
        if match:
            return match.group(1).strip()
    return None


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
def _dependency_owner_context(
    rows: list[sqlite3.Row], seed: int, query: str, max_tokens: int
) -> ContextResult:
    dependencies = []
    direct_owners = defaultdict(list)
    inverse_owners = defaultdict(list)
    for row in rows:
        if row["src"] == seed and row["rel"] == "depends_on" and row["dst"] is not None:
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
    with connect() as con:
        # Keep the seed search, traversal and fact reads on one snapshot.
        con.execute("BEGIN")
        mention = _dependency_owner_mention(query)
        if mention is not None:
            try:
                seed = _resolve_entity(con, mention)
            except AmbiguousEntityError:
                seed = None
            seeds = [seed] if seed is not None else []
        else:
            exact = find_exact_entities(con, query)
            seeds = exact[:3] if exact is not None else find_fts_seeds(con, query)
            distances = walk(con, seeds)
        rows = con.execute(
            """SELECT f.id, f.src, f.dst, s.name AS subject, f.rel,
                      COALESCE(d.name, f.value) AS object, f.source, f.valid_from
               FROM facts f
               JOIN nodes s ON s.id = f.src
               LEFT JOIN nodes d ON d.id = f.dst
               WHERE f.valid_to IS NULL
               ORDER BY f.id"""
        ).fetchall() if seeds and max_tokens else []

    if mention is not None:
        result = (
            _dependency_owner_context(rows, seeds[0], query, max_tokens)
            if seeds else ContextResult("", 0, [], [])
        )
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
    ranked.sort(key=lambda item: (
        distances[item[1]], item[0]["src"] not in exact_seeds, -item[2]
    ))

    selected = []
    contributions = defaultdict(int)
    used = 0
    for row, assigned, score in ranked:
        if contributions[assigned] >= 5:
            continue
        line = _fact_line(row)
        cost = len(line) + bool(selected)
        if used + cost > max_tokens * 4:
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
    return ContextResult(context, (used + 3) // 4, selected, seeds) if explain else context
