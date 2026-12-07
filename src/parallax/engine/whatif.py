"""What-if analysis: re-rank an existing run under different criterion weights.

No new searches and no model calls: the evidence and score ranges are fixed, only the
team's priorities change. This answers "would our shortlist change if we cared more
about safety than whitespace?" in milliseconds, and can be saved as a new version.
"""

from __future__ import annotations

from typing import Any

from parallax.engine.scoring import rank_with_uncertainty
from parallax.models import (
    Question,
    RankedCandidate,
    Run,
    RunStatus,
    StepKind,
    TraceStep,
    new_id,
    utcnow,
)


def reweighted_question(question: Question, weights: dict[str, float]) -> Question:
    unknown = set(weights) - {c.id for c in question.criteria}
    if unknown:
        raise ValueError(f"unknown criteria: {sorted(unknown)}")
    if any(w < 0 for w in weights.values()):
        raise ValueError("weights must be >= 0")
    crits = [
        c.model_copy(update={"weight": float(weights.get(c.id, c.weight))})
        for c in question.criteria
    ]
    if not any(c.weight > 0 for c in crits):
        raise ValueError("at least one criterion needs a positive weight")
    return question.model_copy(update={"criteria": crits})


def rerank(
    run: Run, weights: dict[str, float], shortlist_size: int | None = None
) -> tuple[Question, list[RankedCandidate]]:
    q = reweighted_question(run.question, weights)
    k = shortlist_size or run.config.shortlist_size
    ranking = rank_with_uncertainty(
        q, run.candidates, k, run.config.monte_carlo_samples, run.config.seed
    )
    return q, ranking


def diff_rankings(base: list[RankedCandidate], new: list[RankedCandidate]) -> list[dict[str, Any]]:
    old = {r.candidate_id: r for r in base}
    rows = []
    for r in new:
        b = old.get(r.candidate_id)
        rows.append(
            {
                "candidate_id": r.candidate_id,
                "rank": r.rank,
                "base_rank": b.rank if b else None,
                "change": (b.rank - r.rank) if b else None,
                "score": r.score,
                "score_low": r.score_low,
                "score_high": r.score_high,
                "p_top_k": r.p_top_k,
                "base_p_top_k": b.p_top_k if b else None,
                "decision": r.decision,
                "base_decision": b.decision if b else None,
            }
        )
    return rows


def as_new_version(
    run: Run, weights: dict[str, float], version: int, shortlist_size: int | None = None
) -> Run:
    """A new, complete run version that reuses the evidence under new weights."""
    q, ranking = rerank(run, weights, shortlist_size)
    config = run.config.model_copy(
        update={"shortlist_size": shortlist_size or run.config.shortlist_size}
    )
    changed = ", ".join(
        f"{c.name} {o.weight:g}->{c.weight:g}"
        for c, o in zip(q.criteria, run.question.criteria, strict=True)
        if c.weight != o.weight
    )
    trace = [
        *run.trace,
        TraceStep(
            kind=StepKind.rank,
            title=f"What-if re-weighting of v{run.version}",
            detail=f"Same evidence, new weights: {changed or 'unchanged'}.",
        ),
    ]
    return run.model_copy(
        deep=True,
        update={
            "id": new_id("run"),
            "version": version,
            "question": q,
            "config": config,
            "ranking": ranking,
            "trace": trace,
            "status": RunStatus.complete,
            "created_at": utcnow(),
            "finished_at": utcnow(),
        },
    )
