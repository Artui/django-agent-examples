from __future__ import annotations

import json

import pytest
from django.contrib.auth import get_user_model
from django.test import AsyncClient
from rest_framework.authtoken.models import Token

from tests.wire import AUTH


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("mount", ["/agent/", "/mcp-agent/"])
async def test_the_catalog_titles_a_list_s_rows_and_hides_their_ids(mount: str) -> None:
    """What the chat reads to draw `list_events` as titled rows, on both spec routes."""
    user = await get_user_model().objects.acreate(username="demo")
    await Token.objects.acreate(user=user, key=AUTH["authorization"].split()[1])

    catalog = await AsyncClient().get(f"{mount}tools/", headers=AUTH)

    assert catalog.status_code == 200, catalog.content[:400]
    entry = next(e for e in json.loads(catalog.content) if e["name"] == "list_events")
    assert entry["result"]["rows"] == "items"
    assert entry["result"]["fields"]["title"]["role"] == "label"
    assert entry["result"]["fields"]["id"]["role"] == "handle"
