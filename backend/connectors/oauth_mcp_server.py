from __future__ import annotations

import html
import math
import secrets
import time
from dataclasses import dataclass, field
from urllib.parse import urlencode

from mcp.server import MCPServer
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    RefreshToken,
    TokenError,
    construct_redirect_uri,
)
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

ROOMS_SCOPE = "rooms"

_CONSENT = """<!doctype html><html><head><meta charset="utf-8"><title>Sign in to Notes</title>
<style>body{{font:15px system-ui;max-width:26rem;margin:4rem auto;padding:0 1rem}}
input,button{{font:inherit;padding:.4rem .6rem}}button{{margin-top:.8rem}}</style></head>
<body><h1>Notes</h1><p><b>{client}</b> asks for access: {scopes}.</p>
<form method="post"><input type="hidden" name="pending" value="{pending}">
<label>Sign in as <input name="subject" value="you" required></label><br>
<button>Allow</button></form></body></html>"""


@dataclass
class InMemoryOAuthProvider:
    """An authorization server that keeps everything in memory and asks one question: who
    signs in. Access tokens live `access_ttl` seconds; refresh tokens rotate on each use."""

    issuer: str
    access_ttl: int = 30
    clients: dict[str, OAuthClientInformationFull] = field(default_factory=dict)
    pending: dict[str, tuple[OAuthClientInformationFull, AuthorizationParams]] = field(
        default_factory=dict
    )
    codes: dict[str, AuthorizationCode] = field(default_factory=dict)
    access: dict[str, AccessToken] = field(default_factory=dict)
    refresh: dict[str, RefreshToken] = field(default_factory=dict)
    refreshes: int = 0

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        return self.clients.get(client_id)

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        self.clients[client_info.client_id or ""] = client_info

    async def authorize(
        self, client: OAuthClientInformationFull, params: AuthorizationParams
    ) -> str:
        key = secrets.token_urlsafe(16)
        self.pending[key] = (client, params)
        return f"{self.issuer}/consent?{urlencode({'pending': key})}"

    def approve(self, key: str, subject: str) -> str:
        client, params = self.pending.pop(key)
        code = secrets.token_urlsafe(24)
        self.codes[code] = AuthorizationCode(
            code=code,
            scopes=params.scopes or ["notes"],
            expires_at=time.time() + 300,
            client_id=client.client_id or "",
            code_challenge=params.code_challenge,
            redirect_uri=params.redirect_uri,
            redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly,
            resource=params.resource,
            subject=subject,
        )
        return construct_redirect_uri(
            str(params.redirect_uri), code=code, state=params.state, iss=self.issuer
        )

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        return self.codes.get(authorization_code)

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        self.codes.pop(authorization_code.code, None)
        return self._issue(
            authorization_code.client_id,
            authorization_code.scopes,
            authorization_code.resource,
            authorization_code.subject,
        )

    async def load_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: str
    ) -> RefreshToken | None:
        return self.refresh.get(refresh_token)

    async def exchange_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: RefreshToken, scopes: list[str]
    ) -> OAuthToken:
        if self.refresh.pop(refresh_token.token, None) is None:
            raise TokenError("invalid_grant", "The refresh token was already used.")
        self.refreshes += 1
        return self._issue(
            refresh_token.client_id,
            scopes or refresh_token.scopes,
            refresh_token.resource,
            refresh_token.subject,
        )

    async def load_access_token(self, token: str) -> AccessToken | None:
        found = self.access.get(token)
        if found is None or (found.expires_at is not None and found.expires_at < time.time()):
            return None
        return found

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        self.access.pop(token.token, None)
        self.refresh.pop(token.token, None)

    def _issue(
        self, client_id: str, scopes: list[str], resource: str | None, subject: str | None
    ) -> OAuthToken:
        access, refresh = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
        expires = math.ceil(time.time()) + self.access_ttl
        common = {"client_id": client_id, "scopes": scopes, "resource": resource}
        self.access[access] = AccessToken(
            token=access, expires_at=expires, subject=subject, **common
        )
        self.refresh[refresh] = RefreshToken(token=refresh, subject=subject, **common)
        return OAuthToken(
            access_token=access,
            expires_in=self.access_ttl,
            refresh_token=refresh,
            scope=" ".join(scopes),
        )


def oauth_mcp_server(
    origin: str, *, access_ttl: int = 30
) -> tuple[MCPServer, InMemoryOAuthProvider]:
    """A notes server behind OAuth at `origin`/mcp; its authorization server also serves rooms."""
    provider = InMemoryOAuthProvider(issuer=origin, access_ttl=access_ttl)
    server = MCPServer(
        "Notes",
        auth_server_provider=provider,
        auth=AuthSettings(
            issuer_url=origin,
            resource_server_url=f"{origin}/mcp",
            validate_token_resource=True,
            client_registration_options=ClientRegistrationOptions(
                enabled=True, valid_scopes=["notes", ROOMS_SCOPE], default_scopes=["notes"]
            ),
            revocation_options=RevocationOptions(enabled=True),
            required_scopes=["notes"],
        ),
    )
    notes: dict[str, list[str]] = {}

    @server.custom_route("/consent", methods=["GET", "POST"])
    async def consent(request: Request) -> Response:
        if request.method == "GET":
            key = request.query_params.get("pending", "")
            if key not in provider.pending:
                return HTMLResponse("Unknown sign-in.", status_code=400)
            client, params = provider.pending[key]
            scopes = ", ".join(params.scopes or ["notes"])
            page = _CONSENT.format(
                client=html.escape(client.client_name or "An app"),
                scopes=html.escape(scopes),
                pending=html.escape(key),
            )
            return HTMLResponse(page)
        form = await request.form()
        key, subject = str(form.get("pending", "")), str(form.get("subject", "")).strip()
        if key not in provider.pending or not subject:
            return HTMLResponse("Unknown sign-in.", status_code=400)
        return RedirectResponse(provider.approve(key, subject), status_code=302)

    @server.custom_route("/introspect", methods=["POST"])
    async def introspect(request: Request) -> Response:
        """RFC 7662 for the rooms server, which holds no tokens; a real one authenticates it."""
        found = await provider.load_access_token(str((await request.form()).get("token", "")))
        if found is None:
            return JSONResponse({"active": False})
        return JSONResponse(
            {
                "active": True,
                "sub": found.subject,
                "scope": " ".join(found.scopes),
                "aud": found.resource,
                "exp": found.expires_at,
                "client_id": found.client_id,
            }
        )

    @server.tool()
    def whoami() -> str:
        """Who the connection is signed in as."""
        return _subject()

    @server.tool()
    def add_note(text: str) -> str:
        """Add a note to the signed-in person's notes."""
        notes.setdefault(_subject(), []).append(text)
        return f"Saved. {len(notes[_subject()])} notes."

    @server.tool()
    def list_notes() -> list[str]:
        """The signed-in person's notes, oldest first."""
        return notes.get(_subject(), [])

    return server, provider


def _subject() -> str:
    token = get_access_token()
    return (token.subject if token else None) or "nobody"
