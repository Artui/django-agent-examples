from __future__ import annotations

import types
from dataclasses import dataclass
from typing import Any

import httpx2
from django.core.handlers.asgi import ASGIHandler
from django.http import HttpRequest
from django.urls import path
from django_service_specs import DataclassPresenter, PermissionCheck, SelectorKind, SelectorSpec
from django_spec_mcp import MCPServer
from django_spec_mcp.auth import TokenInfo, bearer_challenge
from django_spec_mcp.auth.types.protected_resource_metadata import ProtectedResourceMetadata
from django_spec_mcp.registry.types.ui_resource_meta import UIResourceMeta
from django_spec_mcp.registry.types.ui_tool_meta import UIToolMeta
from django_spec_mcp.ui.build_app_document import build_app_document

from connectors.oauth_mcp_server import ROOMS_SCOPE

VIEW_URI = "ui://facilities/rooms"

_VIEW_BODY = """
<style>
#mcp-app-root { background: Canvas; color: CanvasText; padding: 8px; border-radius: 6px; }
table { border-collapse: collapse; width: 100%; }
th, td { text-align: left; padding: 2px 8px 2px 0; }
</style>
<h3>Rooms, as Facilities sees them</h3>
<p id="who">Waiting for the result...</p>
<table><thead><tr><th>Room</th><th>Floor</th><th>Seats</th><th>Note</th></tr></thead>
<tbody id="rows"></tbody></table>
<script>
mcpApp.onToolResult = function (data) {
  document.getElementById("who").textContent = "Signed in to Facilities as " + data.signed_in_as;
  var rows = document.getElementById("rows");
  rows.textContent = "";
  data.rooms.forEach(function (room) {
    var tr = document.createElement("tr");
    [room.name, room.floor, room.seats, room.note].forEach(function (value) {
      var td = document.createElement("td");
      td.textContent = String(value);
      tr.append(td);
    });
    rows.append(tr);
  });
};
</script>
"""


@dataclass(frozen=True)
class Subject:
    """Whom the token was issued to: a name at the authorization server, not a Django user."""

    pk: str
    is_authenticated: bool = True


@dataclass
class Room:
    """One meeting room, as the facilities team keeps it."""

    name: str
    floor: int
    seats: int
    note: str


@dataclass
class Rooms:
    """What `show_rooms` answers and its view draws."""

    rooms: list[Room]
    signed_in_as: str


class SignedIn(PermissionCheck):
    """Anyone the authorization server vouched for; the backend refuses everyone else first."""

    def has_permission(self, principal: Any, spec: Any) -> bool:
        return bool(getattr(principal, "is_authenticated", False))


def rooms(*, user: Any) -> Rooms:
    return Rooms(
        rooms=[
            Room("Basalt", 2, 8, "Projector replaced on Monday"),
            Room("Granite", 2, 4, ""),
            Room("Slate", 3, 12, "Whiteboard wall"),
        ],
        signed_in_as=str(user.pk),
    )


class IntrospectionBackend:
    """A resource server's half of OAuth: each bearer token is checked at the issuer's RFC 7662
    endpoint, and only one issued for this server (`aud`) with the rooms scope passes."""

    def __init__(self, *, resource: str, issuer: str) -> None:
        self.resource = resource
        self.issuer = issuer

    def authenticate(self, request: HttpRequest) -> TokenInfo | None:
        scheme, _, token = request.headers.get("Authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not token:
            return None
        try:
            answer = httpx2.post(
                f"{self.issuer}/introspect", data={"token": token}, timeout=5
            ).json()
        except (httpx2.HTTPError, ValueError):
            return None
        scopes = tuple(str(answer.get("scope") or "").split())
        audience = str(answer.get("aud") or "")
        if (
            not answer.get("active")
            or ROOMS_SCOPE not in scopes
            or not _same(audience, self.resource)
        ):
            return None
        return TokenInfo(user=Subject(str(answer.get("sub"))), scopes=scopes, audience=audience)

    def protected_resource_metadata(self) -> ProtectedResourceMetadata:
        return ProtectedResourceMetadata(
            resource=self.resource,
            authorization_servers=[self.issuer],
            scopes_supported=[ROOMS_SCOPE],
        )

    def www_authenticate_challenge(
        self, *, scopes: list[str] | None = None, error: str | None = None
    ) -> str:
        return bearer_challenge(
            resource_metadata_url=f"{self.resource}.well-known/oauth-protected-resource",
            scopes=scopes or [ROOMS_SCOPE],
            error=error,
        )


def rooms_mcp_server(origin: str, *, issuer: str, view_uri: str = VIEW_URI) -> MCPServer:
    """Facilities at `origin`/mcp/, one tool with a view at `view_uri`, tokens from `issuer`."""
    server = MCPServer(
        name="facilities",
        auth_backend=IntrospectionBackend(resource=f"{origin}/mcp/", issuer=issuer),
    )
    server.register_ui_resource(
        name="rooms_view",
        uri=view_uri,
        html=build_app_document(_VIEW_BODY, title="Rooms"),
        title="Rooms",
        description="The meeting rooms, their floor, seats and the facilities team's note.",
        ui=UIResourceMeta(),
    )
    server.register_tool(
        SelectorSpec(
            kind=SelectorKind.RETRIEVE,
            selector=rooms,
            presenter=DataclassPresenter(Rooms),
            permissions=[SignedIn()],
        ),
        name="show_rooms",
        title="Show the rooms",
        description="Every meeting room with its floor, seats and the facilities team's note.",
        ui=UIToolMeta(resource_uri=view_uri),
        include_structured_content=True,
    )
    return server


def rooms_asgi_app(server: MCPServer) -> ASGIHandler:
    """The server alone, on its own URLconf, so it can run apart from the gallery's routes."""
    urlconf = types.ModuleType("rooms_mcp_urls")
    urlconf.urlpatterns = [path("mcp/", server.urls), *server.well_known_urls()]
    return _Mounted(urlconf)


class _Mounted(ASGIHandler):
    def __init__(self, urlconf: types.ModuleType) -> None:
        super().__init__()
        self.urlconf = urlconf

    async def get_response_async(self, request: HttpRequest) -> Any:
        request.urlconf = self.urlconf
        return await super().get_response_async(request)


def _same(audience: str, resource: str) -> bool:
    return audience.rstrip("/") == resource.rstrip("/")
