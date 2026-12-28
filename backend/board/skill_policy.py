from __future__ import annotations

from django.db.models import F, Q, QuerySet
from django.http import HttpRequest
from django_spec_agents.skills import InvalidSkillError, SkillScope

from board.models import Membership, Skill


class OrganisationSkillPolicy:
    """Members write personal skills, admins write and share the company's; everyone reads both."""

    def visible(self, request: HttpRequest) -> QuerySet[Skill]:
        """The caller's organisation's skills, personal ones first so they shadow the company's."""
        membership = _membership(request)
        if membership is None:
            return Skill.objects.none()
        return Skill.objects.filter(
            Q(owner__isnull=True) | Q(owner_id=request.user.pk),
            organisation_id=membership.organisation_id,
        ).order_by(F("owner").asc(nulls_last=True), "pk")

    def can_write(self, request: HttpRequest, skill: Skill) -> bool:
        membership = _membership(request)
        if membership is None or skill.organisation_id != membership.organisation_id:
            return False
        return membership.is_admin if skill.owner_id is None else skill.owner_id == request.user.pk

    def scope(self, request: HttpRequest, skill: Skill) -> SkillScope:
        """The editor's badge: Personal for a member's own skill, Company for the shared one."""
        return "shared" if skill.owner_id is None else "personal"

    def place(self, request: HttpRequest, skill: Skill, scope: SkillScope) -> None:
        """Share a skill with the company, or give it back to whoever wrote it, not to the caller."""
        if scope == "shared":
            skill.owner = None
            return
        if not _still_belongs(skill.created_by_id, skill.organisation_id):
            raise InvalidSkillError(
                "Nobody would have this skill, because whoever wrote it has no active account in the "
                "organisation. Turn it off instead.",
                field="scope",
            )
        skill.owner_id = skill.created_by_id

    def name_taken(self, request: HttpRequest, skill: Skill) -> bool:
        """A second row of one name in one scope would never be reached, so it is refused."""
        return (
            Skill.objects.filter(
                organisation_id=skill.organisation_id, owner_id=skill.owner_id, name=skill.name
            )
            .exclude(pk=skill.pk)
            .exists()
        )

    def new_skill(self, request: HttpRequest) -> Skill:
        """An admin's new skill is the company's, a member's their own, unless the caller asks."""
        membership = _membership(request)
        if membership is None:
            return Skill()
        owner = None if membership.is_admin else request.user
        return Skill(organisation_id=membership.organisation_id, owner=owner)


def _membership(request: HttpRequest) -> Membership | None:
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return None
    return Membership.objects.filter(user=user).first()


def _still_belongs(user_id: int | None, organisation_id: int | None) -> bool:
    """Whether that account is active and in the organisation; one deleted left no id."""
    return Membership.objects.filter(
        user_id=user_id, user__is_active=True, organisation_id=organisation_id
    ).exists()
