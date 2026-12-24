from __future__ import annotations

from collections.abc import Sequence

from django.db.models import Q, QuerySet
from django.http import HttpRequest
from django_ag_ui import MentionMatch, MentionRef, MentionSource
from django_service_specs import NotPermitted, PrincipalUnavailable, dispatch

from agent.impersonation import request_principal
from board.models import Membership
from board.specs import list_colleagues_spec

_KIND = "person"


def _colleagues(request: HttpRequest) -> QuerySet[Membership]:
    """The people on the board shown, a customer's while viewing as one, if the policy allows."""
    try:
        return dispatch(
            list_colleagues_spec, principal=request_principal(request), arguments={}
        ).value
    except (NotPermitted, PrincipalUnavailable):
        return Membership.objects.none()


def _search(request: HttpRequest, query: str) -> list[MentionMatch]:
    named = (
        Q(user__username__icontains=query)
        | Q(user__first_name__icontains=query)
        | Q(user__last_name__icontains=query)
    )
    return [
        MentionMatch(
            id=str(one.user_id), kind=_KIND, label=_name(one), description=_role(one)
        )
        for one in _colleagues(request).filter(named)
    ]


def _resolve(request: HttpRequest, refs: Sequence[MentionRef]) -> dict[tuple[str, str], str]:
    # The browser may send any string, and a number of 19 digits can be past what the column holds.
    ids = [ref.id for ref in refs if ref.id.isdecimal() and len(ref.id) < 19]
    found = _colleagues(request).filter(user_id__in=ids)
    return {
        (_KIND, str(one.user_id)): (
            f"{_name(one)}, {_role(one)} of {one.organisation}; username {one.user.username}"
        )
        for one in found
    }


def _name(membership: Membership) -> str:
    return membership.user.get_full_name() or membership.user.username


def _role(membership: Membership) -> str:
    return "admin" if membership.is_admin else "member"


people = MentionSource(
    name="people",
    trigger="@",
    label="People",
    kinds=(_KIND,),
    search=_search,
    resolve=_resolve,
)
