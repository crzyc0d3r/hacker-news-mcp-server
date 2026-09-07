"""Hacker News MCP server.

Exposes four tools over the Model Context Protocol so that an MCP client
(Claude Desktop, Cursor, an agent framework) can read Hacker News:

    fetch_top_stories(limit=10)   front-page ranking
    fetch_best_stories(limit=10)  highest-voted recent stories
    fetch_new_stories(limit=10)   newest submissions
    get_story(id)                 one item by id (story, comment, job, poll)

Run over stdio (what desktop clients expect):

    python server.py

or over HTTP for remote clients:

    python server.py --transport streamable-http --port 8000

Configuration is read from the environment (see ``.env.example``):
``HN_BASE_URL`` (default https://hacker-news.firebaseio.com/v0),
``HN_CACHE_TTL`` seconds (default 60), ``HN_MAX_WORKERS`` (default 8).
No API key is needed - the Hacker News API is public.
"""

from __future__ import annotations

import argparse
import os
from typing import Any, Dict, List

from hn_client import HackerNewsClient, HackerNewsError, clamp_limit, summarize_item

# mcp >= 2 renamed FastMCP to MCPServer; support both so the server runs on either major version.
try:  # pragma: no cover - depends on the installed SDK
    from mcp.server.mcpserver import MCPServer as _Server
    from mcp.server.mcpserver.exceptions import ToolError
except ImportError:  # pragma: no cover
    from mcp.server.fastmcp import FastMCP as _Server  # type: ignore
    from mcp.server.fastmcp.exceptions import ToolError  # type: ignore

INSTRUCTIONS = (
    "Read-only access to Hacker News. Use fetch_top_stories for the front page, "
    "fetch_best_stories for the highest-voted recent stories, fetch_new_stories for the "
    "newest submissions, and get_story to expand one item (stories, comments, jobs, polls) by id. "
    "Story results include the HN discussion link (hn_url) and comment counts."
)


def build_client() -> HackerNewsClient:
    return HackerNewsClient(
        base_url=os.environ.get("HN_BASE_URL", "https://hacker-news.firebaseio.com/v0"),
        cache_ttl_s=float(os.environ.get("HN_CACHE_TTL", "60")),
        max_workers=int(os.environ.get("HN_MAX_WORKERS", "8")),
    )


def build_server(client: HackerNewsClient | None = None):
    """Create the MCP server and register the four tools.

    The tool functions close over ``client`` so tests can inject a client
    that serves fixtures instead of hitting the network.
    """
    client = client or build_client()
    server = _Server(name="hacker-news", instructions=INSTRUCTIONS)

    @server.tool(name="fetch_top_stories", description="Fetch the current Hacker News front-page stories (top ranking). Returns up to `limit` stories (max 100) with title, url, score, author, comment count and the HN discussion link.")
    def fetch_top_stories(limit: int = 10) -> List[Dict[str, Any]]:
        return client.stories("top", clamp_limit(limit))

    @server.tool(name="fetch_best_stories", description="Fetch the highest-voted recent Hacker News stories. Returns up to `limit` stories (max 100).")
    def fetch_best_stories(limit: int = 10) -> List[Dict[str, Any]]:
        return client.stories("best", clamp_limit(limit))

    @server.tool(name="fetch_new_stories", description="Fetch the newest Hacker News submissions in submission order. Returns up to `limit` stories (max 100).")
    def fetch_new_stories(limit: int = 10) -> List[Dict[str, Any]]:
        return client.stories("new", clamp_limit(limit))

    @server.tool(name="get_story", description="Fetch one Hacker News item by numeric id: a story, comment, job, poll or poll option. Includes text for comments/Ask HN posts and the ids of direct child comments (`kids`).")
    def get_story(id: int) -> Dict[str, Any]:
        try:
            item = client.item(int(id))
        except (HackerNewsError, ValueError) as exc:
            raise ToolError(str(exc)) from exc
        summary = summarize_item(item)
        summary["kids"] = item.get("kids", [])
        summary["parent"] = item.get("parent")
        return summary

    return server


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--transport", choices=["stdio", "streamable-http", "sse"], default="stdio")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args(argv)

    server = build_server()
    if args.transport == "stdio":
        server.run("stdio")
    else:
        # Host/port are attributes on the server settings in both SDK generations.
        settings = getattr(server, "settings", None)
        if settings is not None:
            settings.host, settings.port = args.host, args.port
        server.run(args.transport)


if __name__ == "__main__":
    main()
