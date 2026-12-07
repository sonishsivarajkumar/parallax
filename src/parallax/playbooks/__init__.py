"""Playbooks: reusable decision frameworks (criteria, weights, levels, search hints).

A question file can reference a playbook by name and override any part of it::

    playbook: indication_selection
    title: Where should our liver-directed base editor go next?
    prompt: ...
    criteria_overrides:
      landscape: {weight: 0.5}
"""

from __future__ import annotations

from importlib import resources
from pathlib import Path
from typing import Any

import yaml

from parallax.models import Criterion, Question


def list_playbooks() -> dict[str, dict[str, Any]]:
    out = {}
    for f in sorted(resources.files(__package__).iterdir(), key=lambda p: p.name):
        if f.name.endswith(".yaml"):
            data = yaml.safe_load(f.read_text())
            out[data["name"]] = data
    return out


def load_playbook(name: str) -> dict[str, Any]:
    books = list_playbooks()
    if name not in books:
        raise KeyError(f"unknown playbook {name!r}; available: {sorted(books)}")
    return books[name]


def question_from_dict(data: dict[str, Any]) -> Question:
    data = dict(data)
    playbook = data.get("playbook")
    if playbook and playbook != "custom" and "criteria" not in data:
        book = load_playbook(playbook)
        crits = [dict(c) for c in book["criteria"]]
        overrides: dict[str, dict[str, Any]] = data.pop("criteria_overrides", {}) or {}
        drop = set(data.pop("drop_criteria", []) or [])
        crits = [{**c, **overrides.get(c["id"], {})} for c in crits if c["id"] not in drop]
        data["criteria"] = [Criterion(**c) for c in crits]
    data.pop("criteria_overrides", None)
    data.pop("drop_criteria", None)
    data.pop("run", None)
    return Question(**data)


def load_question(path: str | Path) -> tuple[Question, dict[str, Any]]:
    """Load a question YAML. Returns the question and the optional ``run:`` config block."""

    raw = yaml.safe_load(Path(path).read_text())
    return question_from_dict(raw), dict(raw.get("run") or {})
