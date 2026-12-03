from __future__ import annotations

from django.db.models import F, Q, QuerySet
from django.http import HttpRequest

from board.models import Membership
from connectors.models import Connector


class OrganisationConnectorPolicy:
    """Members connect personal servers, admins the team's; everyone in the organisation sees
    the team's. A shared credential is a team connector's only, and team tools always ask."""

    def visible(self, request: HttpRequest) -> QuerySet[Connector]:
        membership = _membership(request)
        if membership is None:
            return Connector.objects.none()
        return Connector.objects.filter(
            Q(owner__isnull=True) | Q(owner_id=request.user.pk),
            organisation_id=membership.organisation_id,
        ).order_by(F("owner").asc(nulls_last=True), "pk")

    def can_write(self, request: HttpRequest, connector: Connector) -> bool:
        membership = _membership(request)
        if membership is None or connector.organisation_id != membership.organisation_id:
            return False
        if connector.owner_id is None:
            return membership.is_admin
        return connector.owner_id == request.user.pk and not connector.shared_credential

    def new_connector(self, request: HttpRequest) -> Connector:
        membership = _membership(request)
        if membership is None:
            return Connector()
        owner = None if membership.is_admin else request.user
        return Connector(organisation_id=membership.organisation_id, owner=owner)

    def can_always_allow(self, request: HttpRequest, connector: Connector, tool_name: str) -> bool:
        return connector.owner_id is not None and connector.owner_id == request.user.pk


def _membership(request: HttpRequest) -> Membership | None:
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return None
    return Membership.objects.filter(user=user).first()
