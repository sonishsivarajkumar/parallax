from __future__ import annotations

import pytest

from parallax.engine.scoring import evidence_score, rank_with_uncertainty, utility
from parallax.models import (
    Candidate,
    Citation,
    Criterion,
    CriterionScore,
    Evidence,
    Question,
    Stance,
)


def ev(stance: str, strength: float = 0.8, crit: str = "c") -> Evidence:
    return Evidence(
        candidate_id="x",
        claim="claim",
        stance=Stance(stance),
        strength=strength,
        criterion_ids=[crit],
        citation=Citation(source="t"),
    )


CRIT = Criterion(id="c", name="C")
BAD = Criterion(id="c", name="Risk", higher_is_worse=True)


def test_no_evidence_is_neutral_and_wide():
    s = evidence_score(CRIT, [])
    assert s.estimate == pytest.approx(5.0)
    assert s.width > 8


def test_support_raises_conflict_lowers():
    assert evidence_score(CRIT, [ev("supports")] * 3).estimate > 6
    assert evidence_score(CRIT, [ev("conflicts")] * 3).estimate < 4


def test_more_evidence_narrows_range():
    few = evidence_score(CRIT, [ev("supports")])
    many = evidence_score(CRIT, [ev("supports")] * 10)
    assert many.width < few.width


def test_disagreement_widens_range():
    agree = evidence_score(CRIT, [ev("supports")] * 6)
    split = evidence_score(CRIT, [ev("supports")] * 3 + [ev("conflicts")] * 3)
    assert split.width > agree.width


def test_higher_is_worse_inverts():
    # evidence that the candidate is a good option => low risk score
    assert evidence_score(BAD, [ev("supports")] * 4).estimate < 4


def test_estimate_never_saturates_on_thin_evidence():
    assert evidence_score(CRIT, [ev("supports", 1.0)]).estimate < 8


def test_untagged_evidence_counts_weakly():
    tagged = evidence_score(CRIT, [ev("supports")])
    untagged = evidence_score(
        CRIT, [ev("supports", crit="other").model_copy(update={"criterion_ids": []})]
    )
    assert 5 < untagged.estimate < tagged.estimate


def test_criterion_score_orders_bounds():
    s = CriterionScore(criterion_id="c", estimate=9, low=7, high=3)
    assert (s.low, s.high, s.estimate) == (3, 7, 7)


def _q() -> Question:
    return Question(
        title="t",
        prompt="p",
        criteria=[
            Criterion(id="a", name="A", weight=2),
            Criterion(id="r", name="R", higher_is_worse=True),
        ],
    )


def _cand(name: str, a: float, r: float, w: float = 0.5) -> Candidate:
    return Candidate(
        name=name,
        scores={
            "a": CriterionScore(
                criterion_id="a", estimate=a, low=max(a - w, 0), high=min(a + w, 10)
            ),
            "r": CriterionScore(
                criterion_id="r", estimate=r, low=max(r - w, 0), high=min(r + w, 10)
            ),
        },
    )


def test_utility_direction_corrects():
    q = _q()
    assert utility(q, _cand("x", 8, 2).scores) > utility(q, _cand("y", 8, 8).scores)


def test_rank_orders_and_is_deterministic():
    q = _q()
    cands = [_cand("low", 2, 8), _cand("high", 9, 1), _cand("mid", 6, 4)]
    r1 = rank_with_uncertainty(q, cands, shortlist_size=1, samples=500, seed=3)
    r2 = rank_with_uncertainty(q, cands, shortlist_size=1, samples=500, seed=3)
    assert [r.candidate_id for r in r1] == [r.candidate_id for r in r2]
    assert r1[0].candidate_id == cands[1].id
    assert r1[0].decision == "pursue"
    assert r1[-1].decision == "set_aside"
    assert sum(r.p_top_k for r in r1) == pytest.approx(1.0, abs=1e-6)


def test_overlapping_ranges_yield_validate():
    q = _q()
    cands = [_cand("a", 6, 4, w=3), _cand("b", 6.2, 4, w=3), _cand("c", 1, 9, w=0.1)]
    ranked = rank_with_uncertainty(q, cands, shortlist_size=1, samples=2000)
    decisions = {r.candidate_id: r.decision for r in ranked}
    assert decisions[cands[0].id] == "validate"
    assert decisions[cands[1].id] == "validate"


def test_pruned_candidates_are_not_ranked():
    q = _q()
    c = _cand("gone", 5, 5)
    c.pruned = True
    assert (
        rank_with_uncertainty(q, [c, _cand("kept", 5, 5)], 1, samples=100)[0].candidate_id != c.id
    )
