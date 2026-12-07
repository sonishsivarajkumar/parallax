"""Core domain model.

Everything Parallax produces is a plain, serialisable pydantic object so a run can be
stored, diffed between versions, rendered in the workspace and audited later.

The vocabulary:

* **Question** - what the team wants decided, framed with criteria, constraints,
  prior hypotheses and (optionally) internal data.
* **Candidate** - one option in the search space (an indication, a target, a compound,
  a strategy...).
* **Evidence** - a single, cited observation that supports or conflicts with a
  candidate on one or more criteria.
* **CriterionScore** - an estimate *with a range*, a rationale and the evidence ids
  that justify it.
* **TraceStep** - one node of the reasoning trace (frame, search, extract, score,
  challenge, rank). Steps form a tree via ``parent_id`` so every score can be walked
  back to the queries and sources that produced it.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# --------------------------------------------------------------------------- framing


class Criterion(BaseModel):
    """A dimension the team cares about. Scores live on a 0-10 scale."""

    id: str
    name: str
    description: str = ""
    weight: float = Field(default=1.0, ge=0)
    # Human-readable labels for score buckets, low -> high (e.g. Mild..Critical).
    levels: list[str] = Field(default_factory=lambda: ["Low", "Moderate", "High", "Very high"])
    # When True a *high* score is bad (e.g. safety liability). Ranking inverts it.
    higher_is_worse: bool = False
    # Extra search hints for connectors (e.g. "adverse events", "phase 3").
    search_hints: list[str] = Field(default_factory=list)

    def label_for(self, score: float) -> str:
        if not self.levels:
            return f"{score:.1f}"
        idx = min(int(score / 10.0 * len(self.levels)), len(self.levels) - 1)
        return self.levels[max(idx, 0)]


class InternalDataset(BaseModel):
    """A pointer to proprietary data the team brings. It never leaves the host."""

    name: str
    path: str
    kind: str = "table"  # table | deg (differential expression) | notes
    description: str = ""


class CandidateGenerator(BaseModel):
    """Enumerate candidates from a structured source instead of (or as well as) the LLM.

    ``kind`` is e.g. ``opentargets.diseases_for_target`` (query = gene symbol) or
    ``opentargets.targets_for_disease`` (query = disease name).
    """

    kind: str
    query: str
    limit: int = Field(default=30, ge=1, le=500)


class Question(BaseModel):
    id: str = Field(default_factory=lambda: new_id("q"))
    title: str
    prompt: str
    playbook: str = "custom"
    # The fixed entity the decision is about (asset, target, modality), e.g. "TREM2 agonist".
    # Heuristic query planning pairs it with each candidate.
    focus: str = ""
    context: str = ""
    criteria: list[Criterion]
    constraints: list[str] = Field(default_factory=list)
    prior_hypotheses: list[str] = Field(default_factory=list)
    seed_candidates: list[str] = Field(default_factory=list)
    generators: list[CandidateGenerator] = Field(default_factory=list)
    internal_data: list[InternalDataset] = Field(default_factory=list)
    max_candidates: int = Field(default=40, ge=1, le=1000)

    @field_validator("criteria")
    @classmethod
    def _unique_criteria(cls, v: list[Criterion]) -> list[Criterion]:
        ids = [c.id for c in v]
        if len(ids) != len(set(ids)):
            raise ValueError("criterion ids must be unique")
        if not v:
            raise ValueError("a question needs at least one criterion")
        return v

    def criterion(self, cid: str) -> Criterion:
        for c in self.criteria:
            if c.id == cid:
                return c
        raise KeyError(cid)


# -------------------------------------------------------------------------- evidence


class Stance(str, Enum):
    supports = "supports"
    conflicts = "conflicts"
    neutral = "neutral"


class Citation(BaseModel):
    source: str  # connector name, e.g. "pubmed", "clinicaltrials", "internal"
    identifier: str = ""  # PMID, NCT id, ENSG, CHEMBL id...
    title: str = ""
    url: str = ""
    year: int | None = None


class Document(BaseModel):
    """Raw retrieval result from a connector before it is turned into evidence."""

    source: str
    identifier: str
    title: str
    text: str = ""
    url: str = ""
    year: int | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    def citation(self) -> Citation:
        return Citation(
            source=self.source,
            identifier=self.identifier,
            title=self.title,
            url=self.url,
            year=self.year,
        )


class Evidence(BaseModel):
    id: str = Field(default_factory=lambda: new_id("ev"))
    candidate_id: str
    claim: str
    stance: Stance
    strength: float = Field(ge=0, le=1, description="How much this should move belief")
    criterion_ids: list[str] = Field(default_factory=list)
    citation: Citation
    snippet: str = ""
    trace_step_id: str | None = None


# ---------------------------------------------------------------------------- scores


class CriterionScore(BaseModel):
    criterion_id: str
    estimate: float = Field(ge=0, le=10)
    low: float = Field(ge=0, le=10)
    high: float = Field(ge=0, le=10)
    label: str = ""
    rationale: str = ""
    evidence_ids: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _ordered(self) -> CriterionScore:
        lo, hi = min(self.low, self.high), max(self.low, self.high)
        self.low, self.high = lo, hi
        self.estimate = min(max(self.estimate, lo), hi)
        return self

    @property
    def width(self) -> float:
        return self.high - self.low


class Candidate(BaseModel):
    id: str = Field(default_factory=lambda: new_id("cand"))
    name: str
    description: str = ""
    origin: str = "generated"  # generated | seed | prior_hypothesis
    scores: dict[str, CriterionScore] = Field(default_factory=dict)
    summary: str = ""
    risks: list[str] = Field(default_factory=list)
    next_experiments: list[str] = Field(default_factory=list)
    depth: int = 0  # how many investigation rounds this candidate received
    pruned: bool = False
    pruned_reason: str = ""


class RankedCandidate(BaseModel):
    candidate_id: str
    rank: int
    score: float  # weighted, direction-corrected, 0-10
    score_low: float
    score_high: float
    p_top_k: float  # probability of landing in the shortlist under score uncertainty
    rank_low: int
    rank_high: int
    decision: str  # pursue | validate | set_aside
    most_uncertain_criterion: str | None = None


# ----------------------------------------------------------------------------- trace


class StepKind(str, Enum):
    frame = "frame"
    expand = "expand"
    search = "search"
    extract = "extract"
    score = "score"
    challenge = "challenge"
    rank = "rank"
    note = "note"


class TraceStep(BaseModel):
    id: str = Field(default_factory=lambda: new_id("step"))
    parent_id: str | None = None
    kind: StepKind
    candidate_id: str | None = None
    title: str
    detail: str = ""
    evidence_ids: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utcnow)


# ------------------------------------------------------------------------------- run


class RunConfig(BaseModel):
    breadth_rounds: int = Field(default=1, ge=1)
    depth_budget: int = Field(
        default=20, ge=0, description="Extra investigation rounds allocated to promising candidates"
    )
    shortlist_size: int = Field(default=6, ge=1)
    docs_per_query: int = Field(default=5, ge=1, le=50)
    exploration_weight: float = Field(
        default=1.0, ge=0, description="UCB-style weight on uncertainty when allocating depth"
    )
    allocation: Literal["ucb", "round_robin"] = Field(
        default="ucb", description="How the depth budget is spent; round_robin is a baseline"
    )
    challenge_top_k: int = Field(default=3, ge=0)
    monte_carlo_samples: int = Field(default=2000, ge=100)
    seed: int = 7
    sources: list[str] = Field(
        default_factory=lambda: ["europepmc", "clinicaltrials", "opentargets"]
    )


class RunStatus(str, Enum):
    pending = "pending"
    running = "running"
    complete = "complete"
    failed = "failed"


class Run(BaseModel):
    id: str = Field(default_factory=lambda: new_id("run"))
    project_id: str
    version: int = 1
    status: RunStatus = RunStatus.pending
    question: Question
    config: RunConfig = Field(default_factory=RunConfig)
    candidates: list[Candidate] = Field(default_factory=list)
    evidence: list[Evidence] = Field(default_factory=list)
    trace: list[TraceStep] = Field(default_factory=list)
    ranking: list[RankedCandidate] = Field(default_factory=list)
    llm: str = ""
    illustrative: bool = False  # True for synthetic demo data
    error: str = ""
    created_at: datetime = Field(default_factory=utcnow)
    finished_at: datetime | None = None

    # convenience lookups -------------------------------------------------------
    def candidate(self, cid: str) -> Candidate:
        for c in self.candidates:
            if c.id == cid:
                return c
        raise KeyError(cid)

    def evidence_for(self, cid: str) -> list[Evidence]:
        return [e for e in self.evidence if e.candidate_id == cid]

    def trace_for(self, cid: str) -> list[TraceStep]:
        """Steps for a candidate plus their ancestors, so the trace is walkable."""
        by_id = {s.id: s for s in self.trace}
        keep: dict[str, TraceStep] = {}
        for s in self.trace:
            if s.candidate_id == cid:
                cur: TraceStep | None = s
                while cur is not None and cur.id not in keep:
                    keep[cur.id] = cur
                    cur = by_id.get(cur.parent_id) if cur.parent_id else None
        return sorted(keep.values(), key=lambda s: s.created_at)


class Project(BaseModel):
    id: str = Field(default_factory=lambda: new_id("proj"))
    name: str
    description: str = ""
    created_at: datetime = Field(default_factory=utcnow)


class Note(BaseModel):
    id: str = Field(default_factory=lambda: new_id("note"))
    run_id: str
    candidate_id: str | None = None
    criterion_id: str | None = None
    parent_id: str | None = None  # reply-to, for threaded discussion
    author: str = "anonymous"
    body: str
    created_at: datetime = Field(default_factory=utcnow)


class Role(str, Enum):
    viewer = "viewer"  # read everything
    editor = "editor"  # + notes, runs, what-if versions
    admin = "admin"  # + user management

    def allows(self, needed: Role) -> bool:
        order = [Role.viewer, Role.editor, Role.admin]
        return order.index(self) >= order.index(needed)


class User(BaseModel):
    id: str = Field(default_factory=lambda: new_id("user"))
    name: str
    role: Role = Role.viewer
    created_at: datetime = Field(default_factory=utcnow)


class KnowledgeEntity(BaseModel):
    key: str
    name: str
    evidence_count: int = 0
    supporting: int = 0
    conflicting: int = 0
    runs: int = 0
    projects: list[str] = Field(default_factory=list)
    last_seen: str = ""
