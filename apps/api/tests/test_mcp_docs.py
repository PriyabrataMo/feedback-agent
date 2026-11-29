"""
The docs' MCP tool table (apps/web/src/app/docs/mcp/tools.json, rendered by the MCP docs page) is generated from
the server's own tool list, so the page cannot list a tool that does not exist or miss one that does. This test
fails when the two differ. To regenerate the file after changing an operation:

    UPDATE_DOCS=1 uv run pytest tests/test_mcp_docs.py
"""

import json
import os
from pathlib import Path
from typing import Any

import pytest
from app_kit import make_settings
from fastapi import FastAPI

from app.api_docs import TAGS
from app.main import create_app
from app.routes.mcp import tools_of

DOCS_TABLE = Path(__file__).resolve().parents[2] / "web/src/app/docs/mcp/tools.json"


def docs_table(app: FastAPI) -> dict[str, Any]:
    """The tools, grouped by their operation's tag in the order the API document lists the tags."""
    doc = app.openapi()
    groups: dict[str, list[dict[str, Any]]] = {tag["name"]: [] for tag in TAGS}
    for tool in tools_of(app).values():
        operation = doc["paths"][tool.path][tool.method.lower()]
        groups[operation["tags"][0]].append(
            {
                "name": tool.name,
                "does": tool.annotations["title"],
                "scope": tool.scope,
                "destructive": tool.annotations["destructiveHint"],
            }
        )
    return {
        "generated": "by apps/api/tests/test_mcp_docs.py from the MCP server's tool list: do not edit",
        "groups": [{"title": title, "tools": tools} for title, tools in groups.items() if tools],
    }


@pytest.mark.blocking_data_plane  # building the real app opens the data plane's sqlite store
def test_the_docs_tool_table_is_the_servers_tool_list(tmp_path):
    want = docs_table(create_app(make_settings(tmp_path)))
    if os.environ.get("UPDATE_DOCS") == "1":
        DOCS_TABLE.write_text(json.dumps(want, indent=2, ensure_ascii=False) + "\n")
    assert json.loads(DOCS_TABLE.read_text()) == want, (
        "the docs' MCP tool table differs from the server's tools: "
        "run `UPDATE_DOCS=1 uv run pytest tests/test_mcp_docs.py` in apps/api"
    )
