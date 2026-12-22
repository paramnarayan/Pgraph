# Context Graph

Agents lose project context between conversations, and replaying entire collections of notes costs tokens. Context Graph stores facts about people, projects and tasks with their sources, retrieves a compact context across related entities, and shows how each retrieved fact connects to the query. SQLite holds the graph, including superseded facts. The web explorer and MCP server use the same Python core.

![Recorded demonstration of graph memory](docs/demo.gif)

[Watch the two-minute demo](docs/demo.mp4) or [follow the demo script](docs/demo-script.md). The recording shows a live note extraction, approval, deadline revision, and recall in a fresh Qwen MCP agent conversation.

| Measured check | Result | Dataset |
| --- | --- | --- |
| Graph retrieval fixture | 14/15 expected facts found | 30 demo facts, 15 questions |
| Initial note extraction (Llama 3) | 33.33% precision, 38.46% recall | 10 notes, 13 expected facts |
| Three-method answer benchmark | In progress | 40 questions at each of three scales |

See [the measured results](benchmark/results.md) for the extraction errors, evaluation methods and benchmark results.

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

From a fresh checkout, with Docker running, build the image from the project directory:

```sh
docker build -t context-graph .
```

With the image available locally, start the demo with a single command:

```sh
docker run --rm -p 127.0.0.1:8000:8000 -v cgdata:/data context-graph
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

Use the local source setup above and configure a stdio MCP client such as Claude Desktop. In the client's MCP configuration, add the following entry. Replace `/absolute/path/to/context-graph` with the checkout's absolute path everywhere it appears (on Windows, use the virtual environment's `Scripts/python.exe` path and JSON-escaped paths).

```json
{
  "mcpServers": {
    "context-graph": {
      "command": "/absolute/path/to/context-graph/.venv/bin/python",
      "args": ["/absolute/path/to/context-graph/server.py"],
      "env": {
        "CG_DB": "/absolute/path/to/context-graph/context.db"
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
docker run --rm -p 127.0.0.1:8000:8000 -v cgdata:/data -e OLLAMA_HOST=http://host.docker.internal:11434 -e CG_MODEL=qwen2.5:7b context-graph
```

On Linux Docker Engine, add `--add-host=host.docker.internal:host-gateway` before the image name. Ensure Ollama is listening on an address reachable from the container; its bind address can be configured via `OLLAMA_HOST` when launching the host service. See the [Docker host connection guide](https://docs.docker.com/reference/cli/docker/container/run/#add-host) and [Ollama environment configuration](https://docs.ollama.com/faq).

## Development checks

Run the automated tests from the activated virtual environment:

```sh
python -m pytest -q
```

With Ollama and the model running, evaluate extraction on the labelled notes fixture:

```sh
python extract.py --evaluate
```

The demo fixture is in `tests/data/retrieval.json`. The GitHub Actions workflow runs the automated tests on pushes and pull requests. Local tests passed. A remote CI run has yet to be verified. Docker packaging is provided, with the runtime persistence smoke test pending because Docker was unavailable on the development machine.

## Limits and roadmap

- Retrieval uses lexical matching and bounded graph traversal. Synonyms, indirect questions and facts beyond the selected seeds or hop budget can be missed. The token estimate uses four characters per token, and model token counts can differ.
- Model extraction is optional and imperfect. Schema validation checks response structure, while human approval is required to assess factual accuracy, unsupported claims and embedded instructions. Review every proposed fact and its source.
- The local application assumes trusted access to its database and tools. It has no accounts, permissions or multi-tenant hosting. Agents should treat saved facts and sources as data.
- Future work could explore embeddings, LadybugDB, note and task integrations, and shared permissions.
