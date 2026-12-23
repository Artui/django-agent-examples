from __future__ import annotations

from django.conf import settings
from django.contrib import admin
from django.contrib.staticfiles.urls import staticfiles_urlpatterns
from django.urls import include, path
from django_ag_ui import AgentsDirectory

from agent.admin_server import agent as admin_agent
from agent.answers_server import answers, team_answers
from agent.mcp_server import agent as mcp_agent
from agent.server import agent as spa_agent
from board.pages import AddEventPage, EventListPage
from demo.demo_login import demo_login
from demo.sandbox_proxy import sandbox_proxy
from support.views import ImpersonationState

# One directory over the three agents. Each mount admits the caller its own way,
# so the token-authenticated home lists `board` and `mcp`, and a staff session `admin`.
agents_home = AgentsDirectory([spa_agent, admin_agent, mcp_agent])

urlpatterns = [
    path("api/", include("board.urls")),
    path("api/impersonation/", ImpersonationState.as_view(), name="impersonation"),
    path("board/", EventListPage.as_view(), name="board"),
    path("board/add/", AddEventPage.as_view(), name="board-add"),
    path("support/", include("support.urls")),
    path("agent/", spa_agent.urls),
    path("admin/", admin.site.urls),
    path("admin-agent/", admin_agent.urls),
    path("mcp-agent/", mcp_agent.urls),
    path("agents-home/", agents_home.urls),
    # Kept out of the directory: an answer is not a conversation, so no inbox lists it.
    path("answers/team/", team_answers.urls),
    path("answers/", answers.urls),
    # MCP Apps views are framed through this page, which the apps load from this
    # origin rather than their own, so a view never shares an origin with the page.
    path("sandbox-proxy/", sandbox_proxy, name="sandbox-proxy"),
]

# The agent endpoint streams, so this project runs under an ASGI server — and a
# bare ASGI server serves no static files. `runserver` would serve them and
# cannot stream, so the two halves of "run it in development" pull apart. These
# patterns are the seam that satisfies both: an ordinary Django view under
# whatever server, DEBUG only. Without it the admin loses its stylesheets *and*
# the vendored component bundle, so the sidebar silently does not exist.
urlpatterns += staticfiles_urlpatterns()

if settings.DEBUG and settings.DEMO_AUTOLOGIN:
    # Demo only. See demo/demo_login.py.
    urlpatterns.append(path("demo-login/", demo_login, name="demo-login"))
