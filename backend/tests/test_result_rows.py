from __future__ import annotations

import json
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.test import AsyncClient
from rest_framework.authtoken.models import Token

from tests.wire import AUTH


async def _entry(mount: str, name: str) -> dict[str, Any]:
    user = await get_user_model().objects.acreate(username="demo")
    await Token.objects.acreate(user=user, key=AUTH["authorization"].split()[1])
    catalog = await AsyncClient().get(f"{mount}tools/", headers=AUTH)
    assert catalog.status_code == 200, catalog.content[:400]
    return next(e for e in json.loads(catalog.content) if e["name"] == name)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("mount", ["/agent/", "/mcp-agent/"])
async def test_the_catalog_titles_a_list_s_rows_and_hides_their_ids(mount: str) -> None:
    """What the chat reads to draw `list_events` as titled rows, on both spec routes."""
    result = (await _entry(mount, "list_events"))["result"]

    assert result["rows"] == "items"
    assert result["fields"]["title"]["role"] == "label"
    assert result["fields"]["id"]["role"] == "handle"


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("mount", ["/agent/", "/mcp-agent/"])
async def test_the_catalog_titles_the_event_a_write_returns(mount: str) -> None:
    """A write answers with one event, so it names the same roles and no rows."""
    result = (await _entry(mount, "create_event"))["result"]

    assert "rows" not in result
    assert result["fields"]["title"]["role"] == "label"
    assert result["fields"]["id"]["role"] == "handle"
