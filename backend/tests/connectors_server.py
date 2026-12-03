from __future__ import annotations

import socket
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager

import uvicorn

from connectors.oauth_mcp_server import InMemoryOAuthProvider, oauth_mcp_server


@contextmanager
def notes_server(access_ttl: int = 30) -> Iterator[tuple[str, InMemoryOAuthProvider]]:
    """The notes server on a real socket: the resolver's client has no transport to swap."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    origin = f"http://127.0.0.1:{port}"
    app, provider = oauth_mcp_server(origin, access_ttl=access_ttl)
    server = uvicorn.Server(
        uvicorn.Config(app.streamable_http_app(), host="127.0.0.1", port=port, log_level="error")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        if time.monotonic() > deadline:
            raise RuntimeError("The notes server did not start.")
        time.sleep(0.02)
    try:
        yield origin, provider
    finally:
        server.should_exit = True
        thread.join(timeout=10)
