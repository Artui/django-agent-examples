from __future__ import annotations

import socket
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx2
import pytest
import uvicorn
from django.test import Client

from connectors import oauth_flow
from connectors.models import ConnectorClient, ConnectorCredential
from connectors.oauth_mcp_server import oauth_mcp_server
from tests.test_connectors_oauth import (  # noqa: F401
    EDITOR,
    _add,
    _browser,
    notes,
    seeded,
    sign_in,
)
from tests.wire import AUTH


def _consent(location: str) -> dict[str, str]:
    """Allow on the provider's consent page; the callback's path and query, not yet followed."""
    with httpx2.Client(follow_redirects=False) as provider:
        consent = provider.get(location)
        page = consent.headers["location"]
        pending = parse_qs(urlsplit(page).query)["pending"][0]
        allowed = provider.post(page.split("?")[0], data={"pending": pending, "subject": "x"})
    back = urlsplit(allowed.headers["location"])
    return {"path": back.path, **{k: v[0] for k, v in parse_qs(back.query).items()}}


def _refused(provider: Any, back: dict[str, str]) -> bool:
    return not ConnectorCredential.objects.exists() and back["code"] in provider.codes


def _wrong_user(origin: str) -> tuple[Client, dict[str, str]]:
    entry = _add(origin)
    browser = _browser("member")
    begin = browser.get(f"{EDITOR}{entry['id']}/authorize/", headers=AUTH)
    return browser, _consent(begin["Location"])


def _wrong_connector(origin: str) -> tuple[Client, dict[str, str]]:
    first, second = _add(origin), _add(origin, name="Other")
    browser = _browser("demo")
    back = _consent(browser.get(f"{EDITOR}{first['id']}/authorize/")["Location"])
    return browser, {**back, "path": f"{EDITOR}{second['id']}/callback/"}


def _tampered(change: Callable[[dict[str, str]], None]) -> Any:
    def make(origin: str) -> tuple[Client, dict[str, str]]:
        entry = _add(origin)
        browser = _browser("demo")
        back = _consent(browser.get(f"{EDITOR}{entry['id']}/authorize/")["Location"])
        change(back)
        return browser, back

    return make


def _no_issuer(origin: str) -> tuple[Client, dict[str, str]]:
    """The server advertised `iss` in its responses, and this one comes back without it."""
    browser, back = _tampered(lambda back: back.pop("iss", None))(origin)
    session = browser.session
    session[oauth_flow.SESSION_KEY][back["state"]]["iss_supported"] = True
    session.save()
    return browser, back


CALLBACKS = {
    "another user": _wrong_user,
    "another connector": _wrong_connector,
    "another issuer": _tampered(lambda back: back.update(iss="https://evil.example")),
    "no issuer": _no_issuer,
    "an error": _tampered(lambda back: back.update(error="access_denied")),
}


@pytest.mark.parametrize("case", CALLBACKS)
def test_the_callback_refuses_a_mismatched_sign_in(notes: Any, case: str) -> None:
    origin, provider = notes
    browser, back = CALLBACKS[case](origin)
    path = back.pop("path")

    response = browser.get(f"{path}?{urlencode(back)}")

    assert response.status_code in (400, 403), response.content
    assert _refused(provider, back)


def test_the_callback_refuses_a_stale_sign_in(notes: Any, monkeypatch: Any) -> None:
    origin, provider = notes
    entry = _add(origin)
    browser = _browser("demo")
    back = _consent(browser.get(f"{EDITOR}{entry['id']}/authorize/")["Location"])
    path = back.pop("path")
    later = time.time() + oauth_flow.PENDING_SECONDS + 1
    monkeypatch.setattr(oauth_flow, "time", SimpleNamespace(time=lambda: later))

    browser.get(f"{path}?{urlencode(back)}")

    assert _refused(provider, back)


def test_a_state_is_used_once(notes: Any) -> None:
    origin, _ = notes
    entry = _add(origin)
    browser = _browser("demo")
    back = _consent(browser.get(f"{EDITOR}{entry['id']}/authorize/")["Location"])
    path = back.pop("path")

    browser.get(f"{path}?{urlencode(back)}")

    assert ConnectorCredential.objects.count() == 1
    assert back["state"] not in browser.session.get(oauth_flow.SESSION_KEY, {})


def test_an_oauth_connector_refuses_a_pasted_token(notes: Any) -> None:
    origin, _ = notes
    entry = _add(origin)

    response = Client(headers=AUTH).post(
        f"{EDITOR}{entry['id']}/authorize/", '{"token": "pasted"}', content_type="application/json"
    )

    assert response.status_code == 403, response.content
    assert not ConnectorCredential.objects.exists()


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@contextmanager
def _serve(port: int, access_ttl: int) -> Iterator[Any]:
    """The notes server on a fixed port, so a restart is the same address with a blank memory."""
    app, provider = oauth_mcp_server(f"http://127.0.0.1:{port}", access_ttl=access_ttl)
    config = uvicorn.Config(
        app.streamable_http_app(), host="127.0.0.1", port=port, log_level="error"
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.02)
    try:
        yield provider
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def _panel_answers() -> tuple[int, int]:
    client = Client(headers=AUTH, raise_request_exception=False)
    return client.get(f"{EDITOR}available/").status_code, client.get(EDITOR).status_code


def test_an_unreachable_token_endpoint_keeps_the_panel_and_the_sign_in(
    seeded: None, settings: Any
) -> None:
    settings.CONNECTOR_REFRESH_LEEWAY_SECONDS = 0
    port = _free_port()
    with _serve(port, access_ttl=2):
        entry = _add(f"http://127.0.0.1:{port}")
        sign_in(_browser("demo"), entry["id"], "alice")
    time.sleep(2.5)

    assert _panel_answers() == (200, 200)
    assert ConnectorCredential.objects.count() == 1


def test_a_restarted_server_signs_out_and_registers_anew(seeded: None, settings: Any) -> None:
    settings.CONNECTOR_REFRESH_LEEWAY_SECONDS = 0
    port = _free_port()
    origin = f"http://127.0.0.1:{port}"
    with _serve(port, access_ttl=2):
        entry = _add(origin)
        sign_in(_browser("demo"), entry["id"], "alice")
    with _serve(port, access_ttl=2):
        time.sleep(2.5)

        answers = _panel_answers()
        signed_out = not ConnectorCredential.objects.exists()
        again = sign_in(_browser("demo"), entry["id"], "alice")

    assert answers == (200, 200)
    assert signed_out
    assert again.status_code == 200, again.content


def test_signing_out_after_a_restart_lets_the_user_sign_in_again(seeded: None) -> None:
    port = _free_port()
    origin = f"http://127.0.0.1:{port}"
    with _serve(port, access_ttl=300):
        entry = _add(origin)
        sign_in(_browser("demo"), entry["id"], "alice")
    with _serve(port, access_ttl=300):
        out = Client(headers=AUTH).delete(f"{EDITOR}{entry['id']}/authorize/")
        again = sign_in(_browser("demo"), entry["id"], "alice")

    assert out.status_code == 204
    assert again.status_code == 200, again.content
    assert ConnectorClient.objects.count() == 1
