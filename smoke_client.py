"""Talk to the server the way a desktop client does: spawn it over stdio.

    python smoke_client.py                 # list tools
    python smoke_client.py --call fetch_top_stories --limit 3
    python smoke_client.py --call get_story --id 8863

Uses the MCP Python SDK's stdio client, so this is an end-to-end check of
the transport, the tool schemas and (with --call) the Hacker News API.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

HERE = os.path.dirname(os.path.abspath(__file__))


async def run(call: str | None, arguments: dict) -> None:
    params = StdioServerParameters(command=sys.executable, args=[os.path.join(HERE, "server.py")], env=dict(os.environ))
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            print("tools exposed by the server:")
            for t in tools.tools:
                schema = getattr(t, "inputSchema", None) or getattr(t, "input_schema", {})  # SDK 1.x / 2.x naming
                required = schema.get("required", [])
                props = ", ".join(f"{k}{'*' if k in required else ''}" for k in schema.get("properties", {}))
                print(f"  - {t.name}({props})")
            if call:
                result = await session.call_tool(call, arguments)
                print(f"\n{call}({arguments}) ->")
                for block in result.content:
                    text = getattr(block, "text", None)
                    if text is None:
                        continue
                    try:
                        print(json.dumps(json.loads(text), indent=2)[:3000])
                    except ValueError:
                        print(text[:3000])


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--call", help="tool to invoke after listing")
    parser.add_argument("--limit", type=int, help="limit argument for the fetch_* tools")
    parser.add_argument("--id", type=int, help="id argument for get_story")
    args = parser.parse_args(argv)
    arguments = {}
    if args.limit is not None:
        arguments["limit"] = args.limit
    if args.id is not None:
        arguments["id"] = args.id
    asyncio.run(run(args.call, arguments))


if __name__ == "__main__":
    main()
