"""One registry, mounted unchanged on every transport the spec line ships.

`board/portable_specs.py` declares a write and a list once. Each transport below
serves them as they are and each test reads what that transport presents: the
tool result, the command's JSON lines, the run's output, the response body, the
page. Below those, one variant per transport for a spec shape it serves too.
"""

from __future__ import annotations

import functools
import io
import json
from dataclasses import dataclass
from typing import Any

import django
import pytest
from asgiref.sync import async_to_sync
from django import forms
from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.management import call_command
from django.db.models import QuerySet
from django.test import RequestFactory, modify_settings, override_settings
from django_service_specs import (
    AdditionalInputRequired,
    DataclassPresenter,
    DataclassValidator,
    FilePresenter,
    FormValidator,
    Parameter,
    Parameters,
    SelectorKind,
    SelectorSpec,
    ServiceSpec,
    SpecRegistry,
    kernel_spec,
)
from django_spec_agents.spec_tools import SpecToolset
from django_spec_cli import SpecCommand
from django_spec_html import SpecFormView, SpecSelectorView
from django_spec_mcp import MCPServer
from django_spec_rest import SelectorListView, ServiceCreateView
from django_spec_tasks import RunState, TaskBinding, enqueue, read_run
from django_spec_tasks.backends.django_tasks_backend import DjangoTasksBackend
from pydantic_ai import Agent
from pydantic_ai.messages import (
    ModelMessage,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.test import TestModel
from pydantic_ai.tools import RunContext
from pydantic_ai.usage import RunUsage
from rest_framework.test import APIRequestFactory, force_authenticate

from board.models import Event
from board.portable_specs import (
    DESCRIPTIONS,
    EventRow,
    IsSignedIn,
    add_event_spec,
    events_of,
    list_events_spec,
    portable_specs,
)

portable_binding = TaskBinding(
    name="portable", registry=portable_specs, backend=DjangoTasksBackend()
)

IMMEDIATE = (
    "django.tasks.backends.immediate.ImmediateBackend"
    if django.VERSION >= (6, 0)
    else "django_tasks.backends.immediate.ImmediateBackend"
)
IMMEDIATE_TASKS = {"default": {"BACKEND": IMMEDIATE}}
IN_MEMORY_STORAGE = {
    "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}
WITH_HTML_TEMPLATES = modify_settings(INSTALLED_APPS={"append": "django_spec_html"})


@pytest.fixture
def ada(db: Any) -> Any:
    return get_user_model().objects.create_user(username="ada", password="unused")


@pytest.fixture
def booked(ada: Any) -> Event:
    Event.objects.create(owner=get_user_model().objects.create_user(username="eve"), title="Eve's")
    return Event.objects.create(owner=ada, title="Standup", room="Blue")


@pytest.fixture
def unmatched(ada: Any) -> Event:
    """Ada's own event the list tests' search leaves out, so a dropped search shows."""
    return Event.objects.create(owner=ada, title="Review", room="Red")


def _row(event: Event) -> dict[str, Any]:
    return {"id": event.pk, "title": event.title, "room": event.room}


def _added(ada: Any) -> Event:
    return Event.objects.get(owner=ada, title="Retro")


# -- MCP ---------------------------------------------------------------------


def _mcp_server(registry: SpecRegistry = portable_specs) -> MCPServer:
    server = MCPServer(name="portable")
    server.register_tools(
        registry,
        overrides={
            entry.name: {"description": f"Portable {entry.name}.", "paginate": True}
            if isinstance(kernel_spec(entry.spec), SelectorSpec)
            else {"description": f"Portable {entry.name}."}
            for entry in registry
        },
    )
    return server


def test_mcp_answers_the_write(ada: Any) -> None:
    result = _mcp_server().call_tool("add_event", {"title": "Retro", "room": "Green"}, user=ada)

    assert not result.is_error
    assert result.structured_content == _row(_added(ada))


def test_mcp_answers_the_list(ada: Any, booked: Event, unmatched: Event) -> None:
    result = _mcp_server().call_tool("list_events", {"search": "stand"}, user=ada)

    assert not result.is_error
    assert result.structured_content["items"] == [_row(booked)]


# -- agents ------------------------------------------------------------------


def _agent_run(toolset: SpecToolset, tool: str) -> tuple[TestModel, list[tuple[dict, Any]]]:
    """Each call TestModel made, with the arguments it chose from the schema, and the answer."""
    model = TestModel(call_tools=[tool])
    result = Agent(model, toolsets=[toolset]).run_sync("go")
    parts = [part for message in result.all_messages() for part in message.parts]
    asked = {p.tool_call_id: p.args_as_dict() for p in parts if isinstance(p, ToolCallPart)}
    returns = [(asked[p.tool_call_id], p.content) for p in parts if isinstance(p, ToolReturnPart)]
    return model, returns


def _toolset(ada: Any, specs: Any = portable_specs) -> SpecToolset:
    names = [entry.name for entry in specs] if isinstance(specs, SpecRegistry) else list(specs)
    descriptions = {name: DESCRIPTIONS.get(name, f"Portable {name}.") for name in names}
    return SpecToolset(specs, get_user=lambda ctx: ada, descriptions=descriptions)


@pytest.mark.django_db(transaction=True)
def test_agents_answer_the_write(ada: Any) -> None:
    _, [(arguments, answer)] = _agent_run(_toolset(ada), "add_event")

    assert answer == _row(Event.objects.get(owner=ada, title=arguments["title"]))


def _search_stand(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
    """TestModel sends no optional argument, so this model names the search itself."""
    if any(isinstance(part, ToolReturnPart) for part in messages[-1].parts):
        return ModelResponse(parts=[TextPart("done")])
    return ModelResponse(parts=[ToolCallPart("list_events", {"search": "stand"})])


@pytest.mark.django_db(transaction=True)
def test_agents_answer_the_list(ada: Any, booked: Event, unmatched: Event) -> None:
    result = Agent(FunctionModel(_search_stand), toolsets=[_toolset(ada)]).run_sync("go")

    [answer] = [
        part.content
        for message in result.all_messages()
        for part in message.parts
        if isinstance(part, ToolReturnPart)
    ]
    assert answer["items"] == [_row(booked)]


def every_event(*, user: Any) -> QuerySet[Event]:
    return Event.objects.filter(owner=user).order_by("id")


fragment_spec = SelectorSpec(
    kind=SelectorKind.LIST,
    selector=every_event,
    permissions=[IsSignedIn()],
    presenter=DataclassPresenter(EventRow),
    metadata={
        "json_schema": {
            "input": {"title": "Read the board"},
            "output": {"description": "Every event of the acting user."},
        }
    },
)


@pytest.mark.django_db(transaction=True)
def test_agents_advertise_a_schema_the_spec_declares(ada: Any) -> None:
    toolset = _toolset(ada, {"read_board": fragment_spec})
    model, [(_, answer)] = _agent_run(toolset, "read_board")
    ctx = RunContext(deps=None, model=TestModel(), usage=RunUsage())
    served = async_to_sync(toolset.get_tools)(ctx)["read_board"].tool_def

    [shown] = model.last_model_request_parameters.function_tools
    assert shown.parameters_json_schema["title"] == "Read the board"
    assert served.return_schema["description"] == "Every event of the acting user."
    assert answer["items"] == []


# -- CLI ---------------------------------------------------------------------


class PortableCommand(SpecCommand):
    registry = portable_specs


def _cli(command: SpecCommand, user: Any, *argv: str) -> list[Any]:
    out = io.StringIO()
    call_command(command, *argv, "--as-user", str(user.pk), "--json", stdout=out)
    return [json.loads(line) for line in out.getvalue().splitlines()]


def test_cli_answers_the_write(ada: Any) -> None:
    answer = _cli(PortableCommand(), ada, "add-event", "--title", "Retro", "--room", "Green")

    assert answer == [_row(_added(ada))]


def test_cli_answers_the_list(ada: Any, booked: Event, unmatched: Event) -> None:
    assert _cli(PortableCommand(), ada, "list-events", "--search", "stand") == [_row(booked)]


# -- tasks -------------------------------------------------------------------


def _run_in_background(
    binding: TaskBinding, spec: str, params: dict, actor: Any, capture: Any
) -> tuple[str, Any]:
    with override_settings(TASKS=IMMEDIATE_TASKS):
        with capture(execute=True) as callbacks:
            run_id = enqueue(binding, spec, params, actor=actor)
    assert len(callbacks) == 1
    return run_id, read_run(binding, run_id, actor)


def test_tasks_answer_the_write(ada: Any, django_capture_on_commit_callbacks: Any) -> None:
    _, status = _run_in_background(
        portable_binding,
        "add_event",
        {"title": "Retro", "room": "Green"},
        ada,
        django_capture_on_commit_callbacks,
    )

    assert status.state == RunState.SUCCEEDED
    assert status.output == _row(_added(ada))


def test_tasks_answer_the_list(
    ada: Any, booked: Event, unmatched: Event, django_capture_on_commit_callbacks: Any
) -> None:
    _, status = _run_in_background(
        portable_binding,
        "list_events",
        {"search": "stand"},
        ada,
        django_capture_on_commit_callbacks,
    )

    assert status.state == RunState.SUCCEEDED
    assert status.output == [_row(booked)]


# -- REST --------------------------------------------------------------------


def test_rest_answers_the_write(ada: Any) -> None:
    request = APIRequestFactory().post(
        "/events/", {"title": "Retro", "room": "Green"}, format="json"
    )
    force_authenticate(request, user=ada)

    response = ServiceCreateView.as_view(spec=add_event_spec)(request)

    assert response.status_code == 201
    assert response.data == _row(_added(ada))


def test_rest_answers_the_list(ada: Any, booked: Event, unmatched: Event) -> None:
    request = APIRequestFactory().get("/events/", {"search": "stand"})
    force_authenticate(request, user=ada)

    response = SelectorListView.as_view(spec=list_events_spec)(request)

    assert response.status_code == 200
    assert response.data == [_row(booked)]


# -- HTML --------------------------------------------------------------------


@WITH_HTML_TEMPLATES
def test_html_answers_the_write(ada: Any) -> None:
    request = RequestFactory().post("/events/add/", {"title": "Retro", "room": "Green"})
    request.user = ada

    response = SpecFormView.as_view(spec=add_event_spec, success_url="/events/")(request)

    assert response.status_code == 302
    assert response["Location"] == "/events/"
    assert Event.objects.filter(owner=ada).values("title", "room").get() == {
        "title": "Retro",
        "room": "Green",
    }


@WITH_HTML_TEMPLATES
def test_html_answers_the_list(ada: Any, booked: Event, unmatched: Event) -> None:
    request = RequestFactory().get("/events/", {"search": "stand"})
    request.user = ada

    response = SpecSelectorView.as_view(spec=list_events_spec)(request)

    assert response.status_code == 200
    page = response.render().content.decode()
    assert "<li>Standup</li>" in page
    assert "Review" not in page
    assert "Eve" not in page


# -- variants: a spec shape each transport now serves ------------------------


class EventsSource:
    """A declaration in a vocabulary of its own, compiled to the kernel's list."""

    def as_kernel_spec(self) -> SelectorSpec:
        return list_events_spec


def test_mcp_serves_a_spec_source(ada: Any, booked: Event, unmatched: Event) -> None:
    registry = SpecRegistry()
    registry.register("events", EventsSource())

    result = _mcp_server(registry).call_tool("events", {"search": "stand"}, user=ada)

    assert not result.is_error
    assert result.structured_content["items"] == [_row(booked)]


@dataclass
class Venue:
    name: str


@dataclass
class Booking:
    title: str
    venue: Venue | None = None


def book_at(*, user: Any, data: Booking) -> Event:
    if data.venue is None:
        raise AdditionalInputRequired(
            "Which venue?",
            schema={"venue": {"type": "object", "properties": {"name": {"type": "string"}}}},
        )
    return Event.objects.create(owner=user, title=data.title, room=data.venue.name)


booking_specs = SpecRegistry()
booking_specs.register(
    "book_at",
    ServiceSpec(
        service=book_at,
        permissions=[IsSignedIn()],
        validator=DataclassValidator(Booking),
        presenter=DataclassPresenter(EventRow),
    ),
)


@pytest.mark.django_db(transaction=True)
async def test_mcp_answers_an_object_question_with_its_schema(ada: Any) -> None:
    server = _mcp_server(booking_specs)

    result = await server.acall_tool("book_at", {"title": "Retro"}, user=ada)

    assert isinstance(result, dict), result
    assert result["isError"] is True
    [block] = result["content"]
    assert json.loads(block["text"])["error"] == {
        "type": "input_required",
        "message": "Which venue?",
        "requestedInput": {"venue": {"type": "object", "properties": {"name": {"type": "string"}}}},
    }
    assert not await Event.objects.aexists()


class BookingCommand(SpecCommand):
    registry = booking_specs


def test_cli_takes_an_object_parameter_as_json(ada: Any) -> None:
    answer = _cli(
        BookingCommand(), ada, "book-at", "--title", "Retro", "--venue", '{"name": "Hall"}'
    )

    assert answer == [_row(_added(ada))]
    assert _added(ada).room == "Hall"


@dataclass
class UnlabelledRow:
    title: str
    room: str


unlabelled_spec = SelectorSpec(
    kind=SelectorKind.LIST,
    selector=events_of,
    permissions=[IsSignedIn()],
    presenter=DataclassPresenter(UnlabelledRow),
)
shaped_spec = SelectorSpec(
    kind=SelectorKind.LIST,
    selector=events_of,
    permissions=[IsSignedIn()],
    shapes=Parameters.of(Parameter("compact", "boolean", default=False, help="One line a row.")),
    presenter=DataclassPresenter(EventRow),
)


@WITH_HTML_TEMPLATES
def test_html_labels_rows_by_the_first_content_string(ada: Any, booked: Event) -> None:
    request = RequestFactory().get("/events/")
    request.user = ada

    response = SpecSelectorView.as_view(spec=unlabelled_spec)(request)

    assert response.status_code == 200
    page = response.render().content.decode()
    assert "<li>Standup</li>" in page
    assert "Blue" not in page


@WITH_HTML_TEMPLATES
def test_html_renders_the_shapes_as_a_form(ada: Any, booked: Event) -> None:
    request = RequestFactory().get("/events/", {"compact": "true"})
    request.user = ada

    response = SpecSelectorView.as_view(spec=shaped_spec)(request)

    assert response.context_data["shape_form"] is not None
    page = response.render().content.decode()
    assert '<option value="true" selected>Yes</option>' in page
    assert "<li>Standup</li>" in page
    assert "One line a row." in page


def export_events(*, user: Any) -> bytes:
    return "\n".join(event.title for event in events_of(user=user)).encode()


class ImportForm(forms.Form):
    upload = forms.FileField()


def import_events(*, user: Any, data: dict[str, Any]) -> Event:
    return Event.objects.create(owner=user, title=data["upload"].read().decode().strip())


export_specs = SpecRegistry()
export_specs.register(
    "export_events",
    ServiceSpec(
        service=export_events,
        permissions=[IsSignedIn()],
        presenter=FilePresenter("text/plain", filename="events.txt"),
    ),
)
import_specs = SpecRegistry()
import_specs.register(
    "import_events",
    ServiceSpec(
        service=import_events,
        permissions=[IsSignedIn()],
        validator=FormValidator(ImportForm),
        presenter=DataclassPresenter(EventRow),
    ),
)


@functools.cache
def _export_binding() -> TaskBinding:
    """Built on first use, so a release refusing the spec fails its test, not the module."""
    return TaskBinding(name="portable-export", registry=export_specs, backend=DjangoTasksBackend())


@functools.cache
def _import_binding() -> TaskBinding:
    return TaskBinding(name="portable-import", registry=import_specs, backend=DjangoTasksBackend())


@override_settings(STORAGES=IN_MEMORY_STORAGE)
def test_tasks_save_a_file_result(
    ada: Any, booked: Event, django_capture_on_commit_callbacks: Any
) -> None:
    run_id, status = _run_in_background(
        _export_binding(), "export_events", {}, ada, django_capture_on_commit_callbacks
    )

    assert status.state == RunState.SUCCEEDED
    key = f"django_spec_tasks/{run_id}/events.txt"
    assert status.output == {
        "file": {"key": key, "filename": "events.txt", "content_type": "text/plain", "size": 7}
    }
    with default_storage.open(key) as saved:
        assert saved.read() == b"Standup"


@override_settings(STORAGES=IN_MEMORY_STORAGE)
def test_tasks_take_a_file_parameter_as_a_storage_key(
    ada: Any, django_capture_on_commit_callbacks: Any
) -> None:
    key = default_storage.save("uploads/retro.txt", ContentFile(b"Retro\n"))

    _, status = _run_in_background(
        _import_binding(), "import_events", {"upload": key}, ada, django_capture_on_commit_callbacks
    )

    assert status.state == RunState.SUCCEEDED
    assert status.output == _row(_added(ada))


def rename(*, user: Any, id: int) -> Event:
    event = Event.objects.get(owner=user, pk=id)
    event.title = event.title.upper()
    event.save()
    return event


rename_spec = ServiceSpec(
    service=rename,
    permissions=[IsSignedIn()],
    reads=Parameters.of(Parameter("id", "integer", required=True)),
    presenter=DataclassPresenter(EventRow),
)
linked_spec = SelectorSpec(
    kind=SelectorKind.LIST,
    selector=every_event,
    permissions=[IsSignedIn()],
    presenter=DataclassPresenter(EventRow),
    affordances={"rename": rename_spec},
)


@pytest.mark.django_db(transaction=True)
def test_agents_name_the_tool_a_row_links_to(ada: Any) -> None:
    event = Event.objects.create(owner=ada, title="Standup", room="Blue")
    specs = {"read_board": linked_spec, "rename_event": rename_spec}

    _, [(_, answer)] = _agent_run(_toolset(ada, specs), "read_board")

    [row] = answer["items"]
    assert row["affordances"]["rename"] == {
        "available": True,
        "tool": "rename_event",
        "arguments": {"id": event.pk},
    }
