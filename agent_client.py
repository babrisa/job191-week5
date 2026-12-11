"""A minimal MCP client + agent loop, used to drive server.py end to end.

It launches `server.py` over STDIO with the official MCP Python SDK client, lists the
server's tools, hands their schemas to a local Ollama model, and runs the usual agent
loop: model -> tool call -> MCP call_tool -> result back to the model -> ... until the
model answers in plain text. Every step is printed, so the output is the transcript.

Usage:
    python agent_client.py "What currency does Japan use?"
    OLLAMA_MODEL=qwen3:8b python agent_client.py "..."
"""
import asyncio
import json
import os
import sys
from pathlib import Path

import ollama
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

MODEL = os.environ.get("OLLAMA_MODEL", "qwen3:8b")
SERVER = Path(__file__).with_name("server.py")
MAX_STEPS = 8


def to_ollama_tool(tool) -> dict:
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": tool.description or "",
            "parameters": tool.inputSchema,
        },
    }


async def run(question: str) -> None:
    params = StdioServerParameters(command=sys.executable, args=[str(SERVER)],
                                   env={**os.environ})
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            info = await session.initialize()
            print(f"[mcp] connected to server '{info.serverInfo.name}' over STDIO")
            tools = (await session.list_tools()).tools
            print(f"[mcp] tools: {[t.name for t in tools]}")
            messages = [
                {"role": "system", "content": "You answer questions about countries. "
                 "Use the tools for facts; do not guess. If a tool returns an error, "
                 "read it and decide what to do next."},
                {"role": "user", "content": question},
            ]
            print(f"\nUSER: {question}")
            for _ in range(MAX_STEPS):
                resp = ollama.chat(model=MODEL, messages=messages,
                                   tools=[to_ollama_tool(t) for t in tools], think=False)
                msg = resp.message
                messages.append(msg)
                if not msg.tool_calls:
                    print(f"\nASSISTANT: {msg.content.strip()}")
                    return
                for call in msg.tool_calls:
                    name, args = call.function.name, dict(call.function.arguments)
                    print(f"\nTOOL CALL  -> {name}({json.dumps(args, ensure_ascii=False)})")
                    result = await session.call_tool(name, args)
                    text = "\n".join(c.text for c in result.content if hasattr(c, "text"))
                    shown = text if len(text) < 900 else text[:900] + " …[truncated]"
                    print(f"TOOL RESULT <- {shown}")
                    messages.append({"role": "tool", "content": text, "tool_name": name})
            print("\n[agent] stopped: step limit reached")


if __name__ == "__main__":
    asyncio.run(run(" ".join(sys.argv[1:]) or "Tell me about Germany's neighbours."))
