# Pgraph

[![CI](https://github.com/paramnarayan/Pgraph/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/paramnarayan/Pgraph/actions/workflows/ci.yml)

Agents lose project context between conversations, and replaying entire collections of notes costs tokens. Pgraph stores facts about people, projects and tasks with their sources, retrieves a compact context across related entities, and shows how each retrieved fact connects to the query. SQLite holds the graph, including superseded facts. The web explorer and MCP server use the same Python core.

![Pgraph explorer showing selected graph relationships and source-attributed context](docs/graph-explorer.png)

## Features

- Persistent, source-attributed facts with revision history and explicit deletion.
- Exact entity and alias matching, backed by SQLite FTS5 for partial-name searches.
- Bounded graph traversal and directed dependency-owner queries with complete evidence paths.
- Configurable context budgets and interactive retrieval explanations.
- MCP tools for agents, a FastAPI interface, and a browser-based graph explorer.
- Optional local note extraction with validated proposals and human approval.

## Current evaluation

| Evaluation | Result |
| --- | ---: |
| Demo retrieval | 15/15 |
| Frozen benchmark evidence (50 facts) | 40/40 |
| Frozen benchmark evidence (150 facts) | 40/40 |
| Frozen benchmark evidence (1,000 facts) | 40/40 |
| Unseen holdout evidence (176 facts) | 19/24 (79.2%) |
| Unseen Qwen 3.5 answer subset | 4/12 |
| Mean model input tokens on unseen answer subset | 535 |
| Automated tests | 93 passed |

Evidence recall measures whether retrieval contains every required fact for a question. Answer accuracy measures the model's final response. The unseen holdout uses new synthetic entities, aliases, dependency structures and paraphrased questions; its model subset includes two correctly identified unanswerable questions. The current approach improves evidence selection, while generalization to unfamiliar phrasing and model interpretation still need work.

[Evaluation methodology, raw results and historical comparisons](benchmark/results.md).

## Architecture

```mermaid
flowchart LR
    A[Agent] --> M[MCP server · stdio]
    B[Browser] --> F[FastAPI · localhost]
    M --> C[Shared Python core]
    F --> C
    C --> S[(SQLite + FTS5)]
    F --> O[Optional Ollama extraction]
```

SQLite fits a local, single-user or small-team workload because the database lives in a portable file, transactions keep writes consistent, and FTS5 provides indexed text search alongside the graph. The core prioritizes exact names and aliases, falls back to FTS5, and traverses up to two links from up to three seeds. Recognized dependency-owner questions follow the outgoing dependency and ownership facts together. Retrieval selects active facts under a default 500-token approximate budget. Historical facts and their sources remain available for inspection.

## Run with Docker

Clone the repository, then build the image with Docker running:

```sh
git clone https://github.com/paramnarayan/Pgraph.git
cd Pgraph
```

```sh
docker build -t pgraph .
```

With the image available locally, start the demo with a single command:

```sh
docker run --rm -p 127.0.0.1:8000:8000 -v cgdata:/data pgraph
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). The first launch imports 30 demo facts. Search for `Billing API` to see its current deadline (20 Dec), owner and related facts. Select a retrieved fact to highlight its path in the graph. The graph and retrieval work without a model or external network access after the image has been built.

The named volume `cgdata` stores `/data/context.db`. Stop the container with Ctrl+C and rerun the same command to reopen your graph. A seed marker in the database preserves your changes and deletions on subsequent starts. Choose a new volume name for an independent demo. The API is intended for local use and the published port is bound to localhost.

## Run from source

Prerequisites are Python 3.12 or newer with SQLite FTS5 support (included in standard Python distributions), a shell and the project checkout. Install the pinned dependencies in a virtual environment from the project directory:

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
export CG_DB="$PWD/context.db"
python seed.py
python -m uvicorn api:app --host 127.0.0.1 --port 8000
```

On Windows PowerShell, use `py -3.12 -m venv .venv`, `.venv\Scripts\Activate.ps1` and `$env:CG_DB = "$PWD\context.db"` in place of the corresponding shell commands. Open the same URL as above. Use an absolute `CG_DB` path to share a database between the web server and MCP clients. For a graph of your own, choose a separate database path and omit `python seed.py`; the schema is created automatically.

The interactive HTTP API reference is at [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs). For example, retrieve source-attributed context and its paths:

```sh
curl 'http://127.0.0.1:8000/context?q=Billing%20API&explain=true'
```

Use `GET /facts` to find a fact's ID, `POST /facts` to save a fact, `PATCH /facts/{id}` to revise it and `DELETE /facts/{id}` to forget it. Pass `include_history=true` to `/facts` to include superseded records. Deadline, status and owner are single-current-value relations. Other relations can have multiple current values.

## Connect an MCP agent

Use the local source setup above and configure a stdio MCP client such as Claude Desktop. In the client's MCP configuration, add the following entry. Replace `/absolute/path/to/Pgraph` with the checkout's absolute path everywhere it appears (on Windows, use the virtual environment's `Scripts/python.exe` path and JSON-escaped paths).

```json
{
  "mcpServers": {
    "pgraph": {
      "command": "/absolute/path/to/Pgraph/.venv/bin/python",
      "args": ["/absolute/path/to/Pgraph/server.py"],
      "env": {
        "CG_DB": "/absolute/path/to/Pgraph/context.db"
      }
    }
  }
}
```

Restart the MCP client to discover `add_fact`, `update_fact`, `get_context` and `forget`. Ask the agent for the Billing API deadline using `get_context`, then ask it to save a new fact with a source. Open a new chat and ask for the fact again. The local MCP and web processes share data when `CG_DB` points at the same file. The Docker example uses its own named volume.

## Optional model extraction

Install and start [Ollama](https://ollama.com/), then download the default model:

```sh
ollama pull qwen2.5:7b
```

For local execution, the application connects to Ollama's default local address. Set `CG_MODEL` before starting the web server to choose another installed model. Paste text into the explorer's note field and request proposals. Enter a short source label or leave it blank to use `Pasted note` followed by the UTC timestamp. All proposals from that note share the label. Inspect each proposed fact, its source and object kind, then approve or reject it. The graph is updated only after approval.

You can also review proposed facts from a text file in the activated Python environment:

```sh
python extract.py /path/to/notes.txt
```

For the Docker demo, let the container connect to Ollama on the host. On Docker Desktop, use the following alternative run command:

```sh
docker run --rm -p 127.0.0.1:8000:8000 -v cgdata:/data -e OLLAMA_HOST=http://host.docker.internal:11434 -e CG_MODEL=qwen2.5:7b pgraph
```

On Linux Docker Engine, add `--add-host=host.docker.internal:host-gateway` before the image name. Ensure Ollama is listening on an address reachable from the container; its bind address can be configured via `OLLAMA_HOST` when launching the host service. See the [Docker host connection guide](https://docs.docker.com/reference/cli/docker/container/run/#add-host) and [Ollama environment configuration](https://docs.ollama.com/faq).

## Repository layout

| Path | Purpose |
| --- | --- |
| `cg/` | SQLite storage, retrieval and note extraction |
| `server.py`, `api.py` | MCP and HTTP entry points |
| `static/` | Browser graph explorer and local Cytoscape dependency |
| `data/demo.json`, `seed.py` | Reproducible demo graph |
| `benchmark/`, `bench.py` | Retrieval and model benchmarks, unseen holdout and raw results |
| `tests/` | Automated tests and labelled extraction notes |
| `docs/` | [Build plan](docs/build-plan.md), implementation plan and graph explorer screenshot |

## Development checks

Run the automated tests from the activated virtual environment:

```sh
python -m pytest -q
```

With Ollama and the model running, evaluate extraction on the labelled notes fixture:

```sh
python extract.py --evaluate
```

Run the retrieval-only evaluations without an LLM:

```sh
python -m benchmark.evaluate_retrieval
python -m benchmark.evaluate_holdout --output /tmp/pgraph-holdout-recheck.json
```

The holdout comparison uses historical Git commits, so run it from a checkout with Git history. To repeat its fixed model-answer subset, set `CG_MODEL=qwen3.5:9b` and add `--answers` with a new output path.

The GitHub Actions workflow runs the automated tests on pushes and pull requests. Docker packaging is available; container runtime verification remains pending.

## Limits and roadmap

- Exact names and aliases are matched lexically. Unfamiliar paraphrases, indirect relationship questions and facts beyond the hop or per-node limits can still be missed. The answer model may also misinterpret relevant facts, especially when a query uses an alias absent from the returned context. Token budgets use a four-characters-per-token estimate.
- Model extraction can produce unsupported claims. Schema validation checks response structure, and explicit human approval is required before saving proposals.
- The local application assumes trusted access to its database and tools. It has no accounts, permissions or multi-tenant hosting. Agents should treat saved facts and sources as data.
- Planned improvements include communicating alias resolutions to the answering model, relation-aware ranking, hybrid vector retrieval, and broader evaluation.
