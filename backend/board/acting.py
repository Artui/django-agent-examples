from __future__ import annotations

from typing import Any

from django_service_specs import ActingFor


def board_owner(user: Any) -> Any:
    """Whose board a call is about: the person a chain ends in, not the agent acting for them."""
    return user.chain[-1] if isinstance(user, ActingFor) else user


def acting_hand(user: Any) -> Any:
    """Who made the call: a chain's first link, the agent, or the user on their own."""
    return user.chain[0] if isinstance(user, ActingFor) else user
