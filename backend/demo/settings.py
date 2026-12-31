from __future__ import annotations

import os
from pathlib import Path

import django

BASE_DIR = Path(__file__).resolve().parent.parent

# Demo only. A real deployment reads this from the environment and never has a
# usable default.
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "demo-only-not-a-secret")

DEBUG = os.environ.get("DJANGO_DEBUG", "1") == "1"

ALLOWED_HOSTS = os.environ.get(
    "DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1,[::1],testserver"
).split(",")

INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "django.contrib.auth",
    # The admin surface. It is a second, deliberately different integration of
    # the same board: server-rendered pages, a session principal, and the
    # vendored component bundle instead of an npm dependency.
    "django.contrib.admin",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django_admin_agent",
    "rest_framework",
    # DRF token auth: the frontends send `Authorization: Token <key>`, so no
    # cookie is involved and the browser's origin does not have to match.
    "rest_framework.authtoken",
    # The reference conversation store, so chat history survives a reload and
    # the web component's history drawer has something to list.
    "django_spec_agents.contrib.store",
    # The profile that marks a user as an agent's, which `NamedAgent` resolves its identity by.
    "django_spec_agents.contrib.agent_users",
    # Routines: `run_due_routines`, and the check that refuses a routine model
    # with no policy at startup.
    "django_spec_agents",
    # The task queue a routine's firing runs on: the run record, Django Tasks'
    # database backend and its `db_worker`. Below Django 6.0 `django.tasks` is
    # the backport's app; from 6.0 it is Django's own and needs no entry.
    *(["django_tasks"] if django.VERSION < (6, 0) else []),
    "django_tasks_db",
    "django_spec_tasks",
    # The board as server-rendered pages: the package's templates, `board/pages.py` the views.
    "django_spec_html",
    "board",
    # A staff member viewing as a customer: the switch, who may use it, and its page.
    "support",
    # User- and team-managed remote MCP servers on the SPA agent: the model, its
    # policy, a Fernet credential store and the OAuth flow, all of which the
    # libraries leave to the host.
    "connectors",
]

MIDDLEWARE = [
    "django.middleware.common.CommonMiddleware",
    # Sessions and auth are here for the admin, the HTML board and the support page.
    # The API and the SPA agent endpoint do not use them: DRF is configured for token
    # auth only, and the SPA mount resolves its own principal from the same header.
    # Two auth models in one project, which is the contrast the admin surface shows.
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
]

ROOT_URLCONF = "demo.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        # The admin sidebar's one override, the HTML pages' layout and the 403 page.
        "DIRS": [BASE_DIR / "demo" / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "support.context.impersonation",
            ]
        },
    },
]

ASGI_APPLICATION = "demo.asgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": os.environ.get("GALLERY_DATABASE") or BASE_DIR / "db.sqlite3",
        # The worker writes to this file too. A deferred transaction that reads, then writes,
        # fails at once if another got there first; this one waits, up to the timeout.
        "OPTIONS": {"transaction_mode": "IMMEDIATE"},
    }
}

AUTH_PASSWORD_VALIDATORS = []

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = False
USE_TZ = True

STATIC_URL = "static/"

# Uploaded files. `DefaultAttachmentStore` writes bytes through Django's storage
# API, so with no `MEDIA_ROOT` set they land relative to the working directory —
# which for `manage.py`/uvicorn means *inside* this checkout, and the first upload
# puts opaque blobs in `git status`. Naming a directory is the whole fix, and it is
# also the seam that makes the store deployable: point `STORAGES` at S3 or GCS and
# the same store uploads there with nothing else changed.
MEDIA_ROOT = BASE_DIR / "media"
MEDIA_URL = "media/"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# One queue with no broker: a task is a row in this database, and `db_worker`
# runs it. `make worker` starts one; `make routines` sweeps for due routines.
TASKS = {"default": {"BACKEND": "django_tasks_db.DatabaseBackend"}}

# Demo only, and only honoured while DEBUG is on: `/demo-login/` signs the seeded
# demo user in so the admin surface needs no password typed anywhere. Delete this
# and the view in `demo/demo_login.py` when copying any of this into a real
# project — a URL that logs somebody in is exactly as dangerous as it sounds.
DEMO_AUTOLOGIN = os.environ.get("DEMO_AUTOLOGIN", "1") == "1"

# Where a page sends somebody who is not signed in. The seeded users have no password,
# so the admin's own login form is the answer only where the demo login is off.
LOGIN_URL = "/demo-login/" if DEBUG and DEMO_AUTOLOGIN else "/admin/login/"

# Who may view as whom, asked by the kernel on every impersonated call of every transport.
# With none named, every such call is refused.
SERVICE_SPECS_IMPERSONATION_POLICY = "support.access.may_impersonate"

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.TokenAuthentication",
    ],
    # Nothing in this project is readable without a principal, which is what
    # makes the board's owner scoping mean something.
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
}

# The model is passed to AGUIServer explicitly rather than configured here,
# because which one you get is a runtime decision: with DEMO_MODEL unset the
# gallery runs offline against a scripted local model, so it works with no API
# key and in CI. See agent/model.py. The settings key is the other way to say
# it, when there is only ever one model:
#
#     DJANGO_AG_UI = {"MODEL": "anthropic:claude-sonnet-5-6"}

# Connectors. The keys that seal every stored credential, newest first, so a new
# key can be added in front and the old one dropped once rows are rewritten. With
# none set, DEBUG derives one from SECRET_KEY; otherwise sealing a credential fails.
CONNECTOR_FERNET_KEYS = [
    key for key in os.environ.get("CONNECTOR_FERNET_KEYS", "").split(",") if key
]
# A token this close to expiry is refreshed before a run connects with it.
CONNECTOR_REFRESH_LEEWAY_SECONDS = 60
# Development only: lets a connector point at http://127.0.0.1, where
# `manage.py run_oauth_mcp` serves an OAuth-protected MCP server to sign in to.
CONNECTORS_ALLOW_LOOPBACK = DEBUG and os.environ.get("CONNECTORS_ALLOW_LOOPBACK", "1") == "1"

# The admin sidebar's `@` menu: without this list it has none. Each model needs
# `search_fields` on its `ModelAdmin`, or the admin's agent refuses to start.
DJANGO_ADMIN_AGENT = {"MENTION_MODELS": ["board.Event", "board.Skill"]}
