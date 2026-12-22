# Two-minute Context Graph demo

The [recorded demonstration](demo.mp4) runs for about two minutes. The [short GIF](demo.gif) previews the same workflow. The recording used a local SQLite database seeded with 30 facts, Chrome, Ollama `llama3:latest` for extraction and a fresh `qwen3.5:9b` MCP agent conversation. Captions and the live agent transcript were overlaid in the recording.

## Prepare

From a source installation, activate the environment and start Ollama. Use a fresh database file for repeatability, an installed extraction model and the same absolute `CG_DB` path in the web server and MCP client configuration.

```sh
export CG_DB="$PWD/demo.db"
export CG_MODEL=llama3:latest
python seed.py
python -m uvicorn api:app --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000`. Use the [README](../README.md) MCP configuration with `demo.db` as its shared database.

The demo stores `person → owns → project` and `project → owner → person` as independent assertions. Updating the project’s owner supersedes its previous owner fact. Revising a person’s `owns` assertion requires a separate edit.

## Record

| Approximate time | Action | Narration |
| --- | --- | --- |
| 0:00–0:25 | Search `Asha` with a 250-token budget and select the Billing API owner fact. | The agent's memory is stored as a graph. Retrieved facts include a source and the distance from a search match. Selecting a fact highlights the path. |
| 0:25–0:55 | Paste `Atlas API has status ready. Atlas UI has status blocked.` with source `demo meeting note`. Request proposals and inspect the Atlas API status. Approve that fact only. | A local model proposes facts. The graph changes only after approval. Check the object kind, value and source before saving. |
| 0:55–1:15 | Find the current Billing API deadline and PATCH the fact to `22 Dec` with source `revised planning meeting`. Refresh and search `Billing API deadline` with a 250-token budget. | A revision preserves the previous fact in history and makes the updated value current. |
| 1:15–1:45 | Open a fresh model conversation connected to the MCP server and ask `What is the Billing API deadline?` | The agent calls `get_context` and recalls December 22nd, sourced to the revised planning meeting. |
| 1:45–2:00 | Select `Billing API | deadline | 22 Dec` in the web explorer. | The path and source connect the answer to persistent stored memory. |

The recording used the HTTP API to revise the deadline. For manual reproduction, find the current Billing API deadline in `GET /facts`, substitute its ID for `FACT_ID` in the following command, and verify the prior value via `GET /facts?include_history=true`.

```sh
curl -X PATCH 'http://127.0.0.1:8000/facts/FACT_ID' \
  -H 'Content-Type: application/json' \
  -d '{"object":"22 Dec","source":"revised planning meeting"}'
```

If the extraction model proposes a different fact, verify and approve only the correctly asserted Atlas API status. Generation and retrieval quality are measured in [benchmark/results.md](../benchmark/results.md).
