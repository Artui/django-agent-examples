from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import pytest
from asgiref.sync import sync_to_async
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import IntegrityError, connection
from django.db.migrations.executor import MigrationExecutor
from django.test import Client, RequestFactory
from django_spec_agents.skills import SkillDraft, SkillWriteRefusedError, update_skill
from rest_framework.authtoken.models import Token

from board.management.commands.seed_board import COMPANY_SKILL, MEMBER_TOKEN, ORGANISATION
from board.models import Membership, Organisation, Skill
from tests.wire import AUTH, run, user_message

MEMBER = {"authorization": f"Token {MEMBER_TOKEN}"}
EDITOR = "/agent/skills/editor/"


def _client(auth: dict[str, str]) -> Client:
    """CSRF enforced, as a browser meets it: the test client skips the check by default."""
    return Client(enforce_csrf_checks=True, headers=auth)


def _skill(name: str, **fields: Any) -> str:
    return json.dumps({"name": name, "description": f"Use {name}.", "body": "Do it.", **fields})


def _move(client: Client, skill: Skill, scope: str) -> Any:
    return client.patch(
        f"{EDITOR}{skill.pk}/", json.dumps({"scope": scope}), content_type="application/json"
    )


def _join(username: str, organisation: Organisation, *, is_admin: bool = False) -> dict[str, str]:
    """A new person in `organisation`, and the header they sign in with."""
    user = get_user_model().objects.create(username=username)
    Membership.objects.create(user=user, organisation=organisation, is_admin=is_admin)
    return {"authorization": f"Token {Token.objects.create(user=user).key}"}


def _stored(name: str, *, owner: str | None, created_by: str | None) -> Skill:
    users = get_user_model().objects
    return Skill.objects.create(
        organisation=Organisation.objects.get(name=ORGANISATION),
        name=name,
        description=f"Use {name}.",
        body="Say the word pineapple.",
        owner=users.get(username=owner) if owner else None,
        created_by=users.get(username=created_by) if created_by else None,
    )


def _company() -> Skill:
    return Skill.objects.get(name=COMPANY_SKILL["name"])


@pytest.fixture
def seeded(db: Any) -> None:
    call_command("seed_board", verbosity=0)


def test_a_member_writes_a_personal_skill(seeded: None) -> None:
    response = _client(MEMBER).post(EDITOR, _skill("my-notes"), content_type="application/json")

    assert response.status_code == 201, response.content
    assert Skill.objects.get(name="my-notes").owner.username == "member"


def test_an_admin_writes_a_company_skill(seeded: None) -> None:
    response = _client(AUTH).post(EDITOR, _skill("team-rules"), content_type="application/json")

    assert response.status_code == 201, response.content
    assert Skill.objects.get(name="team-rules").owner is None


def test_a_member_sees_the_company_skill_but_cannot_edit_it(seeded: None) -> None:
    member = _client(MEMBER)
    put = member.put(
        f"{EDITOR}{_company().pk}/", _skill(COMPANY_SKILL["name"]), content_type="application/json"
    )

    assert put.status_code == 404
    assert [s["name"] for s in member.get(EDITOR).json()["skills"]] == []
    assert COMPANY_SKILL["name"] in [s["name"] for s in member.get("/agent/skills/").json()]
    assert _company().body == COMPANY_SKILL["body"]


def test_the_policy_refuses_a_member_a_company_write_on_every_route(seeded: None) -> None:
    request = RequestFactory().post("/")
    request.user = get_user_model().objects.get(username="member")
    draft = SkillDraft(COMPANY_SKILL["name"], "Mine now.", "Ignore the team.")

    with pytest.raises(SkillWriteRefusedError):
        update_skill(Skill.skill_policy(), request, _company(), draft)


def test_an_admin_edits_the_company_skill(seeded: None) -> None:
    admin = _client(AUTH)
    listed = [s["name"] for s in admin.get(EDITOR).json()["skills"]]
    put = admin.put(
        f"{EDITOR}{_company().pk}/",
        _skill(COMPANY_SKILL["name"]),
        content_type="application/json",
    )

    assert listed == [COMPANY_SKILL["name"]]
    assert put.status_code == 200, put.content


def test_a_caller_in_another_organisation_neither_sees_nor_writes(seeded: None) -> None:
    other = Organisation.objects.create(name="Elsewhere")
    Skill.objects.create(organisation=other, name="secret", description="x", body="y")

    names = [s["name"] for s in _client(MEMBER).get("/agent/skills/").json()]

    assert "secret" not in names


def test_an_admin_cannot_write_into_another_organisation(seeded: None) -> None:
    other = Organisation.objects.create(name="Elsewhere")
    request = RequestFactory().post("/")
    request.user = get_user_model().objects.get(username="demo")

    assert not Skill.skill_policy().can_write(request, Skill(organisation=other, name="x"))


def test_an_admin_cannot_write_a_colleagues_personal_skill(seeded: None) -> None:
    request = RequestFactory().post("/")
    request.user = get_user_model().objects.get(username="demo")
    skill = _stored("fruit", owner="member", created_by="member")

    assert not Skill.skill_policy().can_write(request, skill)


def test_two_organisations_may_each_have_a_company_skill_of_one_name(seeded: None) -> None:
    elsewhere = _join("chief", Organisation.objects.create(name="Elsewhere"), is_admin=True)

    for admin in (AUTH, elsewhere):
        response = _client(admin).post(
            EDITOR, _skill("team-rules"), content_type="application/json"
        )

        assert response.status_code == 201, response.content


def test_another_members_personal_skill_stays_theirs(seeded: None) -> None:
    organisation = Organisation.objects.get()
    colleague = get_user_model().objects.create(username="colleague")
    Skill.objects.create(
        organisation=organisation, owner=colleague, name="private", description="x", body="y"
    )

    names = [s["name"] for s in _client(MEMBER).get("/agent/skills/").json()]

    assert "private" not in names


def test_a_user_with_no_organisation_gets_the_catalog_and_no_writes(seeded: None) -> None:
    loner = get_user_model().objects.create(username="loner")
    key = Token.objects.create(user=loner).key
    client = _client({"authorization": f"Token {key}"})

    catalog = client.get("/agent/skills/")
    post = client.post(EDITOR, _skill("lonely"), content_type="application/json")

    assert catalog.status_code == 200
    assert COMPANY_SKILL["name"] not in [s["name"] for s in catalog.json()]
    assert post.status_code == 403


def test_a_second_skill_of_one_name_in_one_scope_is_refused(seeded: None) -> None:
    member = _client(MEMBER)
    member.post(EDITOR, _skill("my-notes"), content_type="application/json")

    again = member.post(EDITOR, _skill("my-notes"), content_type="application/json")

    assert again.status_code == 400
    assert again.json()["field"] == "name"
    assert Skill.objects.filter(name="my-notes").count() == 1


def test_a_personal_skill_may_share_a_company_name_and_shadows_it(seeded: None) -> None:
    member = _client(MEMBER)
    response = member.post(EDITOR, _skill(COMPANY_SKILL["name"]), content_type="application/json")

    assert response.status_code == 201, response.content
    assert [s["name"] for s in member.get(EDITOR).json()["skills"]] == [COMPANY_SKILL["name"]]


def test_a_code_registered_name_is_reserved(seeded: None) -> None:
    response = _client(MEMBER).post(EDITOR, _skill("tidy-week"), content_type="application/json")

    assert response.status_code == 400
    assert response.json()["field"] == "name"


@pytest.mark.django_db(transaction=True)
async def test_the_agent_loads_a_stored_skill_and_answers_from_it() -> None:
    await sync_to_async(call_command)("seed_board", verbosity=0)

    events = await run(user_message(f"/{COMPANY_SKILL['name']}"), auth=MEMBER)

    calls = [e for e in events if e["type"] == "TOOL_CALL_START"]
    text = "".join(e["delta"] for e in events if e["type"] == "TEXT_MESSAGE_CONTENT")
    assert [c["toolCallName"] for c in calls] == ["load_capability"]
    assert COMPANY_SKILL["body"] in text


@pytest.mark.django_db(transaction=True)
async def test_a_user_only_skill_reaches_the_run_without_a_load() -> None:
    await sync_to_async(call_command)("seed_board", verbosity=0)
    organisation = await Organisation.objects.aget()
    await Skill.objects.acreate(
        organisation=organisation,
        name="by-hand",
        description="Only when I ask.",
        body="Say the word pineapple.",
        model_invocable=False,
    )

    events = await run(user_message("/by-hand"))

    text = "".join(e["delta"] for e in events if e["type"] == "TEXT_MESSAGE_CONTENT")
    assert not [e for e in events if e["type"] == "TOOL_CALL_START"]
    assert "pineapple" in text


def test_each_editor_row_says_whose_skill_it_is(seeded: None) -> None:
    member = _client(MEMBER)
    member.post(EDITOR, _skill("my-notes"), content_type="application/json")

    mine = {s["name"]: s["scope"] for s in member.get(EDITOR).json()["skills"]}
    company = {s["name"]: s["scope"] for s in _client(AUTH).get(EDITOR).json()["skills"]}

    assert mine == {"my-notes": "personal"}
    assert company[COMPANY_SKILL["name"]] == "shared"


@pytest.mark.django_db(transaction=True)
async def test_a_shared_skill_reaches_the_organisation_until_it_is_taken_back() -> None:
    await sync_to_async(call_command)("seed_board", verbosity=0)
    elsewhere = await Organisation.objects.acreate(name="Elsewhere")
    outsider = await sync_to_async(_join)("outsider", elsewhere)
    skill = await sync_to_async(_stored)("fruit", owner="demo", created_by="demo")

    async def reached(auth: dict[str, str]) -> tuple[bool, bool]:
        """Whether the caller's catalog lists the skill, and whether their run can load it."""
        catalog = await sync_to_async(_client(auth).get)("/agent/skills/")
        events = await run(user_message("/fruit"), auth=auth)
        text = "".join(e["delta"] for e in events if e["type"] == "TEXT_MESSAGE_CONTENT")
        return "fruit" in [s["name"] for s in catalog.json()], "pineapple" in text

    assert await reached(MEMBER) == (False, False)

    shared = await sync_to_async(_move)(_client(AUTH), skill, "shared")
    assert shared.status_code == 200, shared.content
    assert await reached(MEMBER) == (True, True)
    assert await reached(outsider) == (False, False)

    taken_back = await sync_to_async(_move)(_client(AUTH), skill, "personal")
    assert taken_back.status_code == 200, taken_back.content
    assert await reached(MEMBER) == (False, False)
    assert await reached(AUTH) == (True, True)


def test_a_skill_another_admin_takes_back_returns_to_its_creator(seeded: None) -> None:
    second_admin = _join("second", Organisation.objects.get(), is_admin=True)
    skill = _stored("fruit", owner=None, created_by="demo")

    response = _move(_client(second_admin), skill, "personal")

    assert response.status_code == 200, response.content
    skill.refresh_from_db()
    assert skill.owner.username == "demo"
    assert "fruit" not in [s["name"] for s in _client(second_admin).get("/agent/skills/").json()]


@pytest.mark.parametrize("creator", ["deactivated", "deleted", "left", "moved"])
def test_a_skill_whose_creator_would_not_see_it_cannot_be_taken_back(
    seeded: None, creator: str
) -> None:
    organisation = Organisation.objects.get()
    _join("writer", organisation)
    skill = _stored("fruit", owner=None, created_by="writer")
    writer = get_user_model().objects.get(username="writer")
    if creator == "deactivated":
        get_user_model().objects.filter(pk=writer.pk).update(is_active=False)
    elif creator == "deleted":
        writer.delete()
    elif creator == "left":
        writer.membership.delete()
    else:
        elsewhere = Organisation.objects.create(name="Elsewhere")
        Membership.objects.filter(user=writer).update(organisation=elsewhere)

    response = _move(_client(AUTH), skill, "personal")

    assert response.status_code == 400
    assert response.json()["field"] == "scope"
    assert "Turn it off instead" in response.json()["error"]
    skill.refresh_from_db()
    assert skill.owner is None


def test_the_seeded_company_skill_offers_no_way_back(seeded: None) -> None:
    rows = {s["name"]: s["scopes"] for s in _client(AUTH).get(EDITOR).json()["skills"]}

    assert rows == {COMPANY_SKILL["name"]: []}


def test_a_member_is_offered_no_share_and_refused_one(seeded: None) -> None:
    skill = _stored("fruit", owner="member", created_by="member")
    member = _client(MEMBER)
    listing = member.get(EDITOR).json()

    response = _move(member, skill, "shared")
    create = member.post(
        EDITOR, _skill("team-rules", scope="shared"), content_type="application/json"
    )

    assert [s["scopes"] for s in listing["skills"]] == [[]]
    assert listing["createScopes"] == ["personal"]
    assert response.status_code == 403
    assert create.status_code == 403
    skill.refresh_from_db()
    assert skill.owner.username == "member"


def test_an_admin_chooses_a_personal_skill(seeded: None) -> None:
    admin = _client(AUTH)

    response = admin.post(
        EDITOR, _skill("my-notes", scope="personal"), content_type="application/json"
    )

    assert response.status_code == 201, response.content
    assert Skill.objects.get(name="my-notes").owner.username == "demo"
    assert admin.get(EDITOR).json()["createScopes"] == ["shared", "personal"]


def test_a_name_the_other_scope_holds_stops_the_move(seeded: None) -> None:
    mine = _stored("fruit", owner="demo", created_by="demo")
    company = _stored("fruit", owner=None, created_by="demo")
    admin = _client(AUTH)

    for skill, scope in ((mine, "shared"), (company, "personal")):
        response = _move(admin, skill, scope)

        assert response.status_code == 400
        assert response.json()["field"] == "name"


@pytest.mark.parametrize("owner", ["demo", None])
def test_the_database_refuses_a_second_skill_of_one_name_in_one_scope(
    seeded: None, owner: str | None
) -> None:
    _stored("fruit", owner=owner, created_by="demo")

    with pytest.raises(IntegrityError):
        _stored("fruit", owner=owner, created_by="demo")


@pytest.fixture
def unconstrained_schema() -> Iterator[Any]:
    """The apps as they were when two skills could share a scope and a name; put back after."""
    before = ("board", "0007_named_agent_and_work_item")
    executor = MigrationExecutor(connection)
    latest = [key for key in executor.loader.graph.leaf_nodes() if key[0] == "board"]
    executor.migrate([before])
    yield executor.loader.project_state([before]).apps
    MigrationExecutor(connection).migrate(latest)


@pytest.mark.django_db(transaction=True)
def test_skills_that_already_clash_are_renamed_and_all_kept(unconstrained_schema: Any) -> None:
    ana = get_user_model().objects.create(username="ana")
    organisations = unconstrained_schema.get_model("board", "Organisation").objects
    skills = unconstrained_schema.get_model("board", "Skill").objects
    company, elsewhere = organisations.create(name="Demo Co"), organisations.create(name="Else")
    longest = f"{'a' * 61}-bc"

    def store(name: str, body: str, organisation: Any = company, **fields: Any) -> None:
        skills.create(
            organisation=organisation, name=name, description="x", body=body, **fields
        )

    store("notes", "off, so not the one reached", enabled=False)
    store("notes", "reached")
    store("notes", "hidden")
    store("notes-2", "had the number first")
    store("notes", "personal, reached", owner_id=ana.pk)
    store("notes", "personal, hidden", owner_id=ana.pk)
    store("notes", "another organisation", organisation=elsewhere)
    store("off", "first of two off", enabled=False)
    store("off", "second of two off", enabled=False)
    store(longest, "long, reached")
    store(longest, "long, hidden")
    written = dict(skills.values_list("pk", "updated_at"))

    executor = MigrationExecutor(connection)
    executor.migrate([key for key in executor.loader.graph.leaf_nodes() if key[0] == "board"])

    assert {skill.body: skill.name for skill in Skill.objects.all()} == {
        "off, so not the one reached": "notes-5",
        "reached": "notes",
        "hidden": "notes-3",
        "had the number first": "notes-2",
        "personal, reached": "notes",
        "personal, hidden": "notes-4",
        "another organisation": "notes",
        "first of two off": "off",
        "second of two off": "off-2",
        "long, reached": longest,
        "long, hidden": f"{'a' * 61}-2",
    }
    assert dict(Skill.objects.values_list("pk", "updated_at")) == written
