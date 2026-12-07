"""Seed an illustrative workspace with no network and no API keys.

The demo runs the *real* engine (expansion, breadth/depth search, challenge, Monte-Carlo
ranking) with the offline provider over a synthetic corpus. Every document is
generated from templates and marked as illustrative: none of it is a real finding.
"""

from __future__ import annotations

import random
import zlib

from parallax.engine.orchestrator import Engine
from parallax.llm.offline import OfflineLLM
from parallax.models import Document, Run, RunConfig
from parallax.playbooks import question_from_dict
from parallax.sources.base import Source
from parallax.store import Store

CANDIDATES = [
    "Familial hypercholesterolemia",
    "Transthyretin amyloidosis",
    "Alpha-1 antitrypsin deficiency",
    "Primary hyperoxaluria type 1",
    "Hereditary angioedema",
    "Wilson disease",
    "Phenylketonuria",
    "Glycogen storage disease Ia",
    "Ornithine transcarbamylase deficiency",
    "Hemophilia B",
    "Elevated lipoprotein(a)",
    "Crigler-Najjar syndrome",
]
LATE_ADDITION = "Homozygous familial hypercholesterolemia"

POS = [
    "findings were promising and significantly improved outcomes in the model",
    "data were favorable and well tolerated with a durable benefit",
    "results were validated in an independent cohort and associated with strong effect",
]
NEG = [
    "findings were disappointing; the program was terminated for lack of efficacy",
    "a safety concern emerged with adverse hepatotoxicity signals",
    "results did not replicate and showed no significant effect",
]
NEU = ["the topic was reviewed without new primary data", "observations were descriptive only"]


class SyntheticCorpus(Source):
    """Generates plausible-looking but explicitly fake records from hidden 'true' profiles."""

    name = "illustrative"
    description = "Synthetic illustrative corpus (not real data)."

    def __init__(self, seed: int = 11, candidates: list[str] | None = None) -> None:
        self.seed = seed
        self.candidates = sorted(candidates or [*CANDIDATES, LATE_ADDITION], key=len, reverse=True)

    def profile(self, candidate: str) -> float:
        """Hidden ground truth: probability that a record about the candidate is favourable."""
        rng = random.Random(zlib.crc32(f"{self.seed}:{candidate}".encode()))
        return rng.uniform(0.15, 0.9)

    _profile = profile

    def search(self, query: str, limit: int = 5) -> list[Document]:
        cand = next((c for c in self.candidates if c.lower() in query.lower()), None)
        if cand is None:
            return []
        p = self._profile(cand)
        rng = random.Random(zlib.crc32(f"{self.seed}:{query}".encode()))
        docs = []
        for i in range(rng.randint(max(1, limit - 2), limit)):
            roll = rng.random()
            phrase = rng.choice(POS if roll < p else NEG if roll < p + (1 - p) * 0.8 else NEU)
            ident = f"DEMO-{zlib.crc32(f'{query}:{i}'.encode()) % 100000:05d}"
            topic = query.replace(cand, "").strip() or "overview"
            docs.append(
                Document(
                    source=self.name,
                    identifier=ident,
                    title=f"[Illustrative] {cand}: {topic}",
                    text=f"Illustrative record for {cand} ({topic}): {phrase}.",
                    url="",
                    year=2015 + rng.randint(0, 10),
                )
            )
        return docs


QUESTION = {
    "title": "Where should a liver-directed gene-editing platform go next?",
    "prompt": (
        "We have a one-time, in vivo, liver-directed editing platform. Which indications "
        "offer the strongest, most differentiated therapeutic opportunity given delivery "
        "feasibility, clinical need, competition and the advantage of a permanent edit?"
    ),
    "playbook": "indication_selection",
    "constraints": [
        "Liver hepatocyte delivery only (LNP)",
        "First-in-human within 30 months",
    ],
    "prior_hypotheses": ["Familial hypercholesterolemia"],
    "seed_candidates": CANDIDATES,
}


def seed_demo(store: Store, on_event=None) -> list[Run]:
    project = store.get_or_create_project(
        "Demo - indication selection",
        "Illustrative workspace generated from a synthetic corpus. Not real findings.",
    )
    runs = []
    for version, (extra, depth) in enumerate([([], 8), ([LATE_ADDITION], 20)], start=1):
        data = dict(QUESTION)
        data["seed_candidates"] = CANDIDATES + extra
        question = question_from_dict(data)
        run = Run(
            project_id=project.id,
            version=store.next_version(project.id),
            question=question,
            config=RunConfig(depth_budget=depth, sources=["illustrative"], seed=version),
            illustrative=True,
        )
        engine = Engine(
            OfflineLLM(), {"illustrative": SyntheticCorpus()}, on_event=on_event, max_workers=1
        )
        store.save_run(engine.run(run))
        runs.append(run)
    return runs
