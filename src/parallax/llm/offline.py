"""Offline, deterministic "LLM".

It does no language modelling: it answers each engine task with transparent heuristics
(keyword stance lexicons, evidence-balance scoring). That makes the whole pipeline
runnable with zero credentials - useful for CI, air-gapped evaluation, demos and as a
baseline to measure what a real model adds.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from parallax.engine import schemas as S
from parallax.engine.scoring import evidence_score
from parallax.llm.base import LLMError, T
from parallax.models import Candidate, Criterion, Document, Evidence, Question

NEGATIVE = (
    "fail",
    "failed",
    "failure",
    "terminated",
    "withdrawn",
    "discontinued",
    "toxicity",
    "toxic",
    "adverse",
    "hepatotox",
    "cardiotox",
    "no significant",
    "not significant",
    "did not",
    "lack of efficacy",
    "safety concern",
    "contraindicat",
    "resistance",
    "suspended",
    "black box",
    "death",
)
POSITIVE = (
    "efficacy",
    "effective",
    "significant improvement",
    "significantly improved",
    "improved",
    "approved",
    "promising",
    "reduced",
    "rescued",
    "ameliorat",
    "benefit",
    "associated with",
    "validated",
    "well tolerated",
    "favorable",
    "protective",
    "potent",
)


def _tokens(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9\-]+", text.lower()) if len(t) > 2}


class OfflineLLM:
    name = "offline-heuristic"

    def generate(
        self,
        task: str,
        system: str,
        prompt: str,
        schema: type[T],
        context: dict[str, Any] | None = None,
    ) -> T:
        ctx = context or {}
        handler = getattr(self, f"_task_{task}", None)
        if handler is None:
            raise LLMError(f"offline provider cannot handle task {task!r}")
        result = handler(**ctx)
        if not isinstance(result, schema):
            raise LLMError(f"offline handler for {task!r} returned {type(result).__name__}")
        return result

    # -- tasks ---------------------------------------------------------------------

    def _task_expand(
        self, question: Question, existing: list[str], **_: Any
    ) -> S.CandidateProposals:
        # Without a model we cannot invent candidates; the orchestrator already adds
        # seeds, prior hypotheses and connector-generated candidates.
        return S.CandidateProposals(candidates=[])

    def _task_plan_queries(
        self,
        question: Question,
        candidate: Candidate,
        criteria: list[Criterion],
        sources: list[str],
        round_index: int = 0,
        **_: Any,
    ) -> S.QueryPlan:
        queries: list[S.PlannedQuery] = []
        for i, crit in enumerate(criteria):
            hints = crit.search_hints or [crit.name]
            hint = hints[round_index % len(hints)]
            src = sources[(i + round_index) % len(sources)] if sources else "europepmc"
            queries.append(
                S.PlannedQuery(
                    query=f"{question.focus} {candidate.name} {hint}".strip(),
                    source=src,
                    criterion_id=crit.id,
                    purpose=f"Inform '{crit.name}' for {candidate.name}",
                )
            )
        return S.QueryPlan(queries=queries)

    def _task_extract(
        self,
        candidate: Candidate,
        documents: list[Document],
        criteria: list[Criterion],
        target_criterion: str | None = None,
        **_: Any,
    ) -> S.Extraction:
        cand_tokens = _tokens(candidate.name)
        items: list[S.ExtractedEvidence] = []
        for idx, doc in enumerate(documents):
            text = f"{doc.title}. {doc.text}".lower()
            overlap = len(cand_tokens & _tokens(text)) / max(len(cand_tokens), 1)
            if overlap == 0:
                continue
            neg = sum(text.count(w) for w in NEGATIVE)
            pos = sum(text.count(w) for w in POSITIVE)
            stance: Literal["supports", "conflicts", "neutral"]
            if pos > neg:
                stance = "supports"
            elif neg > pos:
                stance = "conflicts"
            else:
                stance = "neutral"
            strength = round(min(1.0, 0.25 + 0.5 * overlap + 0.08 * abs(pos - neg)), 2)
            crit_ids = [target_criterion] if target_criterion else []
            for crit in criteria:
                if crit.id not in crit_ids and any(h.lower() in text for h in crit.search_hints):
                    crit_ids.append(crit.id)
            first_sentence = re.split(r"(?<=[.!?])\s", doc.text.strip() or doc.title)[0][:280]
            items.append(
                S.ExtractedEvidence(
                    doc_index=idx,
                    claim=f"{doc.title}: {first_sentence}"[:320] if doc.text else doc.title,
                    stance=stance,
                    strength=strength,
                    criterion_ids=crit_ids,
                )
            )
        return S.Extraction(items=items)

    def _task_score(
        self, question: Question, candidate: Candidate, evidence: list[Evidence], **_: Any
    ) -> S.ScoreSheet:
        scores = []
        for crit in question.criteria:
            cs = evidence_score(crit, evidence)
            scores.append(
                S.ScoredCriterion(
                    criterion_id=crit.id,
                    estimate=cs.estimate,
                    low=cs.low,
                    high=cs.high,
                    rationale=cs.rationale,
                    evidence_ids=cs.evidence_ids,
                )
            )
        conflicts = [e for e in evidence if e.stance.value == "conflicts"]
        return S.ScoreSheet(
            scores=scores,
            summary=(
                f"{candidate.name}: {len(evidence)} evidence items "
                f"({len(conflicts)} conflicting) across {len(question.criteria)} criteria."
            ),
            risks=[e.claim for e in sorted(conflicts, key=lambda e: -e.strength)[:3]],
            next_experiments=[],
        )

    def _task_challenge(self, candidate: Candidate, **_: Any) -> S.Challenge:
        return S.Challenge(
            counterarguments=[
                f"Has {candidate.name} already failed in the clinic or shown toxicity?"
            ],
            queries=[
                f"{candidate.name} adverse events",
                f"{candidate.name} trial terminated",
                f"{candidate.name} toxicity",
            ],
        )
