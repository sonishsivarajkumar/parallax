"""Structured-output schemas the reasoning engine asks the LLM to fill.

They are deliberately flat and simple (strings, numbers, enums, lists) so they are
valid JSON-Schema for constrained decoding on every provider.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class ProposedCandidate(BaseModel):
    name: str
    description: str
    rationale: str


class CandidateProposals(BaseModel):
    candidates: list[ProposedCandidate]


class PlannedQuery(BaseModel):
    query: str = Field(description="Keyword query suitable for a literature / registry search")
    source: str = Field(description="One of the available source names")
    criterion_id: str = Field(description="Criterion this query is meant to inform")
    purpose: str


class QueryPlan(BaseModel):
    queries: list[PlannedQuery]


class ExtractedEvidence(BaseModel):
    doc_index: int = Field(description="Index of the document in the provided list")
    claim: str = Field(description="One-sentence claim the document makes about the candidate")
    stance: Literal["supports", "conflicts", "neutral"] = Field(
        description="Does this make the candidate a better (supports) or worse (conflicts) option?"
    )
    strength: float = Field(description="0-1: how much this should move belief")
    criterion_ids: list[str]


class Extraction(BaseModel):
    items: list[ExtractedEvidence]


class ScoredCriterion(BaseModel):
    criterion_id: str
    estimate: float = Field(description="0-10 on the criterion's own scale")
    low: float = Field(description="Lower bound of a plausible range, 0-10")
    high: float = Field(description="Upper bound of a plausible range, 0-10")
    rationale: str
    evidence_ids: list[str]


class ScoreSheet(BaseModel):
    scores: list[ScoredCriterion]
    summary: str
    risks: list[str]
    next_experiments: list[str]


class Challenge(BaseModel):
    counterarguments: list[str]
    queries: list[str] = Field(description="Searches likely to surface disconfirming evidence")
