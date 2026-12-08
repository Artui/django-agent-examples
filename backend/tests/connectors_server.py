from __future__ import annotations

import json
import socket
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import uvicorn

from connectors.oauth_mcp_server import InMemoryOAuthProvider, oauth_mcp_server
from connectors.rooms_mcp_server import VIEW_URI, rooms_asgi_app, rooms_mcp_server


@contextmanager
def notes_server(access_ttl: int = 30) -> Iterator[tuple[str, InMemoryOAuthProvider]]:
    """The notes server on a real socket: the resolver's client has no transport to swap."""
    port = free_port()
    origin = f"http://127.0.0.1:{port}"
    app, provider = oauth_mcp_server(origin, access_ttl=access_ttl)
    with _served(app.streamable_http_app(), port):
        yield origin, provider


@contextmanager
def rooms_server(
    issuer: str, port: int, view_uri: str = VIEW_URI, methods: list[str] | None = None
) -> Iterator[str]:
    """The facilities server at a fixed port; `methods` records each JSON-RPC method it gets."""
    origin = f"http://127.0.0.1:{port}"
    app = rooms_asgi_app(rooms_mcp_server(origin, issuer=issuer, view_uri=view_uri))
    with _served(app if methods is None else _recording(app, methods), port):
        yield origin


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _recording(app: Any, methods: list[str]) -> Any:
    async def recorded(scope: Any, receive: Any, send: Any) -> None:
        async def read() -> Any:
            message = await receive()
            if message.get("body", b"").startswith(b"{"):
                methods.append(json.loads(message["body"]).get("method", ""))
            return message

        await app(scope, read, send)

    return recorded


@contextmanager
def _served(app: Any, port: int) -> Iterator[None]:
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        if time.monotonic() > deadline:
            raise RuntimeError(f"The server on port {port} did not start.")
        time.sleep(0.02)
    try:
        yield
    finally:
        server.should_exit = True
        thread.join(timeout=10)
