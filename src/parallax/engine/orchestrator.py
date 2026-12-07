"""The reasoning loop.

    frame -> expand -> breadth pass -> score -> [prune dominated]
          -> depth allocation (uncertainty-directed) -> challenge top-k -> rank

*Breadth* gives every candidate one round of evidence on every criterion. *Depth* is a
budget of extra rounds spent where it most changes the decision: the engine repeatedly
picks the live candidate with the highest optimistic utility (point estimate +
``exploration_weight`` x uncertainty, a UCB rule) and investigates its widest-ranged,
highest-weight criteria. Candidates whose *best case* is below the shortlist's *worst
case* are pruned with a recorded reason. The top candidates are then red-teamed by a
sceptical reviewer pass that hunts specifically for disconfirming evidence.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path
from threading import Lock
from typing import Any

from parallax.engine import prompts
from parallax.engine import schemas as S
from parallax.engine.scoring import (
    evidence_score,
    rank_with_uncertainty,
    uncertainty,
    utility,
)
from parallax.llm.base import LLM, LLMError
from parallax.models import (
    Candidate,
    Criterion,
    CriterionScore,
    Document,
    Evidence,
    Run,
    RunStatus,
    Stance,
    StepKind,
    TraceStep,
    utcnow,
)
from parallax.sources import InternalData, OpenTargets, Source, TargetProfile

log = logging.getLogger(__name__)
EventFn = Callable[[str], None]
LOCAL_SOURCES = ("internal", "knowledge")


class Engine:
    def __init__(
        self,
        llm: LLM,
        sources: dict[str, Source],
        on_event: EventFn | None = None,
        max_workers: int = 8,
        base_dir: Path | None = None,
    ) -> None:
        self.llm = llm
        self.sources = dict(sources)
        self.on_event = on_event or (lambda msg: log.info(msg))
        self.max_workers = max_workers
        self.base_dir = base_dir
        self._lock = Lock()
        self._seen: dict[str, set[tuple[str, str]]] = {}
        self._expand_step: dict[str, str] = {}

    # ------------------------------------------------------------------ public API
    def run(self, run: Run) -> Run:
        run.status = RunStatus.running
        run.llm = self.llm.name
        try:
            self._run(run)
            run.status = RunStatus.complete
        except Exception as exc:
            log.exception("run failed")
            run.status = RunStatus.failed
            run.error = f"{type(exc).__name__}: {exc}"
        run.finished_at = utcnow()
        return run

    # ------------------------------------------------------------------ pipeline
    def _run(self, run: Run) -> None:
        q, cfg = run.question, run.config
        if q.internal_data and "internal" not in self.sources:
            self.sources["internal"] = InternalData(q.internal_data, base_dir=self.base_dir)
        if not self.sources:
            raise ValueError("no evidence sources configured")

        root = self._step(run, StepKind.frame, f"Frame: {q.title}", prompts.frame(q))
        self._expand(run, root.id)
        self.on_event(f"expanded to {len(run.candidates)} candidates")

        # breadth: every candidate, every criterion
        for r in range(cfg.breadth_rounds):
            self._parallel(run, run.candidates, partial(self._breadth, run, round_index=r))
        self._parallel(run, run.candidates, lambda c: self._score(run, c))
        self.on_event("breadth pass complete")

        # depth: spend the budget where it most changes the decision
        max_depth = cfg.breadth_rounds + max(2, cfg.depth_budget // max(len(run.candidates), 1) + 2)
        for i in range(cfg.depth_budget):
            self._prune_dominated(run)
            live = [c for c in run.candidates if not c.pruned and c.depth < max_depth]
            if not live:
                break
            if cfg.allocation == "round_robin":  # baseline: spread the budget evenly
                target = min(live, key=lambda c: c.depth)
            else:  # optimistic utility (UCB); repeated depth has diminishing returns
                target = self._ucb_pick(live, q, cfg)
            crits = sorted(
                q.criteria,
                key=lambda k: (
                    -k.weight * (target.scores[k.id].width if k.id in target.scores else 10)
                ),
            )[:2]
            self.on_event(
                f"depth {i + 1}/{cfg.depth_budget}: {target.name} on {', '.join(c.name for c in crits)}"
            )
            found = self._investigate(run, target, crits, target.depth)
            if found == 0:
                target.depth = max_depth  # searches are exhausted; stop spending budget here
                self._step(
                    run,
                    StepKind.note,
                    f"Search exhausted for {target.name}",
                    "Latest round found no new evidence.",
                    parent=self._expand_step.get(target.id),
                    candidate_id=target.id,
                )
            self._score(run, target)

        # challenge: red-team the current leaders
        leaders = sorted(
            (c for c in run.candidates if not c.pruned), key=lambda c: -utility(q, c.scores)
        )[: cfg.challenge_top_k]
        self._parallel(run, leaders, lambda c: self._challenge(run, c))

        run.ranking = rank_with_uncertainty(
            q, run.candidates, cfg.shortlist_size, cfg.monte_carlo_samples, cfg.seed
        )
        top = ", ".join(
            run.candidate(r.candidate_id).name for r in run.ranking[: cfg.shortlist_size]
        )
        self._step(
            run,
            StepKind.rank,
            "Rank under uncertainty",
            f"{cfg.monte_carlo_samples} Monte-Carlo samples over score ranges. Shortlist: {top}",
            parent=root.id,
        )

    @staticmethod
    def _ucb_pick(live: list[Candidate], q: Any, cfg: Any) -> Candidate:
        return max(
            live,
            key=lambda c: (
                utility(q, c.scores)
                + cfg.exploration_weight
                * uncertainty(q, c.scores)
                / 2
                / (1 + 0.5 * (c.depth - cfg.breadth_rounds))
            ),
        )

    # ------------------------------------------------------------------ stages
    def _breadth(self, run: Run, cand: Candidate, round_index: int) -> None:
        self._investigate(run, cand, run.question.criteria, round_index)

    def _expand(self, run: Run, parent: str) -> None:
        q = run.question
        names: dict[str, Candidate] = {}

        def add(name: str, desc: str, origin: str) -> None:
            key = name.strip().casefold()
            if not key or key in names or len(names) >= q.max_candidates:
                return
            cand = Candidate(name=name.strip(), description=desc, origin=origin)
            names[key] = cand
            run.candidates.append(cand)
            step = self._step(
                run,
                StepKind.expand,
                f"Candidate: {cand.name}",
                f"origin={origin}. {desc}",
                parent=parent,
                candidate_id=cand.id,
            )
            self._expand_step[cand.id] = step.id

        for s in q.seed_candidates:
            add(s, "", "seed")
        for h in q.prior_hypotheses:
            add(h, "Team prior hypothesis", "prior_hypothesis")
        for gen in q.generators:
            for item in self._generate(gen.kind, gen.query, gen.limit):
                add(item["name"], item.get("description", ""), f"{gen.kind}({gen.query})")

        room = q.max_candidates - len(names)
        if room > 0:
            try:
                proposals = self.llm.generate(
                    "expand",
                    prompts.SYSTEM,
                    prompts.expand(q, [c.name for c in run.candidates], room),
                    S.CandidateProposals,
                    context={"question": q, "existing": [c.name for c in run.candidates]},
                )
                for p in proposals.candidates:
                    add(p.name, f"{p.description} Rationale: {p.rationale}", "generated")
            except LLMError as exc:
                self._step(run, StepKind.note, "Expansion skipped", str(exc), parent=parent)
        if not run.candidates:
            raise ValueError(
                "no candidates: add seed_candidates, prior_hypotheses or generators, or use an LLM provider"
            )

    def _generate(self, kind: str, query: str, limit: int) -> list[dict[str, Any]]:
        src = self.sources.get("opentargets")
        ot = src if isinstance(src, OpenTargets) else OpenTargets()
        if kind == "opentargets.diseases_for_target":
            return ot.diseases_for_target(query, limit)
        if kind == "opentargets.targets_for_disease":
            return ot.targets_for_disease(query, limit)
        if kind == "opentargets.drugs_for_target":
            return TargetProfile().drugs_for_target(query, limit)
        raise ValueError(f"unknown candidate generator {kind!r}")

    def _investigate(
        self, run: Run, cand: Candidate, criteria: list[Criterion], round_index: int
    ) -> int:
        """One round of planned searches for a candidate. Returns the number of new evidence items."""
        q = run.question
        parent = self._expand_step.get(cand.id)
        try:
            plan = self.llm.generate(
                "plan_queries",
                prompts.SYSTEM,
                prompts.plan_queries(
                    q,
                    cand,
                    criteria,
                    {k: v.description for k, v in self.sources.items()},
                    round_index,
                ),
                S.QueryPlan,
                context={
                    "question": q,
                    "candidate": cand,
                    "criteria": criteria,
                    "sources": list(self.sources),
                    "round_index": round_index,
                },
            )
        except LLMError as exc:
            self._step(
                run,
                StepKind.note,
                f"Query planning failed for {cand.name}",
                str(exc),
                parent=parent,
                candidate_id=cand.id,
            )
            return 0
        found = 0
        for pq in plan.queries:
            found += len(
                self._search_and_extract(
                    run, cand, pq.query, pq.source, pq.criterion_id, parent, StepKind.search
                )
            )
        # Local sources (the team's own data, the workspace's prior knowledge) are cheap and
        # private, so they are always consulted, whatever the planner chose.
        planned = {pq.source for pq in plan.queries}
        for name in LOCAL_SOURCES:
            if name in self.sources and name not in planned:
                query = f"{q.focus} {cand.name}".strip()
                found += len(
                    self._search_and_extract(run, cand, query, name, None, parent, StepKind.search)
                )
        cand.depth += 1
        return found

    def _search_and_extract(
        self,
        run: Run,
        cand: Candidate,
        query: str,
        source_name: str,
        criterion_id: str | None,
        parent: str | None,
        kind: StepKind,
    ) -> list[Evidence]:
        q, cfg = run.question, run.config
        source = self.sources.get(source_name) or next(iter(self.sources.values()))
        try:
            docs = source.search(query, cfg.docs_per_query)
        except Exception as exc:
            self._step(
                run,
                StepKind.note,
                f"{source.name} failed: {query}",
                str(exc),
                parent=parent,
                candidate_id=cand.id,
            )
            return []
        seen = self._seen.setdefault(cand.id, set())
        fresh: list[Document] = []
        for d in docs:
            key = (d.source, d.identifier)
            if key not in seen:
                seen.add(key)
                fresh.append(d)
        step = self._step(
            run,
            kind,
            f"{source.name}: {query}",
            f"{len(docs)} results, {len(fresh)} new"
            + (f"; informs {criterion_id}" if criterion_id else ""),
            parent=parent,
            candidate_id=cand.id,
        )
        if not fresh:
            return []
        try:
            ex = self.llm.generate(
                "extract",
                prompts.SYSTEM,
                prompts.extract(q, cand, fresh),
                S.Extraction,
                context={
                    "candidate": cand,
                    "documents": fresh,
                    "criteria": q.criteria,
                    "target_criterion": criterion_id,
                },
            )
        except LLMError as exc:
            step.detail += f"; extraction failed: {exc}"
            return []
        valid_crits = {c.id for c in q.criteria}
        new: list[Evidence] = []
        for item in ex.items:
            if not 0 <= item.doc_index < len(fresh):
                continue  # never accept evidence pointing at a document we did not show
            doc = fresh[item.doc_index]
            ev = Evidence(
                candidate_id=cand.id,
                claim=item.claim,
                stance=Stance(item.stance),
                strength=min(max(item.strength, 0.0), 1.0),
                criterion_ids=[c for c in item.criterion_ids if c in valid_crits],
                citation=doc.citation(),
                snippet=doc.text[:600],
                trace_step_id=step.id,
            )
            new.append(ev)
        with self._lock:
            run.evidence.extend(new)
            step.evidence_ids = [e.id for e in new]
        return new

    def _score(self, run: Run, cand: Candidate) -> None:
        q = run.question
        evidence = run.evidence_for(cand.id)
        known = {e.id for e in evidence}
        try:
            sheet = self.llm.generate(
                "score",
                prompts.SYSTEM,
                prompts.score(q, cand, evidence),
                S.ScoreSheet,
                context={"question": q, "candidate": cand, "evidence": evidence},
            )
        except LLMError as exc:
            # fall back to the transparent evidence-balance score rather than lose the candidate
            cand.scores = {c.id: evidence_score(c, evidence) for c in q.criteria}
            self._step(
                run,
                StepKind.note,
                f"Scoring fallback for {cand.name}",
                str(exc),
                candidate_id=cand.id,
                parent=self._expand_step.get(cand.id),
            )
            return
        by_id = {s.criterion_id: s for s in sheet.scores}
        scores: dict[str, CriterionScore] = {}
        for crit in q.criteria:
            s = by_id.get(crit.id)
            if s is None:
                scores[crit.id] = evidence_score(crit, evidence)
                continue
            clamp = lambda v: min(max(float(v), 0.0), 10.0)  # noqa: E731
            cs = CriterionScore(
                criterion_id=crit.id,
                estimate=clamp(s.estimate),
                low=clamp(s.low),
                high=clamp(s.high),
                rationale=s.rationale,
                evidence_ids=[e for e in s.evidence_ids if e in known],
            )
            cs.label = crit.label_for(cs.estimate)
            scores[crit.id] = cs
        cand.scores = scores
        cand.summary = sheet.summary
        cand.risks = sheet.risks
        cand.next_experiments = sheet.next_experiments
        self._step(
            run,
            StepKind.score,
            f"Score {cand.name}",
            "; ".join(
                f"{k}={v.estimate:.1f} [{v.low:.1f}-{v.high:.1f}]" for k, v in scores.items()
            ),
            parent=self._expand_step.get(cand.id),
            candidate_id=cand.id,
            evidence_ids=sorted({e for s in scores.values() for e in s.evidence_ids}),
        )

    def _challenge(self, run: Run, cand: Candidate) -> None:
        q = run.question
        evidence = run.evidence_for(cand.id)
        try:
            ch = self.llm.generate(
                "challenge",
                prompts.SYSTEM,
                prompts.challenge(q, cand, evidence),
                S.Challenge,
                context={"question": q, "candidate": cand, "evidence": evidence},
            )
        except LLMError as exc:
            self._step(
                run,
                StepKind.note,
                f"Challenge failed for {cand.name}",
                str(exc),
                candidate_id=cand.id,
            )
            return
        step = self._step(
            run,
            StepKind.challenge,
            f"Red-team: {cand.name}",
            "\n".join(f"- {a}" for a in ch.counterarguments),
            parent=self._expand_step.get(cand.id),
            candidate_id=cand.id,
        )
        names = list(self.sources)
        for i, query in enumerate(ch.queries[:4]):
            self._search_and_extract(
                run, cand, query, names[i % len(names)], None, step.id, StepKind.search
            )
        self._score(run, cand)

    def _prune_dominated(self, run: Run) -> None:
        q, k = run.question, run.config.shortlist_size
        live = [c for c in run.candidates if not c.pruned and c.scores]
        if len(live) <= k:
            return
        lows = sorted((utility(q, c.scores, "low") for c in live), reverse=True)
        bar = lows[k - 1]
        for c in live:
            best = utility(q, c.scores, "high")
            if best < bar:
                c.pruned = True
                c.pruned_reason = f"best case {best:.2f} below shortlist worst case {bar:.2f}"
                self._step(
                    run,
                    StepKind.note,
                    f"Set aside {c.name}",
                    c.pruned_reason,
                    candidate_id=c.id,
                    parent=self._expand_step.get(c.id),
                )

    # ------------------------------------------------------------------ helpers
    def _parallel(self, run: Run, items: list[Candidate], fn: Callable[[Candidate], Any]) -> None:
        if self.max_workers <= 1 or len(items) <= 1:
            for c in items:
                fn(c)
            return
        with ThreadPoolExecutor(max_workers=self.max_workers) as pool:
            list(pool.map(fn, items))

    def _step(
        self,
        run: Run,
        kind: StepKind,
        title: str,
        detail: str = "",
        parent: str | None = None,
        candidate_id: str | None = None,
        evidence_ids: list[str] | None = None,
    ) -> TraceStep:
        step = TraceStep(
            kind=kind,
            title=title,
            detail=detail,
            parent_id=parent,
            candidate_id=candidate_id,
            evidence_ids=evidence_ids or [],
        )
        with self._lock:
            run.trace.append(step)
        return step
