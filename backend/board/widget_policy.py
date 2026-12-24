from __future__ import annotations

from django.db.models import Q, QuerySet
from django.http import HttpRequest
from django_spec_agents.widgets.types.widget_policy import WidgetPolicy
from django_spec_agents.widgets.types.widget_scope import WidgetScope

from board.models import Membership, Widget


class OrganisationWidgetPolicy(WidgetPolicy[Widget]):
    """Everyone keeps widgets of their own; an organisation's admin shares live ones with it."""

    def visible(self, request: HttpRequest) -> QuerySet[Widget]:
        if not request.user.is_authenticated:
            return Widget.objects.none()
        seen = Q(scope=WidgetScope.PERSONAL, owner_id=request.user.pk)
        membership = _membership(request)
        if membership is not None:
            seen |= Q(scope=WidgetScope.SHARED, organisation_id=membership.organisation_id)
        return Widget.objects.select_related("owner").filter(seen)

    def can_write(self, request: HttpRequest, widget: Widget) -> bool:
        if widget.scope == WidgetScope.PERSONAL:
            return request.user.is_authenticated and widget.owner_id == request.user.pk
        membership = _membership(request)
        return (
            membership is not None
            and membership.is_admin
            and widget.organisation_id == membership.organisation_id
        )

    def keeps_viewer(self, request: HttpRequest, widget: Widget) -> bool:
        """A personal widget is its owner's alone, and a deactivated owner is let in nowhere."""
        return widget.owner.is_active

    def new_widget(self, request: HttpRequest) -> Widget:
        """Somebody in no organisation may still keep a widget, with none to share it in."""
        membership = _membership(request)
        organisation = None if membership is None else membership.organisation
        return Widget(owner=request.user, organisation=organisation)


def _membership(request: HttpRequest) -> Membership | None:
    if not request.user.is_authenticated:
        return None
    return Membership.objects.select_related("organisation").filter(user=request.user).first()
