"""Model Context Protocol server: lets agents (Claude Desktop, Claude Code, ...) read and
work with a Parallax workspace.

    parallax mcp --db parallax.db               # stdio transport
    parallax mcp --db parallax.db --read-only   # no notes, no what-if versions, no runs

Tools are thin wrappers over the store, so an agent sees exactly what the web
workspace shows, including citations and uncertainty.
"""

from __future__ import annotations

from typing import Any

import yaml

from parallax.engine.orchestrator import Engine
from parallax.engine.whatif import as_new_version, diff_rankings, rerank
from parallax.llm import get_llm
from parallax.models import Note, Run, RunConfig, RunStatus
from parallax.playbooks import list_playbooks, question_from_dict
from parallax.report import to_markdown
from parallax.sources import build_sources
from parallax.store import Store

INSTRUCTIONS = """Parallax workspace: ranked, evidence-linked answers to R&D decision questions.
Every candidate has per-criterion scores with ranges, P(shortlist), and cited supporting and
conflicting evidence. Prefer citing evidence identifiers (PMID, NCT, ...) when you report
findings, and surface uncertainty rather than hiding it."""


def build_server(store: Store, read_only: bool = False, llm: str | None = None) -> Any:
    from mcp.server.mcpserver import MCPServer
    from mcp.types import ToolAnnotations

    server = MCPServer("parallax", instructions=INSTRUCTIONS)
    ro = ToolAnnotations(read_only_hint=True, open_world_hint=False)

    def _run(run_id: str) -> Run:
        run = store.get_run(run_id)
        if run is None:
            raise ValueError(f"no run {run_id}")
        return run

    def _cand(run: Run, ref: str) -> Any:
        for c in run.candidates:
            if c.id == ref or c.name.casefold() == ref.casefold():
                return c
        raise ValueError(f"no candidate {ref!r} in run {run.id}")

    @server.tool(annotations=ro)
    def list_projects() -> list[dict[str, Any]]:
        """List projects in the workspace with run counts."""
        return store.list_projects()

    @server.tool(annotations=ro)
    def list_runs(project_id: str) -> list[dict[str, Any]]:
        """List the versions (runs) of a project, newest first."""
        return store.list_runs(project_id)

    @server.tool(annotations=ro)
    def get_ranking(run_id: str, top: int = 10) -> dict[str, Any]:
        """Ranked candidates for a run: score range, P(shortlist), rank interval, decision."""
        run = _run(run_id)
        return {
            "question": run.question.title,
            "illustrative": run.illustrative,
            "criteria": [
                {
                    "id": c.id,
                    "name": c.name,
                    "weight": c.weight,
                    "higher_is_worse": c.higher_is_worse,
                }
                for c in run.question.criteria
            ],
            "ranking": [
                {
                    "rank": r.rank,
                    "candidate": run.candidate(r.candidate_id).name,
                    "score": r.score,
                    "score_range": [r.score_low, r.score_high],
                    "p_shortlist": r.p_top_k,
                    "rank_interval": [r.rank_low, r.rank_high],
                    "decision": r.decision,
                    "most_uncertain_criterion": r.most_uncertain_criterion,
                }
                for r in run.ranking[:top]
            ],
        }

    @server.tool(annotations=ro)
    def get_candidate(run_id: str, candidate: str, max_evidence: int = 15) -> dict[str, Any]:
        """Scores, rationale, risks and the strongest cited evidence for one candidate (by name or id)."""
        run = _run(run_id)
        c = _cand(run, candidate)
        ev = sorted(run.evidence_for(c.id), key=lambda e: -e.strength)[:max_evidence]
        return {
            "name": c.name,
            "summary": c.summary,
            "scores": {k: v.model_dump() for k, v in c.scores.items()},
            "risks": c.risks,
            "next_experiments": c.next_experiments,
            "evidence": [
                {
                    "claim": e.claim,
                    "stance": e.stance.value,
                    "strength": e.strength,
                    "criteria": e.criterion_ids,
                    "citation": e.citation.model_dump(),
                }
                for e in ev
            ],
        }

    @server.tool(annotations=ro)
    def get_memo(run_id: str) -> str:
        """The run's Markdown decision memo."""
        return to_markdown(_run(run_id))

    @server.tool(annotations=ro)
    def search_knowledge(query: str, limit: int = 20) -> list[dict[str, Any]]:
        """Search entities in the cross-run knowledge base (evidence accumulated across all questions)."""
        return [e.model_dump() for e in store.kb_entities(query, limit)]

    @server.tool(annotations=ro)
    def knowledge_evidence(entity: str, limit: int = 30) -> list[dict[str, Any]]:
        """All cited evidence the workspace has accumulated about one entity."""
        keep = (
            "claim",
            "stance",
            "strength",
            "source",
            "identifier",
            "title",
            "url",
            "year",
            "run_id",
            "illustrative",
        )
        return [{k: r[k] for k in keep} for r in store.kb_evidence(entity, limit)]

    @server.tool(annotations=ro)
    def what_if(
        run_id: str, weights: dict[str, float], shortlist_size: int | None = None
    ) -> list[dict[str, Any]]:
        """Re-rank a run under different criterion weights (no new searches). Returns rank changes."""
        run = _run(run_id)
        _, ranking = rerank(run, weights, shortlist_size)
        rows = diff_rankings(run.ranking, ranking)
        for row in rows:
            row["candidate"] = run.candidate(row.pop("candidate_id")).name
        return rows

    @server.tool(name="list_playbooks", annotations=ro)
    def list_playbooks_tool() -> dict[str, Any]:
        """Built-in decision playbooks and their criteria."""
        return {
            k: {"title": v["title"], "criteria": [c["id"] for c in v["criteria"]]}
            for k, v in list_playbooks().items()
        }

    if read_only:
        return server

    @server.tool()
    def add_note(
        run_id: str,
        body: str,
        candidate: str | None = None,
        criterion_id: str | None = None,
        author: str = "agent",
    ) -> dict[str, Any]:
        """Attach a note (or challenge) to a run, optionally on a candidate and criterion."""
        run = _run(run_id)
        cid = _cand(run, candidate).id if candidate else None
        note = Note(
            run_id=run_id, candidate_id=cid, criterion_id=criterion_id, author=author, body=body
        )
        return store.add_note(note).model_dump(mode="json")

    @server.tool()
    def save_what_if(run_id: str, weights: dict[str, float]) -> dict[str, Any]:
        """Save a re-weighted ranking as a new version of the project."""
        run = _run(run_id)
        new = as_new_version(run, weights, store.next_version(run.project_id))
        store.save_run(new)
        return {"id": new.id, "version": new.version}

    @server.tool()
    def run_question(question_yaml: str, project: str | None = None) -> dict[str, Any]:
        """Run a question (YAML, same format as `parallax init`) end to end and store it."""
        raw = yaml.safe_load(question_yaml)
        question = question_from_dict(raw)
        config = RunConfig(**(raw.get("run") or {}))
        proj = store.get_or_create_project(project or question.title)
        run = Run(
            project_id=proj.id,
            version=store.next_version(proj.id),
            question=question,
            config=config,
        )
        Engine(get_llm(llm), build_sources(config.sources, store)).run(run)
        store.save_run(run)
        if run.status is not RunStatus.complete:
            raise ValueError(run.error)
        return {
            "run_id": run.id,
            "version": run.version,
            "top": [run.candidate(r.candidate_id).name for r in run.ranking[:5]],
        }

    return server
