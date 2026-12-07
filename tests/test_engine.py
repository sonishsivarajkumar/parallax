from __future__ import annotations

from typing import Any

from parallax.engine import schemas as S
from parallax.engine.orchestrator import Engine
from parallax.llm.base import LLMError
from parallax.llm.offline import OfflineLLM
from parallax.models import Run, RunConfig, RunStatus, StepKind


def make_run(question, **cfg) -> Run:
    return Run(
        project_id="p",
        question=question,
        config=RunConfig(sources=["fake"], monte_carlo_samples=300, **cfg),
    )


def test_offline_run_completes_and_ranks_good_above_bad(question, fake_source):
    run = Engine(OfflineLLM(), {"fake": fake_source}, max_workers=1).run(
        make_run(question, depth_budget=4)
    )
    assert run.status is RunStatus.complete, run.error
    names = [run.candidate(r.candidate_id).name for r in run.ranking]
    assert names.index("Alphaitis") < names.index("Betaosis")
    assert run.evidence, "expected evidence"


def test_every_evidence_item_is_traceable(question, fake_source):
    run = Engine(OfflineLLM(), {"fake": fake_source}, max_workers=4).run(make_run(question))
    step_ids = {s.id for s in run.trace}
    for e in run.evidence:
        assert e.trace_step_id in step_ids
        assert e.citation.identifier.startswith("F-")
    for s in run.trace:
        assert s.parent_id is None or s.parent_id in step_ids
    for c in run.candidates:
        for score in c.scores.values():
            assert set(score.evidence_ids) <= {e.id for e in run.evidence_for(c.id)}


def test_trace_for_candidate_includes_root(question, fake_source):
    run = Engine(OfflineLLM(), {"fake": fake_source}, max_workers=1).run(make_run(question))
    cid = run.candidates[0].id
    kinds = {s.kind for s in run.trace_for(cid)}
    assert StepKind.frame in kinds and StepKind.search in kinds


def test_challenge_steps_for_leaders(question, fake_source):
    run = Engine(OfflineLLM(), {"fake": fake_source}, max_workers=1).run(
        make_run(question, challenge_top_k=2)
    )
    assert sum(1 for s in run.trace if s.kind is StepKind.challenge) == 2


def test_no_candidates_fails_cleanly(criteria, fake_source):
    from parallax.models import Question

    q = Question(title="t", prompt="p", criteria=criteria)
    run = Engine(OfflineLLM(), {"fake": fake_source}).run(make_run(q))
    assert run.status is RunStatus.failed
    assert "no candidates" in run.error


class HallucinatingLLM(OfflineLLM):
    """Points at documents that do not exist and invents criterion ids / evidence ids."""

    name = "hallucinating"

    def _task_extract(self, documents, **_: Any) -> S.Extraction:
        return S.Extraction(
            items=[
                S.ExtractedEvidence(
                    doc_index=99,
                    claim="ghost",
                    stance="supports",
                    strength=1,
                    criterion_ids=["need"],
                ),
                S.ExtractedEvidence(
                    doc_index=0,
                    claim="real",
                    stance="supports",
                    strength=5,
                    criterion_ids=["nope", "need"],
                ),
            ]
        )

    def _task_score(self, question, candidate, evidence, **_: Any) -> S.ScoreSheet:
        return S.ScoreSheet(
            scores=[
                S.ScoredCriterion(
                    criterion_id="need",
                    estimate=42,
                    low=-3,
                    high=11,
                    rationale="r",
                    evidence_ids=["ev_fake"],
                )
            ],
            summary="s",
            risks=[],
            next_experiments=[],
        )


def test_engine_guards_against_hallucinated_references(question, fake_source):
    run = Engine(HallucinatingLLM(), {"fake": fake_source}, max_workers=1).run(
        make_run(question, depth_budget=0)
    )
    assert run.status is RunStatus.complete
    assert all(e.claim == "real" for e in run.evidence)
    assert all(e.criterion_ids == ["need"] for e in run.evidence)
    assert all(e.strength <= 1 for e in run.evidence)
    for c in run.candidates:
        s = c.scores["need"]
        assert 0 <= s.low <= s.estimate <= s.high <= 10
        assert s.evidence_ids == []
        # criteria the model skipped fall back to the evidence-balance score
        assert "biology" in c.scores


class FailingScoreLLM(OfflineLLM):
    def _task_score(self, **_: Any):
        raise LLMError("boom")


def test_scoring_failure_falls_back(question, fake_source):
    run = Engine(FailingScoreLLM(), {"fake": fake_source}, max_workers=1).run(
        make_run(question, depth_budget=0)
    )
    assert run.status is RunStatus.complete
    assert all(len(c.scores) == 3 for c in run.candidates)
    assert any(s.kind is StepKind.note and "fallback" in s.title.lower() for s in run.trace)


def test_source_errors_are_recorded_not_fatal(question):
    from parallax.sources.base import Source

    class Boom(Source):
        name = "boom"

        def search(self, query, limit=5):
            raise RuntimeError("down")

    run = Engine(OfflineLLM(), {"boom": Boom()}, max_workers=1).run(
        make_run(question, depth_budget=0)
    )
    assert run.status is RunStatus.complete
    assert any("boom failed" in s.title for s in run.trace)


def test_internal_data_source_is_added(tmp_path, criteria):
    from parallax.models import InternalDataset, Question

    (tmp_path / "deg.csv").write_text(
        "gene,log2fc,padj\nAlphaitis,2.5,0.001 significant improvement\n"
    )
    q = Question(
        title="t",
        prompt="p",
        criteria=criteria,
        seed_candidates=["Alphaitis"],
        internal_data=[InternalDataset(name="deg", path="deg.csv", description="RNA-seq DE")],
    )
    run = Run(
        project_id="p",
        question=q,
        config=RunConfig(sources=["internal"], depth_budget=0, monte_carlo_samples=100),
    )
    run = Engine(OfflineLLM(), {}, base_dir=tmp_path, max_workers=1).run(run)
    assert run.status is RunStatus.complete, run.error
    assert any(e.citation.source == "internal" for e in run.evidence)
