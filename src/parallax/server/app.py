"""HTTP API + the shared workspace UI.

    parallax serve --db parallax.db        # http://127.0.0.1:8765

The UI is a dependency-free static app shipped inside the wheel, so ``pip install``
is the whole deployment. Runs launched from the API execute in a background thread and
are persisted on completion.
"""

from __future__ import annotations

import threading
from importlib import resources
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from parallax import __version__
from parallax.engine.orchestrator import Engine
from parallax.llm import get_llm
from parallax.models import Note, Run, RunConfig, RunStatus
from parallax.playbooks import list_playbooks, question_from_dict
from parallax.report import compare_runs, to_markdown
from parallax.sources import available as available_sources
from parallax.sources import build_sources
from parallax.store import Store

STATIC = Path(str(resources.files("parallax.server") / "static"))


class NewProject(BaseModel):
    name: str
    description: str = ""


class NewRun(BaseModel):
    question: dict[str, Any]
    config: dict[str, Any] = Field(default_factory=dict)
    llm: str | None = None


class NewNote(BaseModel):
    body: str
    author: str = "anonymous"
    candidate_id: str | None = None
    criterion_id: str | None = None


def create_app(store: Store, default_llm: str | None = None, allow_runs: bool = True) -> FastAPI:
    app = FastAPI(title="Parallax", version=__version__)
    active: dict[str, Run] = {}

    def _run_or_404(run_id: str) -> Run:
        run = active.get(run_id) or store.get_run(run_id)
        if run is None:
            raise HTTPException(404, "run not found")
        return run

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {"ok": True, "version": __version__, "runs_enabled": allow_runs}

    @app.get("/api/playbooks")
    def playbooks() -> dict[str, Any]:
        return list_playbooks()

    @app.get("/api/sources")
    def sources() -> list[str]:
        return available_sources()

    @app.get("/api/projects")
    def projects() -> list[dict[str, Any]]:
        return store.list_projects()

    @app.post("/api/projects")
    def create_project(body: NewProject) -> dict[str, Any]:
        return store.create_project(body.name, body.description).model_dump(mode="json")

    @app.get("/api/projects/{project_id}/runs")
    def runs(project_id: str) -> list[dict[str, Any]]:
        if store.get_project(project_id) is None:
            raise HTTPException(404, "project not found")
        return store.list_runs(project_id)

    @app.post("/api/projects/{project_id}/runs", status_code=202)
    def launch(project_id: str, body: NewRun) -> dict[str, Any]:
        if not allow_runs:
            raise HTTPException(403, "launching runs is disabled on this server")
        if store.get_project(project_id) is None:
            raise HTTPException(404, "project not found")
        try:
            question = question_from_dict(body.question)
            config = RunConfig(**body.config)
            llm = get_llm(body.llm or default_llm)
            srcs = build_sources(config.sources)
        except Exception as exc:
            raise HTTPException(422, str(exc)) from exc
        run = Run(
            project_id=project_id,
            version=store.next_version(project_id),
            question=question,
            config=config,
        )
        store.save_run(run)
        active[run.id] = run

        def work() -> None:
            try:
                Engine(llm, srcs).run(run)
            finally:
                store.save_run(run)
                active.pop(run.id, None)

        threading.Thread(target=work, daemon=True).start()
        return {"id": run.id, "version": run.version, "status": run.status.value}

    @app.get("/api/runs/{run_id}")
    def get_run(run_id: str) -> dict[str, Any]:
        run = _run_or_404(run_id)
        data = run.model_dump(mode="json", exclude={"trace"})
        data["trace_size"] = len(run.trace)
        return data

    @app.get("/api/runs/{run_id}/status")
    def status(run_id: str) -> dict[str, Any]:
        run = _run_or_404(run_id)
        return {
            "status": run.status.value,
            "candidates": len(run.candidates),
            "evidence": len(run.evidence),
            "steps": len(run.trace),
            "error": run.error,
        }

    @app.get("/api/runs/{run_id}/candidates/{candidate_id}")
    def candidate(run_id: str, candidate_id: str) -> dict[str, Any]:
        run = _run_or_404(run_id)
        try:
            cand = run.candidate(candidate_id)
        except KeyError as exc:
            raise HTTPException(404, "candidate not found") from exc
        rank = next((r for r in run.ranking if r.candidate_id == candidate_id), None)
        return {
            "candidate": cand.model_dump(mode="json"),
            "ranking": rank.model_dump(mode="json") if rank else None,
            "evidence": [e.model_dump(mode="json") for e in run.evidence_for(candidate_id)],
            "trace": [s.model_dump(mode="json") for s in run.trace_for(candidate_id)],
        }

    @app.get("/api/runs/{run_id}/trace")
    def trace(run_id: str) -> list[dict[str, Any]]:
        return [s.model_dump(mode="json") for s in _run_or_404(run_id).trace]

    @app.get("/api/runs/{run_id}/report.md", response_class=PlainTextResponse)
    def report(run_id: str) -> str:
        run = _run_or_404(run_id)
        if run.status is not RunStatus.complete:
            raise HTTPException(409, "run not complete")
        return to_markdown(run)

    @app.get("/api/runs/{run_id}/notes")
    def notes(run_id: str) -> list[dict[str, Any]]:
        _run_or_404(run_id)
        return [n.model_dump(mode="json") for n in store.list_notes(run_id)]

    @app.post("/api/runs/{run_id}/notes", status_code=201)
    def add_note(run_id: str, body: NewNote) -> dict[str, Any]:
        _run_or_404(run_id)
        if not body.body.strip():
            raise HTTPException(422, "empty note")
        note = Note(run_id=run_id, **body.model_dump())
        return store.add_note(note).model_dump(mode="json")

    @app.get("/api/compare")
    def compare(old: str, new: str) -> list[dict[str, Any]]:
        return compare_runs(_run_or_404(old), _run_or_404(new))

    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC / "index.html")

    return app
