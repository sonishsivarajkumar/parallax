from __future__ import annotations

import zlib

import pytest

from parallax.models import Criterion, Document, Question
from parallax.sources.base import Source


class FakeSource(Source):
    """Deterministic corpus keyed by candidate name: 'good' candidates get positive text."""

    name = "fake"
    description = "Fake corpus for tests."

    def __init__(self, profiles: dict[str, str] | None = None) -> None:
        self.profiles = profiles or {}
        self.queries: list[str] = []

    def search(self, query: str, limit: int = 5) -> list[Document]:
        self.queries.append(query)
        for name, kind in self.profiles.items():
            if name.lower() in query.lower():
                phrase = {
                    "good": "showed significant improvement and favorable efficacy",
                    "bad": "trial terminated for toxicity and adverse events",
                    "mixed": "showed efficacy but the trial was terminated for toxicity",
                }[kind]
                return [
                    Document(
                        source=self.name,
                        identifier=f"F-{name}-{zlib.crc32(query.encode()) % 1000}-{i}",
                        title=f"{name} study {i}",
                        text=f"{name} {phrase}. Query was {query}.",
                        url=f"https://example.org/{i}",
                        year=2020,
                    )
                    for i in range(min(limit, 3))
                ]
        return []


@pytest.fixture
def criteria() -> list[Criterion]:
    return [
        Criterion(id="need", name="Unmet need", weight=1.5, search_hints=["prognosis"]),
        Criterion(id="biology", name="Biology", weight=1.0, search_hints=["mechanism"]),
        Criterion(
            id="safety",
            name="Safety risk",
            weight=1.0,
            higher_is_worse=True,
            search_hints=["toxicity"],
        ),
    ]


@pytest.fixture
def question(criteria: list[Criterion]) -> Question:
    return Question(
        title="Which indication?",
        prompt="Pick the best indication.",
        criteria=criteria,
        seed_candidates=["Alphaitis", "Betaosis", "Gammaemia", "Deltapathy"],
    )


@pytest.fixture
def fake_source() -> FakeSource:
    return FakeSource(
        {"Alphaitis": "good", "Betaosis": "bad", "Gammaemia": "mixed", "Deltapathy": "good"}
    )
