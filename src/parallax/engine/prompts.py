"""Prompt templates. Kept in one place so they can be reviewed, versioned and evaluated."""

from __future__ import annotations

import json
from collections.abc import Sequence

from parallax.models import Candidate, Criterion, Document, Evidence, Question

SYSTEM = """\
You are a rigorous scientific analyst supporting a biopharma R&D team on a high-stakes \
decision. Your job is to surface overlooked opportunities and unrecognised risks.

Principles:
- Ground every claim in the documents provided; never invent citations, numbers or trial ids.
- Treat disconfirming evidence as at least as important as confirming evidence.
- Make uncertainty explicit. Wide ranges are correct when evidence is thin or conflicting.
- Respect the team's criteria, constraints and definitions exactly as written.
- Prefer specific, testable statements over general ones."""


def _criteria_block(criteria: Sequence[Criterion]) -> str:
    lines = []
    for c in criteria:
        direction = "higher = worse" if c.higher_is_worse else "higher = better"
        levels = " < ".join(c.levels)
        lines.append(
            f"- {c.id}: {c.name} ({direction}; levels {levels}; weight {c.weight}). {c.description}"
        )
    return "\n".join(lines)


def frame(question: Question) -> str:
    parts = [f"# Decision question\n{question.title}\n\n{question.prompt}"]
    if question.focus:
        parts.append(f"## Focus (fixed across all candidates)\n{question.focus}")
    if question.context:
        parts.append(f"## Context\n{question.context}")
    parts.append(f"## Decision criteria (scored 0-10)\n{_criteria_block(question.criteria)}")
    if question.constraints:
        parts.append("## Known constraints\n" + "\n".join(f"- {c}" for c in question.constraints))
    if question.prior_hypotheses:
        parts.append(
            "## Team's prior hypotheses\n" + "\n".join(f"- {h}" for h in question.prior_hypotheses)
        )
    return "\n\n".join(parts)


def expand(question: Question, existing: Sequence[str], n: int) -> str:
    return f"""{frame(question)}

## Task
Propose up to {n} additional candidates for this decision that are NOT already in the list \
below. Deliberately include non-obvious options a domain expert might overlook - adjacent \
indications, alternative mechanisms, repositioning opportunities - alongside strong \
conventional ones. Each needs a one-line description and the scientific rationale for \
considering it.

Already under consideration:
{json.dumps(list(existing))}"""


def plan_queries(
    question: Question,
    candidate: Candidate,
    criteria: Sequence[Criterion],
    sources: dict[str, str],
    round_index: int,
) -> str:
    src = "\n".join(f"- {k}: {v}" for k, v in sources.items())
    depth_note = (
        "This is the first, broad pass."
        if round_index == 0
        else f"This is deeper investigation round {round_index}; target the open uncertainties."
    )
    return f"""{frame(question)}

## Candidate
{candidate.name}: {candidate.description}

## Available sources
{src}

## Task
{depth_note} Write one or two precise search queries per criterion below that would most \
reduce uncertainty about this candidate. Include at least one query designed to find \
disconfirming evidence. Use plain keyword syntax.

Criteria to inform:
{_criteria_block(criteria)}"""


def extract(question: Question, candidate: Candidate, documents: Sequence[Document]) -> str:
    docs = "\n\n".join(
        f"[{i}] ({d.source} {d.identifier}{', ' + str(d.year) if d.year else ''}) {d.title}\n{d.text[:1800]}"
        for i, d in enumerate(documents)
    )
    crit_ids = ", ".join(c.id for c in question.criteria)
    return f"""{frame(question)}

## Candidate
{candidate.name}: {candidate.description}

## Documents
{docs}

## Task
For each document that says something material about this candidate, extract one claim. \
Stance is relative to the candidate being a GOOD option for this decision: "supports" makes it \
more attractive, "conflicts" less attractive (including safety findings, failed trials, \
crowded competition). Tag the criterion ids it informs ({crit_ids}). Strength reflects \
evidence quality and directness (human genetics / RCT > animal model > in vitro > opinion). \
Skip irrelevant documents entirely."""


def score(question: Question, candidate: Candidate, evidence: Sequence[Evidence]) -> str:
    ev = (
        "\n".join(
            f"- {e.id} [{e.stance.value}, strength {e.strength:.2f}, criteria {','.join(e.criterion_ids) or 'any'}] "
            f"{e.claim} ({e.citation.source} {e.citation.identifier})"
            for e in evidence
        )
        or "(no evidence found)"
    )
    return f"""{frame(question)}

## Candidate
{candidate.name}: {candidate.description}

## Evidence collected
{ev}

## Task
Score the candidate on every criterion (0-10 on that criterion's own scale; for "higher = \
worse" criteria a high score means a bigger problem). Give a plausible low-high range that \
honestly reflects evidence strength and conflict - narrow only when evidence is strong and \
consistent. Cite the evidence ids behind each score. Then summarise the case, list key \
risks, and propose concrete experiments or analyses that would most reduce uncertainty."""


def challenge(question: Question, candidate: Candidate, evidence: Sequence[Evidence]) -> str:
    ev = "\n".join(f"- [{e.stance.value}] {e.claim}" for e in evidence[:40])
    return f"""{frame(question)}

## Candidate currently ranked near the top
{candidate.name}: {candidate.description}
Summary so far: {candidate.summary}

Evidence so far:
{ev}

## Task
Act as a sceptical reviewer. What are the strongest reasons this candidate could be a \
mistake? Think about failed precedents, safety liabilities, translational gaps, competitive \
threats and selection bias in the evidence above. Then write search queries that would find \
disconfirming evidence if it exists."""
