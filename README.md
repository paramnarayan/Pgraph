# Pgraph

[![CI](https://github.com/paramnarayan/Pgraph/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/paramnarayan/Pgraph/actions/workflows/ci.yml)

Pgraph is a local-first knowledge graph and persistent memory for AI agents. It stores facts about projects, people and tasks with their sources and revision history, and retrieves compact, explainable context across conversations.

![Pgraph graph explorer](docs/graph-explorer.png)

## Features

- **Agent memory** — MCP tools to save, revise, retrieve and forget facts.
- **Hybrid retrieval** — exact entity and alias matching, FTS5, directed relationship traversal and optional local embeddings.
- **Knowledge workspace** — interactive graph, searchable facts, entity editing and revision history.
- **Note extraction** — import Markdown or text, correct model-generated proposals and approve them before saving.
- **Data ownership** — isolated SQLite workspaces, backups, restore and JSON export.

## Quick start

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/) for an isolated installation.

```sh
git clone https://github.com/paramnarayan/Pgraph.git
cd Pgraph
uv tool install .
pgraph init
pgraph serve
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). Your personal workspace starts empty. Run `pgraph demo` instead to explore a separate sample graph. An activated Python virtual environment with `python -m pip install .` is also supported.

### Connect an AI agent

```sh
pgraph config
```

Add the generated JSON to your MCP client's configuration and restart it. The agent can then access `add_fact`, `update_fact`, `get_context` and `forget`.

### Personal workspaces and data

```sh
pgraph --workspace work init
pgraph --workspace work serve --port 8001
pgraph --workspace work config
pgraph --workspace work backup work-backup.db
pgraph --workspace work export work-facts.json
pgraph --workspace recovered restore work-backup.db
```

Workspaces use independent SQLite files. Set `PGRAPH_HOME` to choose a data directory or use `pgraph --db /absolute/path/to/context.db serve` to open an existing database. Backups and exports preserve history, and existing destination files are protected against accidental overwrites.

### Optional local models

Storage, manual editing and lexical graph retrieval work without a model. Install and start [Ollama](https://ollama.com/) to enable note extraction and semantic search.

```sh
ollama pull qwen2.5:7b
ollama pull nomic-embed-text
export CG_EMBED_MODEL=nomic-embed-text
pgraph reindex
pgraph serve
```

Set `CG_MODEL` to choose a different extraction model. Semantic search combines lexical candidates with cached entity and fact embeddings, refreshes changed data incrementally, and falls back to lexical retrieval when Ollama is unavailable. On PowerShell, use `$env:CG_EMBED_MODEL = "nomic-embed-text"`. Generate the MCP configuration with the same setting to enable semantic retrieval for the agent.

## Architecture

```mermaid
flowchart LR
    A[Agent] --> M[MCP server]
    B[Browser] --> F[FastAPI]
    M --> C[Python core]
    F --> C
    C --> S[(SQLite + FTS5 + vectors)]
    F --> O[Ollama extraction]
    C -. semantic retrieval .-> E[Ollama embeddings]
```

Both interfaces share the same database and storage rules. The retrieval engine prioritizes exact entities and supported relationship queries, expands the graph when needed and selects active facts within a configurable context budget.

## Evaluation

| Evaluation | Result |
| --- | ---: |
| Frozen retrieval benchmark (50, 150 and 1,000 facts) | 40/40 at each scale |
| Previous holdout evidence recall | 23/24 (95.8%) |
| Previous holdout model answers | 11/12 (91.7%) |
| Fresh daily-workflow evidence recall | 11/13 (84.6%) |
| Fresh daily-workflow model answers | 13/15 (86.7%) |
| Automated tests | 101 passed |

The former holdout is now a regression set. The fresh synthetic daily-workflow set measures generalization, including unanswerable questions. Evidence recall measures whether the required facts were retrieved, while answer accuracy measures the model's final response.

[Detailed methodology, raw results and historical comparisons](benchmark/results.md).

## Docker

```sh
docker build -t pgraph .
docker run --rm -p 127.0.0.1:8000:8000 -v pgraphdata:/data pgraph
```

The named volume persists the personal graph. Container runtime verification remains pending.

## Development

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pip install -e .
python -m pytest -q
python -m benchmark.evaluate_retrieval
```

The shared implementation lives in `cg/`, with packaged browser assets in `cg/assets/`, MCP and HTTP entry points in `server.py` and `api.py`, and reproducible evaluations in `benchmark/`.

## Limitations

Pgraph is designed for trusted local access. Semantic retrieval and unfamiliar relationship questions can still miss important evidence, and model-generated proposals require review. Context token budgets are approximate. Independent daily-use feedback remains pending; see the [pilot checklist](docs/daily-workflow-pilot.md).
