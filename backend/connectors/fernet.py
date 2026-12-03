from __future__ import annotations

import base64
import hashlib
import json
from typing import Any

from cryptography.fernet import Fernet, MultiFernet
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured


def fernet() -> MultiFernet:
    """The configured keys, newest first; DEBUG with none derives one from `SECRET_KEY`."""
    keys = list(settings.CONNECTOR_FERNET_KEYS)
    if not keys and settings.DEBUG:
        digest = hashlib.sha256(f"connectors:{settings.SECRET_KEY}".encode()).digest()
        keys = [base64.urlsafe_b64encode(digest).decode()]
    if not keys:
        raise ImproperlyConfigured("Set CONNECTOR_FERNET_KEYS to keep connector credentials.")
    return MultiFernet([Fernet(key) for key in keys])


def seal(payload: dict[str, Any]) -> str:
    return fernet().encrypt(json.dumps(payload).encode()).decode()


def unseal(ciphertext: str) -> dict[str, Any]:
    return json.loads(fernet().decrypt(ciphertext.encode()))
