from __future__ import annotations

from typing import Any

import uvicorn
from django.core.management.base import BaseCommand

from connectors.rooms_mcp_server import VIEW_URI, rooms_asgi_app, rooms_mcp_server


class Command(BaseCommand):
    help = "Serve the facilities MCP server, whose tool has a view, signing in at the notes one."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument("--port", type=int, default=8766)
        parser.add_argument("--issuer", default="http://127.0.0.1:8765")
        parser.add_argument("--view-uri", default=VIEW_URI)

    def handle(self, *args: Any, port: int, issuer: str, view_uri: str, **options: Any) -> None:
        origin = f"http://127.0.0.1:{port}"
        server = rooms_mcp_server(origin, issuer=issuer, view_uri=view_uri)
        self.stdout.write(f"Facilities MCP server at {origin}/mcp/ (view {view_uri})")
        uvicorn.run(rooms_asgi_app(server), host="127.0.0.1", port=port)
