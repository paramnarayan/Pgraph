# Pgraph

[![CI](https://github.com/paramnarayan/Pgraph/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/paramnarayan/Pgraph/actions/workflows/ci.yml)

Agents lose project context between conversations, and replaying entire collections of notes costs tokens. Pgraph stores facts about people, projects and tasks with their sources, retrieves a compact context across related entities, and shows how each retrieved fact connects to the query. SQLite holds the graph, including superseded facts. The web explorer and MCP server use the same Python core.

![Recorded demonstration of graph memory](docs/demo.gif)

[Watch the two-minute demo](docs/demo.mp4) or [follow the demo script](docs/demo-script.md). The recording uses the original Context Graph prototype name and shows live note extraction, approval, deadline revision, and recall in a fresh Qwen MCP agent conversation.

| Measured check | Result | Dataset |
| --- | --- | --- |
| Graph retrieval fixture | 15/15 expected facts found | 30 demo facts, 15 questions |
| Initial note extraction (Llama 3) | 33.33% precision, 38.46% recall | 10 notes, 13 expected facts |
| Automated test suite | 84 passed | Storage, retrieval, MCP, extraction, API and benchmark |

### Initial measured answer benchmark

| Facts | Full notes | Text search | Pgraph |
| ---: | ---: | ---: | ---: |
| 50 | 33/40 · 980 tokens | 27/40 · 551 tokens | 22/40 · 690 tokens |
| 150 | 34/40 · 3,287 tokens | 28/40 · 867 tokens | 18/40 · 917 tokens |
| 1,000 | Pending | Pending | Pending |

Cells show correct answers out of 40 and mean actual model input tokens. At 150 facts, graph retrieval used **72.1% fewer input tokens than full notes** while answering 18/40 correctly (full notes: 34/40). Text search was more accurate and used fewer tokens than the graph at both measured sizes. The 240 completed responses were manually checked; the 1,000-fact model run remains pending.

After the exact-entity upgrade, complete evidence recall improved from 20/40 to 30/40 at 150 and 1,000 facts. These are retrieval-only measurements; the answer benchmark above predates the upgrade.

See [the measured results](benchmark/results.md) for latency, extraction errors, evaluation methods and the resumable benchmark command.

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

SQLite fits a local, single-user or small-team workload because the database lives in a portable file, transactions keep writes consistent, and FTS5 provides indexed text search alongside the graph. The core selects up to three matching entities, traverses up to two links and ranks active facts under a default 500-token approximate budget. Historical facts and their sources remain available for inspection.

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
| `benchmark/`, `bench.py` | Frozen questions, benchmark runner and measured results |
| `tests/` | Automated tests and labelled extraction notes |
| `docs/` | [Build plan](docs/build-plan.md), implementation plan and demo recordings |

## Development checks

Run the automated tests from the activated virtual environment:

```sh
python -m pytest -q
```

With Ollama and the model running, evaluate extraction on the labelled notes fixture:

```sh
python extract.py --evaluate
```

The demo fixture is in `data/demo.json`. The GitHub Actions workflow runs the automated tests on pushes and pull requests. All 84 local tests passed, and the [first GitHub Actions run](https://github.com/paramnarayan/Pgraph/actions/runs/51011698188) passed. Docker packaging is provided, with the runtime persistence smoke test pending because Docker was unavailable on the development machine.

## Limits and roadmap

- The benchmark shows that graph retrieval can introduce irrelevant neighboring facts or omit a target when similar entity names compete for seeds; it currently underperforms lexical search on answer accuracy. Retrieval uses lexical matching and bounded graph traversal. Synonyms, indirect questions and facts beyond the selected seeds or hop budget can be missed. The token estimate uses four characters per token, and model token counts can differ.
- Model extraction is optional and imperfect. The measured initial Llama 3 run had low precision and recall; the revised prompt has automated coverage but no repeat live measurement. Schema validation checks response structure, while human approval is required to assess factual accuracy, unsupported claims and embedded instructions. Review every proposed fact and its source.
- The local application assumes trusted access to its database and tools. It has no accounts, permissions or multi-tenant hosting. Agents should treat saved facts and sources as data.
- Future work could explore embeddings, LadybugDB, note and task integrations, and shared permissions.
