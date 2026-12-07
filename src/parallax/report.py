"""Exports: Markdown decision memo and version-to-version comparison."""

from __future__ import annotations

from typing import Any

from parallax.models import Run


def compare_runs(old: Run, new: Run) -> list[dict[str, Any]]:
    """Rank movement per candidate (matched by name) between two versions."""

    def by_name(run: Run) -> dict[str, tuple[int, float]]:
        return {
            run.candidate(r.candidate_id).name.casefold(): (r.rank, r.score) for r in run.ranking
        }

    a, b = by_name(old), by_name(new)
    names = {c.name.casefold(): c.name for c in [*old.candidates, *new.candidates]}
    rows = []
    for key, display in names.items():
        ra, rb = a.get(key), b.get(key)
        rows.append(
            {
                "candidate": display,
                "old_rank": ra[0] if ra else None,
                "new_rank": rb[0] if rb else None,
                "old_score": ra[1] if ra else None,
                "new_score": rb[1] if rb else None,
                "change": (
                    "new"
                    if ra is None and rb
                    else "dropped"
                    if rb is None and ra
                    else (ra[0] - rb[0])
                    if ra and rb
                    else None
                ),
            }
        )
    rows.sort(key=lambda r: (r["new_rank"] is None, r["new_rank"] or 0))
    return rows


def to_markdown(run: Run, top: int | None = None) -> str:
    q = run.question
    crit = {c.id: c for c in q.criteria}
    ev = {e.id: e for e in run.evidence}
    lines = [f"# {q.title}", ""]
    if run.illustrative:
        lines += ["> **Illustrative data** - synthetic example, not real findings.", ""]
    lines += [
        f"*Version {run.version} - {run.created_at:%Y-%m-%d} - engine: {run.llm} - "
        f"{len(run.candidates)} candidates, {len(run.evidence)} evidence items*",
        "",
        "## Question",
        q.prompt,
        "",
        "## Criteria",
        "| Criterion | Weight | Direction |",
        "|---|---|---|",
        *[
            f"| {c.name} | {c.weight:g} | {'lower is better' if c.higher_is_worse else 'higher is better'} |"
            for c in q.criteria
        ],
        "",
        "## Ranking",
        "| # | Candidate | Score (range) | P(shortlist) | Rank 90% interval | Decision |",
        "|---|---|---|---|---|---|",
    ]
    ranking = run.ranking[:top] if top else run.ranking
    for r in ranking:
        c = run.candidate(r.candidate_id)
        lines.append(
            f"| {r.rank} | {c.name} | {r.score:.1f} ({r.score_low:.1f}-{r.score_high:.1f}) | "
            f"{r.p_top_k:.0%} | {r.rank_low}-{r.rank_high} | {r.decision.replace('_', ' ')} |"
        )
    lines.append("")
    for r in ranking[: run.config.shortlist_size]:
        c = run.candidate(r.candidate_id)
        lines += [f"## {r.rank}. {c.name}", c.summary or c.description, ""]
        for cid, s in c.scores.items():
            name = crit[cid].name if cid in crit else cid
            lines.append(
                f"- **{name}: {s.label}** {s.estimate:.1f} ({s.low:.1f}-{s.high:.1f}) - {s.rationale}"
            )
            for eid in s.evidence_ids[:4]:
                e = ev.get(eid)
                if e:
                    mark = {"supports": "+", "conflicts": "-", "neutral": "~"}[e.stance.value]
                    link = (
                        f"[{e.citation.identifier or e.citation.source}]({e.citation.url})"
                        if e.citation.url
                        else e.citation.identifier
                    )
                    lines.append(f"  - ({mark}) {e.claim} {link}")
        if c.risks:
            lines += ["", "**Risks**", *[f"- {x}" for x in c.risks]]
        if c.next_experiments:
            lines += ["", "**Next experiments**", *[f"- {x}" for x in c.next_experiments]]
        if r.most_uncertain_criterion:
            name = crit[r.most_uncertain_criterion].name
            lines += ["", f"*Largest remaining uncertainty: {name}.*"]
        lines.append("")
    pruned = [c for c in run.candidates if c.pruned]
    if pruned:
        lines += [
            "## Set aside during search",
            *[f"- {c.name}: {c.pruned_reason}" for c in pruned],
            "",
        ]
    return "\n".join(lines)
