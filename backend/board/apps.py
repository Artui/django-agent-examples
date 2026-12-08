from __future__ import annotations

from django.apps import AppConfig


class BoardConfig(AppConfig):
    name = "board"
    verbose_name = "Scheduling board"

    def ready(self) -> None:
        # Registers the guides check; the mounts it reads load only when it runs.
        import agent.guide_sets  # noqa: F401
