import asyncio
from contextlib import asynccontextmanager
import json
from pathlib import Path
import sys

from mcp import ClientSession, StdioServerParameters, types
from mcp.client.stdio import stdio_client


# Connect to a fresh MCP server process using the test database.
@asynccontextmanager
async def graph_session(tmp_path):
    server = Path(__file__).resolve().parents[1] / "server.py"
    params = StdioServerParameters(
        command=sys.executable,
        args=[str(server)],
        env={"CG_DB": str(tmp_path / "context.db")},
        cwd=tmp_path,
    )
    async with asyncio.timeout(15):
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                yield session


# Check the tool result and extract its text.
def result_text(result, *, error=False):
    assert bool(result.isError) == error
    assert len(result.content) == 1
    assert isinstance(result.content[0], types.TextContent)
    return result.content[0].text


# Read the saved fact ID from a successful response.
def saved_id(result):
    text = result_text(result)
    assert text.startswith("Saved as #")
    return int(text.removeprefix("Saved as #"))


# Verify mcp persists updates and forget across sessions.
def test_mcp_persists_updates_and_forget_across_sessions(tmp_path):
    # Exercise fact changes across separate MCP connections.
    async def run():
        async with graph_session(tmp_path) as session:
            tools = await session.list_tools()
            assert {tool.name for tool in tools.tools} == {
                "add_fact", "update_fact", "get_context", "forget"
            }
            original = saved_id(await session.call_tool("add_fact", {
                "subject": "Billing API",
                "relation": "deadline",
                "object": "18 Dec",
                "source": "Planning meeting",
            }))
            active = saved_id(await session.call_tool("update_fact", {
                "fact_id": original,
                "object": "20 Dec",
                "source": "Revised schedule",
            }))
            assert active != original

        async with graph_session(tmp_path) as session:
            context = result_text(await session.call_tool("get_context", {
                "query": "What is the Billing API deadline?",
            }))
            assert "20 Dec" in context
            assert "Revised schedule" in context
            assert "18 Dec" not in context
            assert "Planning meeting" not in context
            explanation = json.loads(result_text(await session.call_tool(
                "get_context", {"query": "Billing API", "explain": True}
            )))
            assert explanation["context"] == context
            assert explanation["facts"][0]["fact_id"] == active
            assert explanation["estimated_tokens"] == (len(context) + 3) // 4
            assert explanation["seed_ids"]

            assert result_text(await session.call_tool(
                "forget", {"fact_id": active}
            )) == "Deleted"
            assert result_text(await session.call_tool(
                "get_context", {"query": "Billing API"}
            )) == "No facts found"
            for tool, args in [
                ("forget", {"fact_id": active}),
                ("update_fact", {"fact_id": 9999, "object": "21 Dec", "source": "Test"}),
            ]:
                assert "No such fact" in result_text(
                    await session.call_tool(tool, args), error=True
                )

        async with graph_session(tmp_path) as session:
            assert result_text(await session.call_tool(
                "get_context", {"query": "Billing API"}
            )) == "No facts found"

    asyncio.run(run())
