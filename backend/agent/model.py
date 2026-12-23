from __future__ import annotations

import os
from typing import Any

from agent.scripted import build_scripted_model, build_scripted_planner, build_scripted_reviewer
from agent.scripted_compiler import build_scripted_compiler


def build_demo_model() -> Any:
    """`DEMO_MODEL`, which needs its provider's extra and API key, or the scripted model."""
    configured = os.environ.get("DEMO_MODEL", "").strip()
    if configured:
        return configured
    return build_scripted_model()


def build_planner_model() -> Any:
    """The planner's model: the same choice, with a script that answers the parent."""
    configured = os.environ.get("DEMO_MODEL", "").strip()
    return configured or build_scripted_planner()


def build_reviewer_model() -> Any:
    """The approval reviewer's model: the same choice, its own script, as the planner's."""
    configured = os.environ.get("DEMO_MODEL", "").strip()
    return configured or build_scripted_reviewer()


def build_widget_compiler_model() -> Any:
    """The model that writes a live widget's recipe: the same choice, its own script."""
    configured = os.environ.get("DEMO_MODEL", "").strip()
    return configured or build_scripted_compiler()


def is_offline() -> bool:
    return not os.environ.get("DEMO_MODEL", "").strip()
