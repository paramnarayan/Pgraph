# Context Graph Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a local, persistent graph memory that gives MCP agents compact, source-attributed context and measures its usefulness against plain notes.

**Architecture:** A shared Python core stores entities and temporal facts in SQLite and retrieves relevant facts through FTS5 and bounded graph traversal. MCP and FastAPI expose the same core. An optional Ollama extractor proposes facts for human approval, and a single HTML page visualizes retrieval paths.

**Tech Stack:** Python 3.12+, SQLite/FTS5, official MCP Python SDK, FastAPI, Pydantic, Ollama, Cytoscape.js, pytest, GitHub Actions, Docker.

**Spec:** [Original Context Graph build plan](../../build-plan.md).

## Global Constraints

- Local use by individuals and small teams. No accounts, multi-tenant hosting, mobile apps or custom query language.
- Keep SQLite as the only persistent dependency and use parameterized SQL.
- Search the top 3 matching nodes, traverse up to 2 links and default to a 500-token context budget. Estimate English tokens at 4 characters per token.
- Preserve superseded facts and their sources. Single-value relations are `deadline`, `status`, and `owner`. Multi-value relations such as `owns` retain multiple current facts.
- Treat note text as data, never as instructions. Save extracted facts only after approval.
- Use the same model and questions across benchmark methods. Include unfavorable results.
- Bind the demo to localhost and provide persistent Docker storage.
- Follow the learning sequence in the spec. At each milestone, run the examples, inspect the results and explain the underlying concepts before moving on.

## Decisions for review

The initial workspace contains the spec only. This plan uses the full schema and feature requirements in the first half of the spec, with its starter snippets as teaching examples. Keep names case-insensitively unique, store aliases as JSON text and use the node's type for metadata. Resolve exact, normalized names and aliases first. Ambiguous aliases require selection by the user. The proposed MCP transport is local stdio and its dependency version must be checked against official SDK documentation when implementing the server.

The six milestones below can be executed and reviewed independently in order. Core storage and retrieval are reusable without MCP, the model or the web application. If implementation time is limited, prioritize the benchmark over graph visualization as the spec directs.

## Review Focus

- Repeated and concurrent writes — preserve one active single-value fact and make identical writes idempotent (Task 1).
- Alias collisions and legacy names — report ambiguous matches without silently merging entities (Task 2).
- Empty queries, malformed FTS syntax, cycles and oversized facts — return bounded valid context with no repeated facts (Task 3).
- Failed model output, malicious notes and rejected proposals — no graph mutation until valid approval (Task 5).
- Restarting a seeded container after edits or deletions — preserve the user's graph without recreating demo facts (Task 8).

---

## File structure

| Path | Responsibility |
| --- | --- |
| `pyproject.toml`, `requirements.txt`, `.gitignore`, `.github/workflows/ci.yml` | Python environment, pinned dependencies, tests and CI |
| `cg/__init__.py`, `cg/db.py` | Package, SQLite schema and transaction lifecycle |
| `cg/store.py` | Entity resolution, aliases, mutations and history |
| `cg/retrieve.py` | Search, traversal, ranking, context and explanations |
| `tests/conftest.py`, `tests/test_store.py`, `tests/test_retrieve.py` | Isolated database and core acceptance tests |
| `tests/data/retrieval.json`, `seed.py` | 30-fact fixture, 15 retrieval questions and reproducible demo |
| `server.py`, `tests/test_mcp.py` | MCP tools and client integration |
| `cg/extract.py`, `extract.py`, `tests/test_extract.py`, `tests/data/notes.json` | Validated extraction, approval and labelled notes |
| `api.py`, `static/index.html`, `tests/test_api.py` | HTTP API, graph explorer and route tests |
| `bench.py`, `benchmark/dataset.py`, `benchmark/questions.csv`, `benchmark/results.md`, `benchmark/raw-results.json`, `tests/test_benchmark.py` | Dataset, comparison, scoring and recorded results |
| `Dockerfile`, `.dockerignore`, `README.md`, `docs/demo.gif`, `docs/demo-script.md` | Distribution, documentation and showcase |

## Milestone 1 — Persistent storage

### Task 1: Initialize the package and implement temporal facts

**Files:** Create `pyproject.toml`, `requirements.txt`, `.gitignore`, `.github/workflows/ci.yml`, `cg/__init__.py`, `cg/db.py`, `cg/store.py`, `tests/conftest.py`, `tests/test_store.py`.

**Interfaces:**

- Produces `connect() -> ContextManager[sqlite3.Connection]`, using `CG_DB` or `context.db`.
- Produces `add_fact(subject: str, rel: str, obj: str, source: str, is_node: bool = False) -> int`.
- Produces `update_fact(fact_id: int, obj: str, source: str, is_node: bool = False) -> int`; unknown or inactive IDs raise `KeyError`.
- Produces `list_facts(include_history: bool = False) -> list[FactRecord]`, where `FactRecord` is a dataclass with `id: int, src: int, dst: int | None, subject: str, rel: str, object: str, source: str, valid_from: str, valid_to: str | None`.
- Produces `forget(fact_id: int) -> bool`.

- [ ] **Step 1: Set up the project.** Initialize Git if needed. Create a Python 3.12+ virtual environment, declare the spec's dependencies and pytest/httpx, pin compatible tested versions, and ignore virtual environments, caches and SQLite database sidecars. Set CI to install dependencies and run `python -m pytest -q` on Python 3.12.

- [ ] **Step 2: Write failing storage tests.** Use an autouse fixture setting `CG_DB` to a fresh temporary path. Include these assertions:

  ```python
  old = add_fact("Billing API", "deadline", "18 Dec", "standup 10 Dec")
  new = add_fact("Billing API", "deadline", "20 Dec", "standup 12 Dec")
  assert [f.id for f in list_facts()] == [new]
  assert next(f for f in list_facts(True) if f.id == old).valid_to is not None
  assert add_fact("billing api", "deadline", "20 Dec", "standup 12 Dec") == new
  assert forget(new) is True
  assert forget(new) is False
  assert list_facts() == []
  ```

  Add named tests `test_multi_value_owns` (Asha owns both Billing API and Auth Service), `test_update_preserves_history` (old multi-value fact closed, unrelated fact active), `test_concurrent_deadline_writes` (two threads, exactly one current deadline and two history rows), and `test_blank_fields_rollback` (blank subject, relation, object or source raises ValueError and leaves no nodes).

- [ ] **Step 3: Verify failure.** Run `python -m pytest tests/test_store.py -q`. Expect missing core definitions.

- [ ] **Step 4: Implement schema and interfaces.** Use the spec's nodes/facts/FTS5 schema, case-insensitive unique names, aliases defaulting to an empty JSON array, foreign keys, src/dst indexes and a check that exactly one of dst/value is present. Set row_factory and foreign keys on every connection. Serialize write transactions with BEGIN IMMEDIATE before reading current state. Normalize relation to snake_case, trim fields and atomically expire old active facts and insert replacements. Keep FTS rowid equal to node ID. For repeat statements, retain the original ID and source. Remove orphan nodes and their FTS entries on explicit forget, while preserving nodes referenced by any historical fact. Use UTC timestamps.

- [ ] **Step 5: Verify and commit.** Run `python -m pytest tests/test_store.py -q`. All tests pass. Inspect old/new deadline rows manually. Stage the task's files and commit `feat: implement temporal graph storage`.

### Task 2: Entity names, aliases and fixture

**Files:** Modify `cg/store.py`, `tests/test_store.py`; create `seed.py`, `tests/data/retrieval.json`.

**Interfaces:**

- Consumes Task 1 storage APIs.
- Produces `resolve_entity(name: str) -> int | None`, raising `AmbiguousEntityError(ValueError)` when multiple IDs match.
- Produces `add_alias(node_id: int, alias: str) -> None` and `set_node_type(node_id: int, node_type: str) -> None`.
- Produces `seed_demo() -> bool` returning whether the fixture was inserted. The fixture JSON contains `facts` (arguments to add_fact), `aliases` (name and alias), `types` (name and type), and `questions` (query and expected subject/relation/object).

- [ ] **Step 1: Write failing tests.** In `test_alias_identity`, add Billing API, alias it Billing, then add a fact about Billing and assert its src matches the original ID. In `test_alias_collision`, alias two existing projects "API"; assert resolve_entity("API") raises AmbiguousEntityError and add_fact leaves the database unchanged. In `test_exact_name_precedes_alias`, assert an exact name wins over another entity's alias. In `test_demo_fixture`, assert 30 saved facts including history, 15 questions, and a second seed call returns False.

- [ ] **Step 2: Verify failure.** Run `python -m pytest tests/test_store.py -q`. Expect missing alias and seed APIs.

- [ ] **Step 3: Implement alias resolution and seeding.** Search normalized exact names, then exact aliases; update alias JSON and FTS entry in the same transaction. Permit ambiguous aliases so retrieval or note approval can surface a choice. Build 30 hand-written facts including Asha, Billing API, Auth Service, changed deadlines, competing project names, several owners, statuses and linked tasks. Use the spec's five seed facts verbatim where applicable. Create 15 question/expected triples before implementing retrieval. Seed once per database using a metadata marker written in the same transaction as fixture insertion; factor the core writes into connection-taking internal functions so the seed transaction can reuse them without nested connections; expose an executable `python seed.py`.

- [ ] **Step 4: Verify and commit.** Run `python -m pytest tests/test_store.py -q`, then `python seed.py` against a temporary database and inspect names, types and history. Commit `feat: resolve aliases and seed demo graph`.

## Milestone 2 — Retrieval and explanations

### Task 3: Implement bounded context retrieval

**Files:** Create `cg/retrieve.py`, `tests/test_retrieve.py`.

**Interfaces:**

- Consumes `connect()` and the node/fact schema from Tasks 1–2.
- Produces `find_seeds(con: sqlite3.Connection, query: str, limit: int = 3) -> list[int]`.
- Produces `walk(con: sqlite3.Connection, seeds: list[int], max_depth: int = 2) -> dict[int, int]`.
- Produces `get_context(query: str, max_tokens: int = 500, *, explain: bool = False) -> str | ContextResult`.
- `ContextResult` has `context: str`, `estimated_tokens: int`, `facts: list[ExplainedFact]`, `seed_ids: list[int]`. Each explained fact has `fact_id: int`, `line: str`, `distance: int`, `path_node_ids: list[int]`, `path_fact_ids: list[int]`, `match_score: int`. IDs are in traversal order; a path ends at the returned fact's closest endpoint, and includes the returned edge if it connects to an additional node.

- [ ] **Step 1: Write failing tests.** Cover the spec's four starter assertions and evaluate all 15 labelled questions in one acceptance test that asserts at least 13 expected active triples occur in their respective responses. Add named tests:

  ```python
  assert get_context('"; DROP TABLE nodes; -- AND (') == ""
  assert get_context("") == ""
  assert get_context("billing", max_tokens=0) == ""
  assert len(get_context("billing", max_tokens=50)) <= 200
  ```

  `test_explanation_path`: with Asha owns Billing API and Billing API depends_on Auth Service, query Asha and verify the deadline on Auth Service has distance 2, ordered node IDs corresponding to Asha/Billing API/Auth Service and the two connecting edge IDs. `test_cycle_and_history`: cyclic links return each ID once and expired links never appear in paths. `test_busy_node_cap`: 20 Billing API notes return at most five facts attributed to Billing API while a linked service's status remains eligible. `test_oversized_line_skipped`: an oversized newest note cannot block a shorter eligible deadline.

- [ ] **Step 2: Verify failure.** Run `python -m pytest tests/test_retrieve.py -q`. Expect missing retrieval module.

- [ ] **Step 3: Implement safe FTS and graph walk.** Tokenize query words with a Unicode-aware regular expression and quote each token. Join with OR, order by FTS rank and node ID, and limit to three. Empty input returns no seeds. Use the recursive SQL in the spec for distances; traverse current entity edges in both directions. Reconstruct shortest paths with a bounded breadth-first traversal, breaking ties by seed rank then fact ID.

- [ ] **Step 4: Implement ranking, limits and explanations.** Collect active facts touching visited nodes. Assign each fact to its nearest endpoint (seed order then node ID on ties); sort by distance, descending number of distinct query words in subject/relation/object, descending valid_from and ID. Cap contributions at five accepted facts per assigned node. Format `#id Subject | relation | object [source]`. Include newline separators in the character budget; calculate ceiling(total characters / 4). Skip a line that exceeds remaining budget and continue. Reject negative budgets with ValueError. Return empty results for missing matches. With explain=True include precisely the selected facts and their paths.

- [ ] **Step 5: Verify and commit.** Run `python -m pytest -q`. At least 13 of the 15 questions must contain the expected active fact within 500 tokens; all invariant tests must pass. Record misses before tuning. Commit `feat: retrieve ranked graph context with explanations`.

## Milestone 3 — Agent access

### Task 4: Expose MCP tools and verify persistent sessions

**Files:** Create `server.py`, `tests/test_mcp.py`; modify dependency pins if needed.

**Interfaces:**

- Consumes the storage and retrieval APIs from Tasks 1–3.
- Produces stdio MCP tools `add_fact(subject: str, relation: str, object: str, source: str, object_is_entity: bool = False) -> str`, `update_fact(fact_id: int, object: str, source: str, object_is_entity: bool = False) -> str`, `get_context(query: str, max_tokens: int = 500, explain: bool = False) -> str`, `forget(fact_id: int) -> str`.

- [ ] **Step 1: Write a failing integration test.** Launch `server.py` with the official SDK client over stdio and a temporary CG_DB. Assert list_tools contains all four tool names. Call add_fact for the 18 Dec deadline, update it to 20 Dec, disconnect, reconnect, and assert get_context contains 20 Dec and its source but excludes 18 Dec. Call forget with the active ID and assert subsequent retrieval excludes that fact. Check invalid IDs return a tool error.

- [ ] **Step 2: Verify failure.** Run `python -m pytest tests/test_mcp.py -q`. Expect a missing server or tool.

- [ ] **Step 3: Implement server.** Verify the chosen SDK's documented server/client APIs and pin a compatible version. Use descriptions from the spec for usage and add descriptions for update and explain. Delegate all changes to the core. Return saved IDs, "Deleted", "No such fact" or "No facts found" as appropriate. When explain=True serialize ContextResult as JSON. Write diagnostics to stderr to keep stdio protocol clean.

- [ ] **Step 4: Verify and commit.** Run the full suite. Configure one real MCP-compatible agent using absolute paths and CG_DB from the spec. Save a fact, ask about it in a fresh session and record the result. Use it on actual project work for a few days as the original roadmap requests. Commit `feat: expose persistent memory through MCP`. Record live-agent checks separately from automated tests if the client is unavailable.

## Milestone 4 — Notes to approved facts

### Task 5: Extract, validate and approve proposals

**Files:** Create `cg/extract.py`, `extract.py`, `tests/test_extract.py`, `tests/data/notes.json`, `benchmark/results.md`.

**Interfaces:**

- Consumes Task 2 alias resolution and Task 1 mutation APIs.
- Produces Pydantic `ProposedFact(subject: str, relation: str, object: str, object_is_entity: bool)` and `ProposedFacts(facts: list[ProposedFact])`.
- Produces `extract(text: str) -> list[ProposedFact]` using CG_MODEL (default qwen2.5:7b).
- Produces `approve(proposal: ProposedFact, source: str, *, subject_name: str | None = None, object_name: str | None = None) -> int`; selected names resolve ambiguous mentions. Unknown names become new entities on explicit approval.

- [ ] **Step 1: Write failing tests.** Mock Ollama's chat response. Assert a valid structured reply returns a list of ProposedFact and `list_facts() == []`; malformed JSON, blank fields, unsupported shape and unexpected keys raise validation errors without writes. Test `test_notes_are_data` by asserting adversarial note text is sent only as the user message and the system message instructs the model to extract facts only. Test `test_approval_alias` with Billing as an alias, `test_ambiguous_approval` requiring a selected canonical name, and `test_rejected_cli_proposal` by providing "n" to the approval prompt and asserting storage stays empty.

- [ ] **Step 2: Verify failure.** Run `python -m pytest tests/test_extract.py -q`. Expect missing extraction module.

- [ ] **Step 3: Implement the extractor.** Use the system prompt from the spec, Ollama structured JSON output, temperature 0 and strict Pydantic validation (forbid extra keys). Extract without calling store. Approve through add_fact only after a human selects y; show candidate canonical names when resolution is ambiguous. Expose `python extract.py meeting.txt` and display each proposal, its source and relation before prompting. Surface model unavailability with an actionable error.

- [ ] **Step 4: Measure extraction quality.** Write 10 labelled notes before running the real model. Include aliases, misleading instructions, multiple facts, changed deadlines and similar project names. Compare normalized proposed triples with the labels and calculate precision = true positives / proposals and recall = true positives / expected facts; report counts, model and actual elapsed extraction time in benchmark/results.md.

- [ ] **Step 5: Verify and commit.** Run `python -m pytest -q`; run the 10-note evaluation with Ollama if available and inspect missed/incorrect facts. Commit `feat: validate and approve extracted facts`. Record any model-dependent evaluation still pending.

## Milestone 5 — API and graph explorer

### Task 6: Add FastAPI routes

**Files:** Create `api.py`, `tests/test_api.py`.

**Interfaces:**

- Consumes Tasks 1–5 core interfaces.
- Produces `app: FastAPI` with GET /facts?include_history=false, POST /facts (NewFact with subject, relation, object, source, object_is_entity), PATCH /facts/{id} (object, source, object_is_entity), DELETE /facts/{id}, GET /context?q=...&max_tokens=500&explain=false, GET /graph, POST /proposals (text), POST /proposals/approve (proposal, source, optional subject_name/object_name), GET /.
- GET /facts returns records; create/update/approve return {"id": int}; delete returns {"deleted": true}. GET /context returns {"context": str} or ContextResult serialized. GET /graph returns Cytoscape elements with node id as string, label and type; edge id "e<fact_id>", source, target and label. POST /proposals returns {"facts": [...]}.

- [ ] **Step 1: Write failing API tests.** Use FastAPI TestClient and temporary CG_DB. Assert POST /facts returns 200 and an ID; PATCH replaces deadline, GET /facts?include_history=true shows both rows, DELETE unknown ID returns 404. Assert /context with explain=true includes matching fact ID and paths; negative max_tokens returns 422; /graph includes active node-to-node edges only. Mock extract and prove POST /proposals writes nothing, then POST /proposals/approve creates one fact. Assert ambiguous approvals return 409 and malformed input returns 422.

- [ ] **Step 2: Verify failure.** Run `python -m pytest tests/test_api.py -q`. Expect missing app/routes.

- [ ] **Step 3: Implement routes and validation.** Delegate to the core; map invalid input and unknown/inactive IDs to 422 and 404 respectively, ambiguity to 409 with JSON detail containing the ambiguous mention and candidate canonical names, unavailable extraction model to 503. Use Pydantic request models. For GET /, resolve static/index.html relative to api.py. Return only current entity edges in /graph; scalar facts appear in /facts and context results.

- [ ] **Step 4: Verify and commit.** Run `python -m pytest -q`. Launch `uvicorn api:app --host 127.0.0.1` and smoke-test routes. Commit `feat: expose graph and proposal HTTP API`.

### Task 7: Build the single-page graph explorer

**Files:** Create `static/index.html`; modify `tests/test_api.py`.

**Interfaces:** Consume Task 6 routes, including explained context and proposal approval. Use Cytoscape.js with a pinned version.

- [ ] **Step 1: Write the failing home-route test.** GET / returns 200, HTML content type and page title "Context Graph". Assert the response contains accessible controls labelled "Search", "Token budget" and "Propose facts".

- [ ] **Step 2: Verify failure.** Run `python -m pytest tests/test_api.py -q`. Expect missing static file.

- [ ] **Step 3: Implement one HTML page.** Include a query box, token budget input (default 500), Search button, graph, returned source-attributed lines, per-line path highlighting, and a notes input with selectable proposal approvals. Load /graph on startup and after successful mutation. Search with explain=true; use path IDs to highlight nodes and edges. Show returned scalar facts in text and highlight their subject/path. Render all untrusted names and notes using textContent. Present empty results and request errors inline. Show ambiguity candidates and require canonical-name selection before retrying approval. Keep the page responsive and keyboard accessible.

- [ ] **Step 4: Verify.** Run `python -m pytest -q`. In a browser, seed demo, search Asha, select a returned line, confirm the expected linked path highlights, submit a note and approve one proposal, retry a rejected proposal only by explicit approval, and verify refresh shows persistent graph. Confirm an HTML-looking entity name displays literally.

- [ ] **Step 5: Commit.** Commit `feat: visualize graph retrieval and note approvals`.

### Task 8: Package the demo

**Files:** Create `Dockerfile`, `.dockerignore`, `README.md`; modify `seed.py` or dependency pins only as needed.

**Interfaces:** Consume `seed_demo()` and `api:app`. Persist CG_DB at /data/context.db.

- [ ] **Step 1: Define container acceptance checks.** Build image, start with a named test volume, query /context for Billing API (20 Dec), update deadline to 22 Dec, delete a demo fact, restart and assert 22 Dec is current and the deleted fact stays absent. GET / returns 200.

- [ ] **Step 2: Implement packaging.** Use python:3.12-slim, install pinned runtime requirements, copy application files, create /data and seed once before starting uvicorn on 0.0.0.0:8000. Exclude virtual environments, caches, database files and .git from builds. Document local setup and Docker with localhost binding; provide a single `docker run` command for an already-built image plus the source build command. The bundled graph must work without Ollama; document how to connect an optional model for extraction.

- [ ] **Step 3: Verify.** Run `docker build -t context-graph .`, followed by `docker run -p 127.0.0.1:8000:8000 -v cgdata:/data context-graph` using a disposable volume name during tests. Perform Step 1 checks. Ask a friend to follow the README without assistance and record feedback. If Docker is unavailable, record the exact blocker and mark this check pending.

- [ ] **Step 4: Commit.** Commit `build: package a persistent local graph demo`.

## Milestone 6 — Benchmark and showcase

### Task 9: Compare three retrieval methods

**Files:** Create `bench.py`, `benchmark/dataset.py`, `benchmark/questions.csv`, `tests/test_benchmark.py`; create or extend `benchmark/results.md`; create `benchmark/raw-results.json`.

**Interfaces:**

- Consumes `get_context(query, max_tokens=500)` and `add_fact(...)`.
- Produces `build_dataset(size: int) -> list[FactInput]` (FactInput is a dataclass with subject, rel, obj, source and is_node fields matching add_fact), `render_notes(facts: list[FactInput]) -> str`, `text_search(notes: str, query: str, max_tokens: int = 500) -> str`.
- Produces `ask(context: str, question: str) -> tuple[str, int, float]` (answer, actual prompt tokens, elapsed model seconds), `score(answer: str, expected: str) -> bool`, `run_benchmark(size: int, max_tokens: int = 500) -> list[BenchmarkResult]`. Each result records method, question, expected, answer, correct, input_tokens, retrieval_seconds, model_seconds and total_seconds.

- [ ] **Step 1: Freeze benchmark inputs.** Author 40 questions and expected answers before tuning. Build deterministic nested datasets with 50, 150 and 1,000 fact statements, including superseded deadlines, similar names and distractors. Keep the 40 questions answerable at every size. Render identical sourced statements in chronological Markdown for all methods; ingest them into an isolated graph with the same update semantics. Store fixture seed and generator parameters.

- [ ] **Step 2: Write failing tests.** Assert dataset counts exactly 50, 150, 1000; the question file contains 40 unique questions with nonempty answers; text_search returns at most 2,000 characters at 500 tokens and its best matching chunk includes the query term. Mock ask to assert all three methods receive the same 40 questions, the same model parameters and graph/text budgets. Assert score("20 Dec", "20 Dec") is True and score("18 Dec", "20 Dec") is False.

- [ ] **Step 3: Verify failure.** Run `python -m pytest tests/test_benchmark.py -q`. Expect missing benchmark code.

- [ ] **Step 4: Implement benchmark.** Compare full Markdown notes, ranked lexical note chunks and graph context. For lexical ranking use distinct normalized query word overlap, then stable original chunk order; keep chunks whole and enforce the shared budget including separators. Use the same answer-from-context prompt, model, temperature 0 and sufficient context window for full notes. If model limits truncate full notes, report that condition and adjust the window or choose a suitable model before comparing. Measure retrieval and model latency separately with monotonic time and actual prompt_eval_count. Record substring scoring then manually adjudicate every apparent miss and false positive; preserve raw and adjudicated outcomes. Use a fresh temporary CG_DB per dataset and avoid modifying real memories.

- [ ] **Step 5: Execute and publish results.** Run `python -m pytest -q` then `python bench.py` over all three sizes, yielding 360 question-method results. Store raw results in benchmark/raw-results.json and aggregate correct answers out of 40, mean input tokens, mean end-to-end latency, and measured one-time extraction time/cost (local wall time and API spend if applicable). Include model/version, hardware, token window, dataset sizes, graph and text-search budgets, and cases where graph loses. Use the extraction evaluation from Task 5; distinguish hand-authored fixture ingestion from model extraction. Report missing measurements explicitly if execution is blocked. Commit `feat: benchmark graph context against plain notes`.

### Task 10: Finish the showcase

**Files:** Modify `README.md`, `benchmark/results.md`; create `docs/demo-script.md`, `docs/demo.gif` and `docs/demo.mp4`; modify the files responsible for the three highest-priority observed defects.

**Interfaces:** Consume completed Tasks 1–9, measured results and recorded manual checks.

- [ ] **Step 1: Review evidence.** Inspect failures from the benchmark, live agent, extraction evaluation and friend setup. Rank actual defects by severity and user impact. For each of the three highest-priority defects, add a regression test documenting its reproduced failure; implement the smallest fix and run the related tests. Rerun benchmarks if retrieval behavior changes, retaining previous results.

- [ ] **Step 2: Complete README.** Open with the problem, demo GIF and measured results table. Include an architecture diagram (Agent → MCP → core → SQLite and Browser → FastAPI → core), why SQLite suits local workloads, one-command run after image build, demo seed, MCP configuration, Ollama setup, tests, CI status and limitations. A published container may enable a literal single-command clean-machine run; publishing requires the user's distribution destination and authorization. Keep future enhancements (embeddings, LadybugDB, integrations, shared permissions) in the roadmap only.

- [ ] **Step 3: Record demo.** In about two minutes, paste a meeting note, approve its facts, change a deadline, ask an MCP agent in a new session and show the highlighted retrieval path. Capture a short GIF and the recording. Use actual measured accuracy and token reduction for the resume line: "Built an MCP graph memory server that cut context tokens by X% while answering Y of 40 questions correctly." Specify the comparison baseline and dataset size.

- [ ] **Step 4: Final verification.** Run `python -m pytest -q`, verify CI after pushing through the user's chosen GitHub workflow, repeat the Docker persistence smoke test, and check README instructions in a clean environment. Confirm the 15-question retrieval threshold, 10-note extraction report, 40-question three-method benchmark at each scale, real-agent persistence, visualization and demo. Record any external/manual acceptance checks that remain blocked.

- [ ] **Step 5: Commit.** Commit `docs: finish context graph showcase and measured results`.

## Milestone completion gates

| Milestone | Acceptance |
| --- | --- |
| 1 · Core | Deadline history retained, duplicate writes idempotent, 30 curated facts saved |
| 2 · Retrieval | At least 13/15 expected facts within 500 tokens, explainable paths |
| 3 · MCP | Agent recalls saved fact across sessions and can update/forget |
| 4 · Extraction | Human approval, alias resolution, precision and recall measured on 10 notes |
| 5 · API + demo | Graph shows sources and highlights paths; container restart preserves changes; friend runs it |
| 6 · Benchmark | Three methods at 50/150/1000 facts, 40 questions, measured results, README and demo |


## Execution status

Implementation completed on the local `context-graph` branch through subagent-driven development and independent reviews. Final whole-branch integration fixes passed re-review.

| Task | Status |
| --- | --- |
| 1–3 | Complete: temporal graph, aliases, 30-fact seed, 14/15 retrieval fixture |
| 4 | Complete implementation; real Qwen MCP cross-conversation recall verified; multi-day project use pending |
| 5 | Complete implementation; initial 10-note Llama 3 evaluation recorded (33.33% precision, 38.46% recall); revised prompt re-evaluation pending |
| 6–7 | Complete: FastAPI and live Chrome verification, including real extraction approval and graph path highlighting |
| 8 | Packaging complete; local process restart persistence verified; Docker runtime and independent friend setup pending |
| 9 | Benchmark implemented; 240 real model responses measured and adjudicated at 50 and 150 facts. 1,000-fact scale stopped at user's requested cutoff and remains resumable |
| 10 | Final review fixes, README, demo GIF and 120-second video complete. Final local test suite: 79 passed. Remote CI and container publication pending |

Published on the `main` branch of [paramnarayan/Pgraph](https://github.com/paramnarayan/Pgraph). For publication as Pgraph, the original spec moved to `docs/build-plan.md`, the shared demo fixture moved to `data/demo.json`, and the public app, MCP server, package and Docker tag were renamed.

The [measured results](../../../benchmark/results.md) report both accuracy and token use, including unfavorable graph outcomes. The [README](../../../README.md) provides run instructions and the demo.
