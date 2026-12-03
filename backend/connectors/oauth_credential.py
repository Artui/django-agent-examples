from __future__ import annotations

import time
from collections.abc import Generator
from dataclasses import asdict, dataclass
from typing import Any

import httpx2


@dataclass
class OAuthCredential(httpx2.Auth):
    """A bearer token with what refreshing it needs: `Credential` is `httpx2.Auth | str`, so
    the refresh material rides on the `Auth` the flow hands the store."""

    access_token: str
    token_endpoint: str
    client_id: str
    resource: str
    refresh_token: str | None = None
    expires_at: float | None = None
    client_secret: str | None = None
    token_endpoint_auth_method: str | None = None
    revocation_endpoint: str | None = None
    scope: str | None = None

    def auth_flow(self, request: httpx2.Request) -> Generator[httpx2.Request, httpx2.Response]:
        request.headers["Authorization"] = f"Bearer {self.access_token}"
        yield request

    def expires_within(self, seconds: float) -> bool:
        return self.expires_at is not None and self.expires_at - time.time() < seconds

    def to_payload(self) -> dict[str, Any]:
        return {"kind": "oauth", **asdict(self)}

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> OAuthCredential:
        return cls(**{k: v for k, v in payload.items() if k != "kind"})
