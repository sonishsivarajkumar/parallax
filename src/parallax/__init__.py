"""Parallax - open-source scientific reasoning for high-stakes R&D decisions."""

from parallax.engine import Engine
from parallax.models import Candidate, Criterion, Evidence, Question, Run, RunConfig
from parallax.playbooks import load_question, question_from_dict

__version__ = "0.2.0"

__all__ = [
    "Candidate",
    "Criterion",
    "Engine",
    "Evidence",
    "Question",
    "Run",
    "RunConfig",
    "__version__",
    "load_question",
    "question_from_dict",
]
