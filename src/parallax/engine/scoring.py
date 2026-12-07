"""Deterministic scoring maths: evidence aggregation, utilities and uncertainty-aware ranking.

The LLM proposes scores with rationales, but the *ranking* is computed here, in code,
so it is reproducible, auditable and honest about uncertainty:

* :func:`evidence_score` turns a bag of cited for/against evidence into a 0-10 estimate
  with a range that narrows as evidence accumulates. It is used by the offline
  provider and as a sanity anchor for LLM-proposed scores.
* :func:`utility` direction-corrects and weights criterion scores.
* :func:`rank_with_uncertainty` Monte-Carlo samples every score from its range and
  reports, per candidate, the probability of making the shortlist and a rank interval.
"""

from __future__ import annotations

import math
import random
from collections.abc import Iterable, Sequence

from parallax.models import (
    Candidate,
    Criterion,
    CriterionScore,
    Evidence,
    Question,
    RankedCandidate,
    Stance,
)

_SIGN = {Stance.supports: 1.0, Stance.conflicts: -1.0, Stance.neutral: 0.0}


def evidence_score(criterion: Criterion, evidence: Iterable[Evidence]) -> CriterionScore:
    """Aggregate evidence for one criterion into an estimate and a plausible range.

    Favourability starts at a neutral 5 and moves with the strength-weighted balance of
    supporting vs conflicting evidence (saturating via tanh). The half-width of the range
    shrinks with the total weight of relevant evidence.
    """

    relevant: list[tuple[Evidence, float]] = []
    for ev in evidence:
        if criterion.id in ev.criterion_ids:
            relevant.append((ev, 1.0))
        elif not ev.criterion_ids:
            relevant.append((ev, 0.35))  # untagged evidence informs every criterion weakly

    balance = sum(_SIGN[ev.stance] * ev.strength * w for ev, w in relevant)
    mass = sum(ev.strength * w for ev, w in relevant)
    pro = sum(ev.strength * w for ev, w in relevant if ev.stance is Stance.supports)
    con = sum(ev.strength * w for ev, w in relevant if ev.stance is Stance.conflicts)
    # Laplace-smoothed balance: two pseudo-units of neutral prior keep thin evidence modest
    fav = 5.0 + 4.5 * balance / (mass + 2.0)
    # range narrows with evidence mass and widens with disagreement between sources
    disagreement = 2.0 * min(pro, con) / (pro + con) if pro + con else 0.0
    half = 4.0 / math.sqrt(1.0 + mass) + 1.5 * disagreement + 0.3
    score = 10.0 - fav if criterion.higher_is_worse else fav
    lo, hi = max(0.0, score - half), min(10.0, score + half)
    n_for = sum(1 for ev, _ in relevant if ev.stance is Stance.supports)
    n_against = sum(1 for ev, _ in relevant if ev.stance is Stance.conflicts)
    return CriterionScore(
        criterion_id=criterion.id,
        estimate=round(score, 2),
        low=round(lo, 2),
        high=round(hi, 2),
        label=criterion.label_for(score),
        rationale=(
            f"{n_for} supporting and {n_against} conflicting items (evidence mass {mass:.2f})."
            if relevant
            else "No direct evidence found; prior only."
        ),
        evidence_ids=[ev.id for ev, _ in relevant],
    )


def criterion_utility(criterion: Criterion, value: float) -> float:
    return 10.0 - value if criterion.higher_is_worse else value


def utility(
    question: Question, scores: dict[str, CriterionScore], which: str = "estimate"
) -> float:
    """Weighted mean of direction-corrected criterion scores (0-10)."""

    num = den = 0.0
    for c in question.criteria:
        s = scores.get(c.id)
        if s is None or c.weight == 0:
            continue
        raw = getattr(s, which)
        if which in ("low", "high") and c.higher_is_worse:
            # the pessimistic bound of a "bad" criterion is its *high* value
            raw = s.high if which == "low" else s.low
        num += c.weight * criterion_utility(c, raw)
        den += c.weight
    return num / den if den else 0.0


def uncertainty(question: Question, scores: dict[str, CriterionScore]) -> float:
    """Weighted mean range width - how much there is still to learn about a candidate."""

    num = den = 0.0
    for c in question.criteria:
        s = scores.get(c.id)
        width = s.width if s else 10.0
        num += c.weight * width
        den += c.weight
    return num / den if den else 10.0


def _triangular(rng: random.Random, s: CriterionScore) -> float:
    if s.high - s.low < 1e-9:
        return s.estimate
    return rng.triangular(s.low, s.high, s.estimate)


def rank_with_uncertainty(
    question: Question,
    candidates: Sequence[Candidate],
    shortlist_size: int,
    samples: int = 2000,
    seed: int = 7,
) -> list[RankedCandidate]:
    active = [c for c in candidates if not c.pruned]
    if not active:
        return []
    rng = random.Random(seed)
    k = min(shortlist_size, len(active))
    weights = [c.weight for c in question.criteria]
    wsum = sum(weights) or 1.0
    ranks: dict[str, list[int]] = {c.id: [] for c in active}
    in_top: dict[str, int] = {c.id: 0 for c in active}

    for _ in range(samples):
        draws: list[tuple[float, str]] = []
        for cand in active:
            total = 0.0
            for crit, w in zip(question.criteria, weights, strict=True):
                s = cand.scores.get(crit.id)
                v = _triangular(rng, s) if s else rng.uniform(0, 10)
                total += w * criterion_utility(crit, v)
            draws.append((total / wsum, cand.id))
        draws.sort(reverse=True)
        for r, (_, cid) in enumerate(draws, start=1):
            ranks[cid].append(r)
            if r <= k:
                in_top[cid] += 1

    out: list[RankedCandidate] = []
    for cand in active:
        rs = sorted(ranks[cand.id])
        p = in_top[cand.id] / samples
        if p >= 0.6:
            decision = "pursue"
        elif p >= 0.15:
            decision = "validate"
        else:
            decision = "set_aside"
        # value-of-information proxy: the criterion whose uncertainty, weighted, is largest
        voi = max(
            question.criteria,
            key=lambda c: c.weight * (cand.scores[c.id].width if c.id in cand.scores else 10.0),
        )
        out.append(
            RankedCandidate(
                candidate_id=cand.id,
                rank=0,
                score=round(utility(question, cand.scores), 3),
                score_low=round(utility(question, cand.scores, "low"), 3),
                score_high=round(utility(question, cand.scores, "high"), 3),
                p_top_k=round(p, 3),
                rank_low=rs[int(0.05 * (len(rs) - 1))],
                rank_high=rs[int(0.95 * (len(rs) - 1))],
                decision=decision,
                most_uncertain_criterion=voi.id,
            )
        )
    # primary sort by probability of making the shortlist, then by point estimate
    out.sort(key=lambda r: (-r.p_top_k, -r.score))
    for i, rc in enumerate(out, start=1):
        rc.rank = i
    return out
