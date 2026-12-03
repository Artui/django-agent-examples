from __future__ import annotations

import asyncio
import time
from typing import Any
from urllib.parse import parse_qsl

import httpx2
import pytest
from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import IntegrityError
from django.test import RequestFactory

from board.models import Membership, Organisation
from connectors import store as store_module
from connectors.fernet import seal, unseal
from connectors.models import Connector, ConnectorCredential
from connectors.oauth_credential import OAuthCredential
from connectors.policy import OrganisationConnectorPolicy
from connectors.store import FernetCredentialStore

TOKEN_URL = "https://auth.example/token"


@pytest.fixture
def keys(settings: Any) -> list[str]:
    settings.CONNECTOR_FERNET_KEYS = [Fernet.generate_key().decode()]
    return settings.CONNECTOR_FERNET_KEYS


@pytest.fixture
def seeded(transactional_db: Any, keys: list[str]) -> None:
    call_command("seed_board", verbosity=0)


def _user(username: str) -> Any:
    return get_user_model().objects.get(username=username)


def _connector(**fields: Any) -> Connector:
    org = Organisation.objects.get()
    return Connector.objects.create(
        organisation=org, name="Notes", url="http://127.0.0.1:9/mcp", **fields
    )


def _expired(refresh_token: str = "r0") -> OAuthCredential:
    return OAuthCredential(
        access_token="a0",
        refresh_token=refresh_token,
        expires_at=time.time() - 5,
        token_endpoint=TOKEN_URL,
        client_id="c",
        resource="https://mcp.example/mcp",
    )


class RotatingTokenEndpoint:
    """A token endpoint; refresh tokens are single use unless `rotate` is off, and then it
    sends no new one. `delays[n]` holds the n-th answer."""

    def __init__(self, delays: tuple[float, ...] = ()) -> None:
        self.delays = delays
        self.calls = 0
        self.valid = {"r0"}
        self.rotate = True
        self.forms: list[dict[str, str]] = []

    async def handle(self, request: httpx2.Request) -> httpx2.Response:
        index = self.calls
        self.calls += 1
        form = dict(parse_qsl(request.content.decode()))
        self.forms.append(form)
        used = form["refresh_token"]
        fresh = used in self.valid
        if self.rotate:
            self.valid.discard(used)
        await asyncio.sleep(self.delays[index] if index < len(self.delays) else 0)
        if not fresh:
            return httpx2.Response(400, json={"error": "invalid_grant"})
        body = {"access_token": f"a{index + 1}", "token_type": "bearer", "expires_in": 3600}
        if self.rotate:
            self.valid.add(f"r{index + 1}")
            body["refresh_token"] = f"r{index + 1}"
        return httpx2.Response(200, json=body)


@pytest.fixture
def endpoint(monkeypatch: Any) -> RotatingTokenEndpoint:
    served = RotatingTokenEndpoint()

    def client(url_policy: Any) -> httpx2.AsyncClient:
        return httpx2.AsyncClient(transport=httpx2.MockTransport(served.handle))

    monkeypatch.setattr(store_module, "connector_http_client", client)
    monkeypatch.setattr(store_module, "WINNER_POLL_SECONDS", 0.05)
    return served


def test_a_credential_is_sealed_at_rest(seeded: None) -> None:
    connector = _connector()
    store = FernetCredentialStore()

    asyncio.run(store.save(connector, _user("demo"), "secret-token"))

    row = ConnectorCredential.objects.get()
    assert "secret-token" not in row.ciphertext
    assert asyncio.run(store.get(connector, _user("demo"))) == "secret-token"
    assert asyncio.run(store.get(connector, _user("member"))) is None


def test_an_old_key_still_opens_after_rotation(seeded: None, settings: Any) -> None:
    sealed = seal({"kind": "bearer", "token": "t"})
    settings.CONNECTOR_FERNET_KEYS = [
        Fernet.generate_key().decode(),
        *settings.CONNECTOR_FERNET_KEYS,
    ]

    assert unseal(sealed) == {"kind": "bearer", "token": "t"}


def test_a_shared_credential_is_kept_once(seeded: None) -> None:
    connector = _connector(shared_credential=True)
    store = FernetCredentialStore()

    asyncio.run(store.save(connector, None, "one"))
    asyncio.run(store.save(connector, None, "two"))

    assert ConnectorCredential.objects.get().user is None
    assert asyncio.run(store.get(connector, None)) == "two"


def test_an_expired_token_is_refreshed_and_kept(seeded: None, endpoint: Any) -> None:
    connector = _connector()
    store = FernetCredentialStore()
    asyncio.run(store.save(connector, _user("demo"), _expired()))

    assert asyncio.run(store.get(connector, _user("demo"))) == "a1"
    assert asyncio.run(store.get(connector, _user("demo"))) == "a1"
    assert endpoint.calls == 1
    assert unseal(ConnectorCredential.objects.get().ciphertext)["refresh_token"] == "r1"


@pytest.mark.parametrize("delays", [(0, 0), (0.3, 0)], ids=["winner-first", "loser-first"])
def test_two_runs_refreshing_at_once_keep_the_winners_token(
    seeded: None, endpoint: Any, delays: tuple[float, ...]
) -> None:
    endpoint.delays = delays
    connector = _connector()
    store = FernetCredentialStore()
    asyncio.run(store.save(connector, _user("demo"), _expired()))

    async def both() -> list[Any]:
        return await asyncio.gather(
            store.get(connector, _user_async := await _demo()),
            store.get(connector, _user_async),
        )

    assert asyncio.run(both()) == ["a1", "a1"]
    assert ConnectorCredential.objects.count() == 1


@pytest.mark.parametrize("delays", [(0, 0), (0.3, 0)], ids=["winner-first", "loser-first"])
def test_when_both_refreshes_succeed_both_runs_use_the_kept_token(
    seeded: None, endpoint: Any, delays: tuple[float, ...]
) -> None:
    endpoint.delays, endpoint.rotate = delays, False
    connector = _connector()
    store = FernetCredentialStore()
    asyncio.run(store.save(connector, _user("demo"), _expired()))

    async def both() -> list[Any]:
        user = await _demo()
        return await asyncio.gather(store.get(connector, user), store.get(connector, user))

    got = asyncio.run(both())
    kept = unseal(ConnectorCredential.objects.get().ciphertext)
    assert endpoint.calls == 2
    assert got == [kept["access_token"], kept["access_token"]]
    assert kept["refresh_token"] == "r0"
    assert {form["resource"] for form in endpoint.forms} == {"https://mcp.example/mcp"}


def test_a_refused_grant_signs_out(seeded: None, endpoint: Any) -> None:
    connector = _connector()
    store = FernetCredentialStore()
    asyncio.run(store.save(connector, _user("demo"), _expired(refresh_token="revoked")))

    assert asyncio.run(store.get(connector, _user("demo"))) is None
    assert not ConnectorCredential.objects.exists()


@pytest.mark.parametrize("code", ["invalid_grant", "invalid_client"])
def test_a_refused_refresh_spares_a_sign_in_made_meanwhile(
    seeded: None, monkeypatch: Any, code: str
) -> None:
    connector = _connector()
    store = FernetCredentialStore()
    asyncio.run(store.save(connector, _user("demo"), _expired()))
    again = seal({"kind": "bearer", "token": "signed-in-again"})

    async def refused(request: httpx2.Request) -> httpx2.Response:
        await ConnectorCredential.objects.aupdate(ciphertext=again)
        return httpx2.Response(400, json={"error": code})

    monkeypatch.setattr(
        store_module,
        "connector_http_client",
        lambda policy: httpx2.AsyncClient(transport=httpx2.MockTransport(refused)),
    )
    monkeypatch.setattr(store_module, "WINNER_POLLS", 0)

    asyncio.run(store.get(connector, _user("demo")))

    assert ConnectorCredential.objects.get().ciphertext == again


def test_a_save_that_loses_the_insert_race_overwrites_the_winner(
    seeded: None, monkeypatch: Any
) -> None:
    connector = _connector()
    user = _user("demo")
    asyncio.run(FernetCredentialStore().save(connector, _user("member"), "theirs"))

    async def collide(**kwargs: Any) -> Any:
        """The other save inserts between this one's lookup and its insert."""
        winner = seal({"kind": "bearer", "token": "first"})
        await ConnectorCredential.objects.acreate(connector=connector, user=user, ciphertext=winner)
        raise IntegrityError("connector_credential_one_per_user")

    monkeypatch.setattr(ConnectorCredential.objects, "aupdate_or_create", collide)

    asyncio.run(FernetCredentialStore().save(connector, user, "second"))

    assert asyncio.run(FernetCredentialStore().get(connector, user)) == "second"
    assert asyncio.run(FernetCredentialStore().get(connector, _user("member"))) == "theirs"


async def _demo() -> Any:
    return await get_user_model().objects.aget(username="demo")


def _request(username: str) -> Any:
    request = RequestFactory().get("/")
    request.user = _user(username)
    return request


def test_the_policy_scopes_personal_and_team_connectors(seeded: None) -> None:
    policy = OrganisationConnectorPolicy()
    team = _connector()
    mine = _connector(owner=_user("member"))
    theirs = _connector(owner=_user("demo"))

    assert list(policy.visible(_request("member"))) == [mine, team]
    assert policy.can_write(_request("demo"), team)
    assert not policy.can_write(_request("member"), team)
    assert policy.can_write(_request("member"), mine)
    assert not policy.can_write(_request("member"), theirs)
    assert policy.new_connector(_request("member")).owner == _user("member")
    assert policy.new_connector(_request("demo")).owner is None
    assert policy.can_always_allow(_request("member"), mine, "x")
    assert not policy.can_always_allow(_request("demo"), team, "x")


def test_a_member_may_not_share_a_personal_credential(seeded: None) -> None:
    policy = OrganisationConnectorPolicy()
    shared = Connector(
        organisation=Organisation.objects.get(), owner=_user("member"), shared_credential=True
    )

    assert not policy.can_write(_request("member"), shared)


def test_another_organisation_sees_nothing(seeded: None) -> None:
    _connector()
    outsider = get_user_model().objects.create(username="outsider")
    Membership.objects.create(user=outsider, organisation=Organisation.objects.create(name="X"))

    assert list(OrganisationConnectorPolicy().visible(_request("outsider"))) == []


def test_an_admin_may_not_write_another_organisations_connector(seeded: None) -> None:
    elsewhere = Connector(organisation=Organisation.objects.create(name="X"))

    assert not OrganisationConnectorPolicy().can_write(_request("demo"), elsewhere)
