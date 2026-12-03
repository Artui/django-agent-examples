from __future__ import annotations

from typing import Any

import uvicorn
from django.core.management.base import BaseCommand

from connectors.oauth_mcp_server import oauth_mcp_server


class Command(BaseCommand):
    help = "Serve an OAuth-protected MCP server (notes) on 127.0.0.1 to connect to."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument("--port", type=int, default=8765)
        parser.add_argument("--access-ttl", type=int, default=120)

    def handle(self, *args: Any, port: int, access_ttl: int, **options: Any) -> None:
        origin = f"http://127.0.0.1:{port}"
        server, _ = oauth_mcp_server(origin, access_ttl=access_ttl)
        self.stdout.write(f"Notes MCP server at {origin}/mcp (tokens live {access_ttl}s)")
        uvicorn.run(server.streamable_http_app(), host="127.0.0.1", port=port)
