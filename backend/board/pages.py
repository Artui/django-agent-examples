from __future__ import annotations

from django.contrib.auth.mixins import LoginRequiredMixin
from django.urls import reverse_lazy
from django_spec_html import SpecFormView, SpecSelectorView

from board.portable_specs import add_event_spec, list_events_spec
from support.principal import ImpersonationMixin


class EventListPage(ImpersonationMixin, LoginRequiredMixin, SpecSelectorView):
    spec = list_events_spec
    template_name = "board/event_list.html"


class AddEventPage(ImpersonationMixin, LoginRequiredMixin, SpecFormView):
    spec = add_event_spec
    template_name = "board/event_form.html"
    success_url = reverse_lazy("board")
