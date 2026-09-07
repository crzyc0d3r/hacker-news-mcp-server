"""Offline tests: a fixture-backed client, the tool functions, and the MCP tool registry."""

import asyncio
import json
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from hn_client import HackerNewsClient, HackerNewsError, clamp_limit, summarize_item  # noqa: E402

BASE = "https://example.test/v0"

FIXTURES = {
    f"{BASE}/topstories.json": [1, 2, 3, 4],
    f"{BASE}/beststories.json": [3, 1],
    f"{BASE}/newstories.json": [4, 3, 2, 1],
    f"{BASE}/item/1.json": {"id": 1, "type": "story", "title": "First", "url": "https://a.example", "score": 120, "by": "alice", "time": 1700000000, "descendants": 42, "kids": [10, 11]},
    f"{BASE}/item/2.json": {"id": 2, "type": "story", "title": "Second", "url": "https://b.example", "score": 80, "by": "bob", "time": 1700003600, "descendants": 5},
    f"{BASE}/item/3.json": {"id": 3, "type": "story", "title": "Ask HN: Third?", "score": 300, "by": "carol", "time": 1700007200, "descendants": 900, "text": "body"},
    f"{BASE}/item/4.json": None,  # deleted / missing item
    f"{BASE}/item/10.json": {"id": 10, "type": "comment", "by": "dave", "time": 1700000100, "text": "nice", "parent": 1},
}


class FixtureFetcher:
    def __init__(self):
        self.calls = []

    def __call__(self, url):
        self.calls.append(url)
        if url not in FIXTURES:
            raise HackerNewsError(f"HTTP 404 for {url}")
        return FIXTURES[url]


def make_client(**kw):
    fetcher = FixtureFetcher()
    return HackerNewsClient(base_url=BASE, fetch_json=fetcher, **kw), fetcher


class ClientTests(unittest.TestCase):
    def test_story_lists_respect_limit_and_order(self):
        client, fetcher = make_client()
        top = client.stories("top", 2)
        self.assertEqual([s["title"] for s in top], ["First", "Second"])
        new = client.stories("new", 10)
        self.assertEqual([s["id"] for s in new], [3, 2, 1])  # missing item 4 skipped
        best = client.stories("best")
        self.assertEqual([s["id"] for s in best], [3, 1])

    def test_summary_fields(self):
        client, _ = make_client()
        s = client.stories("top", 1)[0]
        self.assertEqual(s["hn_url"], "https://news.ycombinator.com/item?id=1")
        self.assertEqual(s["comments"], 42)
        self.assertEqual(s["posted_at"], "2023-11-14T22:13:20+00:00")
        self.assertEqual(s["score"], 120)

    def test_cache_avoids_refetching(self):
        client, fetcher = make_client(cache_ttl_s=60)
        client.stories("top", 2)
        n = len(fetcher.calls)
        client.stories("top", 2)
        self.assertEqual(len(fetcher.calls), n)
        client.clear_cache()
        client.stories("top", 2)
        self.assertGreater(len(fetcher.calls), n)

    def test_item_errors(self):
        client, _ = make_client()
        with self.assertRaises(HackerNewsError):
            client.item(4)
        with self.assertRaises(HackerNewsError):
            client.item(999)
        with self.assertRaises(ValueError):
            client.item(-1)
        with self.assertRaises(ValueError):
            client.story_ids("hot")

    def test_clamp_limit(self):
        self.assertEqual(clamp_limit(5), 5)
        self.assertEqual(clamp_limit(1000), 100)
        with self.assertRaises(ValueError):
            clamp_limit(0)
        with self.assertRaises(ValueError):
            clamp_limit("ten")

    def test_summarize_comment(self):
        s = summarize_item(FIXTURES[f"{BASE}/item/10.json"])
        self.assertEqual(s["type"], "comment")
        self.assertEqual(s["text"], "nice")
        self.assertIsNone(s["title"])


class ServerTests(unittest.TestCase):
    def setUp(self):
        try:
            import mcp  # noqa: F401
        except ImportError:
            self.skipTest("mcp SDK not installed")
        import server

        self.client, self.fetcher = make_client()
        self.server = server.build_server(self.client)

    def _tools(self):
        return asyncio.run(self.server.list_tools())

    def _call(self, name, args):
        result = asyncio.run(self.server.call_tool(name, args))
        # SDK 2.x returns a CallToolResult; 1.x returns a list of content blocks.
        content = getattr(result, "content", result)
        texts = [getattr(b, "text", None) for b in content if getattr(b, "text", None)]
        parsed = [json.loads(t) for t in texts]
        if len(parsed) == 1 and isinstance(parsed[0], dict):
            return parsed[0]
        return parsed

    @staticmethod
    def _schema(tool):
        return getattr(tool, "inputSchema", None) or getattr(tool, "input_schema")

    def test_four_tools_registered(self):
        names = sorted(t.name for t in self._tools())
        self.assertEqual(names, ["fetch_best_stories", "fetch_new_stories", "fetch_top_stories", "get_story"])
        get_story = next(t for t in self._tools() if t.name == "get_story")
        self.assertIn("id", self._schema(get_story).get("required", []))

    def test_tools_return_stories(self):
        top = self._call("fetch_top_stories", {"limit": 2})
        self.assertEqual([s["title"] for s in top], ["First", "Second"])
        story = self._call("get_story", {"id": 1})
        self.assertEqual(story["kids"], [10, 11])
        self.assertEqual(story["title"], "First")

    def test_missing_story_is_a_tool_error(self):
        try:
            from mcp.server.mcpserver.exceptions import ToolError
        except ImportError:
            from mcp.server.fastmcp.exceptions import ToolError
        with self.assertRaises(ToolError) as ctx:
            asyncio.run(self.server.call_tool("get_story", {"id": 999}))
        self.assertIn("999", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
