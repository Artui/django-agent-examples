from __future__ import annotations

import types
from dataclasses import dataclass
from typing import Any

import httpx2
from django import forms
from django.core.handlers.asgi import ASGIHandler
from django.http import HttpRequest
from django.urls import path
from django_service_specs import (
    DataclassPresenter,
    FormValidator,
    PermissionCheck,
    SelectorKind,
    SelectorSpec,
    ServiceSpec,
)
from django_spec_mcp import MCPServer
from django_spec_mcp.auth import TokenInfo, bearer_challenge
from django_spec_mcp.auth.types.protected_resource_metadata import ProtectedResourceMetadata
from django_spec_mcp.registry.types.ui_resource_meta import UIResourceMeta
from django_spec_mcp.registry.types.ui_tool_meta import UIToolMeta
from django_spec_mcp.types.ui_visibility import UIVisibility
from django_spec_mcp.ui.build_app_document import build_app_document

from connectors.oauth_mcp_server import ROOMS_SCOPE

VIEW_URI = "ui://facilities/rooms"

_VIEW_BODY = """
<style>
#mcp-app-root {
  background: Canvas; color: CanvasText; padding: 14px 16px; border-radius: 10px;
  font: 14px/1.4 system-ui, -apple-system, "Segoe UI", sans-serif;
  --muted: color-mix(in srgb, CanvasText 58%, Canvas); --line: color-mix(in srgb, CanvasText 12%, Canvas);
  --accent: #5b5bd6;
}
h3 { margin: 0; font-size: 15px; font-weight: 600; }
#who { margin: 2px 0 10px; color: var(--muted); font-size: 12px; }
ul { list-style: none; margin: 0; padding: 0; }
li { display: flex; align-items: center; gap: 12px; padding: 10px 0; border-top: 1px solid var(--line); }
.room { flex: 1; min-width: 0; }
.name { font-weight: 600; }
.meta, .note { color: var(--muted); font-size: 12px; }
.note { font-style: italic; }
button {
  flex: none; font: inherit; font-size: 13px; font-weight: 500; padding: 5px 14px;
  border-radius: 999px; border: 1px solid var(--accent); background: transparent;
  color: var(--accent); cursor: pointer;
}
button:hover:not(:disabled) { background: var(--accent); color: white; }
button:disabled { opacity: .5; cursor: default; }
.taken {
  flex: none; font-size: 12px; padding: 4px 10px; border-radius: 999px;
  background: color-mix(in srgb, #30a46c 16%, Canvas); color: #218358;
}
#said { margin: 10px 0 0; font-size: 12px; color: var(--muted); }
#said:empty { display: none; }
</style>
<h3>Rooms, as Facilities sees them</h3>
<p id="who">Waiting for the result...</p>
<ul id="rows"></ul>
<p id="said" role="status"></p>
<script>
function line(className, text) {
  var el = document.createElement("div");
  el.className = className;
  el.textContent = text;
  return el;
}

function draw(data) {
  document.getElementById("who").textContent = "Signed in to Facilities as " + data.signed_in_as;
  var rows = document.getElementById("rows");
  rows.textContent = "";
  data.rooms.forEach(function (room) {
    var li = document.createElement("li");
    var about = document.createElement("div");
    about.className = "room";
    about.append(line("name", room.name));
    about.append(line("meta", "Floor " + room.floor + " \\u00b7 " + room.seats + " seats"));
    if (room.note) { about.append(line("note", room.note)); }
    li.append(about);
    if (room.booked_by) {
      var taken = document.createElement("span");
      taken.className = "taken";
      taken.textContent = "Booked by " + room.booked_by;
      li.append(taken);
    } else {
      var book = document.createElement("button");
      book.type = "button";
      book.textContent = "Book";
      book.setAttribute("aria-label", "Book " + room.name);
      book.addEventListener("click", function () { bookRoom(room.name, book); });
      li.append(book);
    }
    rows.append(li);
  });
}

function bookRoom(name, button) {
  var said = document.getElementById("said");
  button.disabled = true;
  said.textContent = "Booking " + name + "...";
  mcpApp.callTool("book_room", { room: name }).then(function (result) {
    if (result && result.structuredContent && !result.isError) {
      said.textContent = "Booked " + name + ".";
      draw(result.structuredContent);
    } else {
      said.textContent = "Facilities did not book " + name + ".";
      button.disabled = false;
    }
  }, function (error) {
    said.textContent = "Not booked: " + ((error && error.message) || String(error));
    button.disabled = false;
  });
}

mcpApp.onToolResult = draw;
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
    booked_by: str


@dataclass
class Rooms:
    """What `show_rooms` and `book_room` answer, and the view draws."""

    rooms: list[Room]
    signed_in_as: str


class SignedIn(PermissionCheck):
    """Anyone the authorization server vouched for; the backend refuses everyone else first."""

    def has_permission(self, principal: Any, spec: Any) -> bool:
        return bool(getattr(principal, "is_authenticated", False))


_ROOMS = (
    ("Basalt", 2, 8, "Projector replaced on Monday"),
    ("Granite", 2, 4, ""),
    ("Slate", 3, 12, "Whiteboard wall"),
)


class BookingForm(forms.Form):
    room = forms.ChoiceField(choices=[(name, name) for name, *_ in _ROOMS])


class Desk:
    """The bookings one server holds while it runs: a restart frees every room."""

    def __init__(self) -> None:
        self.booked: dict[str, str] = {}

    def rooms(self, *, user: Any) -> Rooms:
        listed = [Room(*row, booked_by=self.booked.get(row[0], "")) for row in _ROOMS]
        return Rooms(rooms=listed, signed_in_as=str(user.pk))

    def book(self, *, user: Any, data: dict[str, Any]) -> Rooms:
        self.booked[data["room"]] = str(user.pk)
        return self.rooms(user=user)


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
    """Facilities at `origin`/mcp/, its view at `view_uri` and one tool only it calls."""
    desk = Desk()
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
            selector=desk.rooms,
            presenter=DataclassPresenter(Rooms),
            permissions=[SignedIn()],
        ),
        name="show_rooms",
        title="Show the rooms",
        description="Every meeting room with its floor, seats and the facilities team's note.",
        ui=UIToolMeta(resource_uri=view_uri),
        include_structured_content=True,
    )
    server.register_tool(
        ServiceSpec(
            service=desk.book,
            validator=FormValidator(BookingForm),
            presenter=DataclassPresenter(Rooms),
            permissions=[SignedIn()],
        ),
        name="book_room",
        title="Book a room",
        description="Book one meeting room for the signed-in person; the rooms view calls it.",
        ui=UIToolMeta(resource_uri=view_uri, visibility=[UIVisibility.APP]),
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
