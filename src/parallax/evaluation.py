"""Evaluation harness: measure whether a configuration actually finds the right answers.

Two kinds of benchmark:

* **Retrospective** (YAML): real questions with known outcomes, e.g. "which of these
  indications later reached approval?". Run each case under several *variants* (LLM,
  depth budget, sources) and score the rankings against the truth.
* **Synthetic** (built in): candidates with hidden ground-truth quality behind a noisy
  synthetic corpus. Cheap, offline and deterministic, so it is ideal for regression
  tests of the search and ranking logic (e.g. "does more depth budget help?").

Metrics per case: precision@k, recall@k, average precision, nDCG@k, reciprocal rank of
the first positive, and the Brier score of P(shortlist) against the truth (calibration).
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from pathlib import Path
from statistics import mean
from typing import Any

import yaml
from pydantic import BaseModel, Field

from parallax.engine.orchestrator import Engine
from parallax.llm import get_llm
from parallax.models import Question, Run, RunConfig
from parallax.playbooks import question_from_dict
from parallax.sources import build_sources
from parallax.sources.base import Source

# ----------------------------------------------------------------------------- metrics


def precision_at_k(ranked: Sequence[str], positives: set[str], k: int) -> float:
    return sum(1 for x in ranked[:k] if x in positives) / k if k else 0.0


def recall_at_k(ranked: Sequence[str], positives: set[str], k: int) -> float:
    return sum(1 for x in ranked[:k] if x in positives) / len(positives) if positives else 0.0


def average_precision(ranked: Sequence[str], positives: set[str]) -> float:
    hits, total = 0, 0.0
    for i, x in enumerate(ranked, start=1):
        if x in positives:
            hits += 1
            total += hits / i
    return total / len(positives) if positives else 0.0


def ndcg_at_k(ranked: Sequence[str], positives: set[str], k: int) -> float:
    dcg = sum(1 / math.log2(i + 1) for i, x in enumerate(ranked[:k], start=1) if x in positives)
    ideal = sum(1 / math.log2(i + 1) for i in range(1, min(k, len(positives)) + 1))
    return dcg / ideal if ideal else 0.0


def reciprocal_rank(ranked: Sequence[str], positives: set[str]) -> float:
    return next((1 / i for i, x in enumerate(ranked, start=1) if x in positives), 0.0)


def brier(probabilities: dict[str, float], positives: set[str]) -> float:
    if not probabilities:
        return 0.0
    return mean((p - (1.0 if name in positives else 0.0)) ** 2 for name, p in probabilities.items())


def score_run(run: Run, positives: Sequence[str], k: int | None = None) -> dict[str, float]:
    k = k or run.config.shortlist_size
    norm = lambda s: " ".join(s.casefold().split())  # noqa: E731
    pos = {norm(p) for p in positives}
    ranked = [norm(run.candidate(r.candidate_id).name) for r in run.ranking]
    probs = {norm(run.candidate(r.candidate_id).name): r.p_top_k for r in run.ranking}
    return {
        "precision_at_k": precision_at_k(ranked, pos, k),
        "recall_at_k": recall_at_k(ranked, pos, k),
        "average_precision": average_precision(ranked, pos),
        "ndcg_at_k": ndcg_at_k(ranked, pos, k),
        "reciprocal_rank": reciprocal_rank(ranked, pos),
        "brier": brier(probs, pos),
        "evidence": float(len(run.evidence)),
    }


# ---------------------------------------------------------------------------- spec


class Variant(BaseModel):
    name: str
    llm: str = "offline"
    run: dict[str, Any] = Field(default_factory=dict)


class Case(BaseModel):
    name: str = ""
    question: dict[str, Any] | str
    positives: list[str]
    run: dict[str, Any] = Field(default_factory=dict)


class Benchmark(BaseModel):
    name: str
    description: str = ""
    k: int | None = None
    variants: list[Variant] = Field(default_factory=lambda: [Variant(name="offline")])
    cases: list[Case]


def load_benchmark(path: str | Path) -> tuple[Benchmark, Path]:
    p = Path(path)
    return Benchmark(**yaml.safe_load(p.read_text())), p.parent.resolve()


def _question(case: Case, base_dir: Path) -> tuple[Question, dict[str, Any]]:
    if isinstance(case.question, str):
        raw = yaml.safe_load((base_dir / case.question).read_text())
    else:
        raw = dict(case.question)
    return question_from_dict(raw), dict(raw.get("run") or {})


SourceFactory = Callable[[Case, RunConfig], dict[str, Source]]


def run_benchmark(
    bench: Benchmark,
    base_dir: Path = Path("."),
    source_factory: SourceFactory | None = None,
    on_event: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Run every case under every variant. Returns per-case and mean metrics per variant."""
    say = on_event or (lambda _m: None)
    results: dict[str, Any] = {"benchmark": bench.name, "variants": {}}
    for variant in bench.variants:
        llm = get_llm(variant.llm)
        rows: list[dict[str, Any]] = []
        for i, case in enumerate(bench.cases):
            question, qrun = _question(case, base_dir)
            config = RunConfig(**{**qrun, **case.run, **variant.run})
            sources = (
                source_factory(case, config) if source_factory else build_sources(config.sources)
            )
            run = Engine(
                llm, sources, max_workers=1 if variant.llm == "offline" else 8, base_dir=base_dir
            ).run(Run(project_id="benchmark", question=question, config=config))
            if run.error:
                say(f"[{variant.name}] case {case.name or i}: failed - {run.error}")
                continue
            metrics = score_run(run, case.positives, bench.k)
            rows.append({"case": case.name or f"case-{i + 1}", **metrics})
            say(f"[{variant.name}] {case.name or i}: AP={metrics['average_precision']:.2f}")
        means = (
            {m: round(mean(float(r[m]) for r in rows), 4) for m in rows[0] if m != "case"}
            if rows
            else {}
        )
        results["variants"][variant.name] = {"mean": means, "cases": rows}
    return results


# ----------------------------------------------------------------------- synthetic


def synthetic_benchmark(
    n_cases: int = 6,
    n_candidates: int = 16,
    k: int = 4,
    depths: Sequence[int] = (0, 8, 32),
) -> tuple[Benchmark, SourceFactory]:
    """Cases with hidden ground truth behind a noisy synthetic corpus (offline, deterministic)."""
    from parallax.demo import SyntheticCorpus

    names = [f"Condition {i:02d}" for i in range(1, n_candidates + 1)]
    cases = []
    for seed in range(1, n_cases + 1):
        corpus = SyntheticCorpus(seed=seed * 101, candidates=names)
        truth = sorted(names, key=corpus.profile, reverse=True)[:k]
        cases.append(
            Case(
                name=f"synthetic-{seed}",
                question={
                    "playbook": "indication_selection",
                    "title": f"Synthetic case {seed}",
                    "prompt": "Find the candidates with the best hidden profile.",
                    "seed_candidates": names,
                },
                positives=truth,
                run={
                    "sources": ["illustrative"],
                    "shortlist_size": k,
                    "seed": seed,
                    "monte_carlo_samples": 500,
                },
            )
        )
    bench = Benchmark(
        name="synthetic",
        description="Hidden-truth synthetic corpus; tests search allocation and ranking, not biology.",
        k=k,
        variants=[
            *(Variant(name=f"depth-{d}", run={"depth_budget": d}) for d in depths),
            # same budget as the deepest variant, spread evenly: isolates the value of UCB allocation
            Variant(
                name=f"depth-{max(depths)}-round-robin",
                run={"depth_budget": max(depths), "allocation": "round_robin"},
            ),
        ],
        cases=cases,
    )

    def factory(case: Case, config: RunConfig) -> dict[str, Source]:
        seed = int(case.name.rsplit("-", 1)[1]) * 101
        return {"illustrative": SyntheticCorpus(seed=seed, candidates=names)}

    return bench, factory
