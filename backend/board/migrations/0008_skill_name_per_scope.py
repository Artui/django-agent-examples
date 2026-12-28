from __future__ import annotations

from typing import Any

from django.conf import settings
from django.db import migrations, models

MAX_NAME_LENGTH = 64


def rename_clashing_skills(apps: Any, schema_editor: Any) -> None:
    """Number the skills no one could reach; the one a scope's people had keeps its name."""
    skills = apps.get_model("board", "Skill").objects.using(schema_editor.connection.alias)
    # Every name in the organisation, not the scope alone: a new name that another scope holds
    # would hide that skill, or be hidden by it.
    names: dict[int, set[str]] = {}
    for organisation_id, name in skills.values_list("organisation_id", "name"):
        names.setdefault(organisation_id, set()).add(name)

    reached: set[tuple[int, int | None, str]] = set()
    # A run took the first enabled row, so that is the order here.
    for skill in skills.order_by("-enabled", "pk"):
        scope = (skill.organisation_id, skill.owner_id, skill.name)
        if scope not in reached:
            reached.add(scope)
            continue
        name = _numbered(skill.name, names[skill.organisation_id])
        names[skill.organisation_id].add(name)
        # An update, so `updated_at` stays what it was.
        skills.filter(pk=skill.pk).update(name=name)


def _numbered(name: str, taken: set[str]) -> str:
    number = 2
    while True:
        suffix = f"-{number}"
        candidate = name[: MAX_NAME_LENGTH - len(suffix)].rstrip("-") + suffix
        if candidate not in taken:
            return candidate
        number += 1


class Migration(migrations.Migration):
    dependencies = [
        ("board", "0007_named_agent_and_work_item"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RunPython(rename_clashing_skills, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="skill",
            constraint=models.UniqueConstraint(
                fields=("organisation", "owner", "name"), name="board_skill_personal_name"
            ),
        ),
        migrations.AddConstraint(
            model_name="skill",
            constraint=models.UniqueConstraint(
                condition=models.Q(("owner__isnull", True)),
                fields=("organisation", "name"),
                name="board_skill_company_name",
            ),
        ),
    ]
