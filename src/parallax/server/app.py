"""HTTP API + the shared workspace UI.

    parallax serve --db parallax.db              # open, single-team mode
    parallax serve --db parallax.db --auth       # token auth with viewer/editor/admin roles

The UI is a dependency-free static app shipped inside the wheel, so ``pip install``
is the whole deployment. Runs launched from the API execute in a background thread and
are persisted on completion.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from importlib import resources
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from parallax import __version__
from parallax.engine.orchestrator import Engine
from parallax.engine.whatif import as_new_version, diff_rankings, rerank
from parallax.llm import get_llm
from parallax.models import Note, Role, Run, RunConfig, RunStatus, User
from parallax.playbooks import list_playbooks, question_from_dict
from parallax.report import compare_runs, to_markdown
from parallax.sources import available as available_sources
from parallax.sources import build_sources
from parallax.store import Store

STATIC = Path(str(resources.files("parallax.server") / "static"))
LOCAL_USER = User(id="user_local", name="local", role=Role.admin)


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
    parent_id: str | None = None


class WhatIf(BaseModel):
    weights: dict[str, float]
    shortlist_size: int | None = Field(default=None, ge=1)


class NewUser(BaseModel):
    name: str
    role: Role = Role.viewer


def create_app(
    store: Store,
    default_llm: str | None = None,
    allow_runs: bool = True,
    auth: bool = False,
) -> FastAPI:
    app = FastAPI(title="Parallax", version=__version__)
    active: dict[str, Run] = {}

    # -- auth -----------------------------------------------------------------------
    def current_user(request: Request) -> User:
        if not auth:
            return LOCAL_USER
        header = request.headers.get("authorization", "")
        token = header.removeprefix("Bearer ").strip() if header.startswith("Bearer ") else ""
        user = store.user_for_token(token) if token else None
        if user is None:
            raise HTTPException(
                401, "missing or invalid token", headers={"WWW-Authenticate": "Bearer"}
            )
        return user

    def require(role: Role) -> Callable[[User], User]:
        def dep(user: User = Depends(current_user)) -> User:
            if not user.role.allows(role):
                raise HTTPException(403, f"requires {role.value} role")
            return user

        return dep

    viewer = Depends(require(Role.viewer))
    editor = Depends(require(Role.editor))
    admin = Depends(require(Role.admin))

    def _run_or_404(run_id: str) -> Run:
        run = active.get(run_id) or store.get_run(run_id)
        if run is None:
            raise HTTPException(404, "run not found")
        return run

    # -- meta -----------------------------------------------------------------------
    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {"ok": True, "version": __version__, "runs_enabled": allow_runs, "auth": auth}

    @app.get("/api/me")
    def me(user: User = viewer) -> dict[str, Any]:
        return user.model_dump(mode="json")

    @app.get("/api/playbooks", dependencies=[viewer])
    def playbooks() -> dict[str, Any]:
        return list_playbooks()

    @app.get("/api/sources", dependencies=[viewer])
    def sources() -> list[str]:
        return available_sources()

    # -- users ----------------------------------------------------------------------
    @app.get("/api/users", dependencies=[admin])
    def users() -> list[dict[str, Any]]:
        return [u.model_dump(mode="json") for u in store.list_users()]

    @app.post("/api/users", status_code=201, dependencies=[admin])
    def add_user(body: NewUser) -> dict[str, Any]:
        try:
            user, token = store.add_user(body.name, body.role)
        except Exception as exc:
            raise HTTPException(409, f"could not create user: {exc}") from exc
        return {**user.model_dump(mode="json"), "token": token}

    @app.delete("/api/users/{name}", status_code=204, dependencies=[admin])
    def remove_user(name: str) -> None:
        if not store.remove_user(name):
            raise HTTPException(404, "user not found")

    # -- projects & runs --------------------------------------------------------------
    @app.get("/api/projects", dependencies=[viewer])
    def projects() -> list[dict[str, Any]]:
        return store.list_projects()

    @app.post("/api/projects", dependencies=[editor])
    def create_project(body: NewProject) -> dict[str, Any]:
        return store.create_project(body.name, body.description).model_dump(mode="json")

    @app.get("/api/projects/{project_id}/runs", dependencies=[viewer])
    def runs(project_id: str) -> list[dict[str, Any]]:
        if store.get_project(project_id) is None:
            raise HTTPException(404, "project not found")
        return store.list_runs(project_id)

    @app.post("/api/projects/{project_id}/runs", status_code=202, dependencies=[editor])
    def launch(project_id: str, body: NewRun) -> dict[str, Any]:
        if not allow_runs:
            raise HTTPException(403, "launching runs is disabled on this server")
        if store.get_project(project_id) is None:
            raise HTTPException(404, "project not found")
        try:
            question = question_from_dict(body.question)
            config = RunConfig(**body.config)
            llm = get_llm(body.llm or default_llm)
            srcs = build_sources(config.sources, store)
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

    @app.get("/api/runs/{run_id}", dependencies=[viewer])
    def get_run(run_id: str) -> dict[str, Any]:
        run = _run_or_404(run_id)
        data = run.model_dump(mode="json", exclude={"trace"})
        data["trace_size"] = len(run.trace)
        return data

    @app.get("/api/runs/{run_id}/status", dependencies=[viewer])
    def status(run_id: str) -> dict[str, Any]:
        run = _run_or_404(run_id)
        return {
            "status": run.status.value,
            "candidates": len(run.candidates),
            "evidence": len(run.evidence),
            "steps": len(run.trace),
            "error": run.error,
        }

    @app.get("/api/runs/{run_id}/candidates/{candidate_id}", dependencies=[viewer])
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

    @app.get("/api/runs/{run_id}/trace", dependencies=[viewer])
    def trace(run_id: str) -> list[dict[str, Any]]:
        return [s.model_dump(mode="json") for s in _run_or_404(run_id).trace]

    @app.get(
        "/api/runs/{run_id}/report.md", response_class=PlainTextResponse, dependencies=[viewer]
    )
    def report(run_id: str) -> str:
        run = _run_or_404(run_id)
        if run.status is not RunStatus.complete:
            raise HTTPException(409, "run not complete")
        return to_markdown(run)

    @app.get("/api/compare", dependencies=[viewer])
    def compare(old: str, new: str) -> list[dict[str, Any]]:
        return compare_runs(_run_or_404(old), _run_or_404(new))

    # -- what-if ----------------------------------------------------------------------
    @app.post("/api/runs/{run_id}/whatif", dependencies=[viewer])
    def whatif(run_id: str, body: WhatIf) -> dict[str, Any]:
        run = _run_or_404(run_id)
        if run.status is not RunStatus.complete:
            raise HTTPException(409, "run not complete")
        try:
            _, ranking = rerank(run, body.weights, body.shortlist_size)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return {"rows": diff_rankings(run.ranking, ranking)}

    @app.post("/api/runs/{run_id}/whatif/save", status_code=201, dependencies=[editor])
    def whatif_save(run_id: str, body: WhatIf) -> dict[str, Any]:
        run = _run_or_404(run_id)
        if run.status is not RunStatus.complete:
            raise HTTPException(409, "run not complete")
        try:
            new = as_new_version(
                run, body.weights, store.next_version(run.project_id), body.shortlist_size
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        store.save_run(new)
        return {"id": new.id, "version": new.version}

    # -- notes ------------------------------------------------------------------------
    @app.get("/api/runs/{run_id}/notes", dependencies=[viewer])
    def notes(run_id: str) -> list[dict[str, Any]]:
        _run_or_404(run_id)
        return [n.model_dump(mode="json") for n in store.list_notes(run_id)]

    @app.post("/api/runs/{run_id}/notes", status_code=201)
    def add_note(run_id: str, body: NewNote, user: User = editor) -> dict[str, Any]:
        run = _run_or_404(run_id)
        if not body.body.strip():
            raise HTTPException(422, "empty note")
        if body.parent_id:
            parent = store.get_note(body.parent_id)
            if parent is None or parent.run_id != run_id:
                raise HTTPException(422, "parent note not found in this run")
        if body.criterion_id and body.criterion_id not in {c.id for c in run.question.criteria}:
            raise HTTPException(422, "unknown criterion")
        data = body.model_dump()
        if auth:
            data["author"] = user.name  # authenticated identity wins over a typed name
        note = Note(run_id=run_id, **data)
        return store.add_note(note).model_dump(mode="json")

    # -- knowledge base ---------------------------------------------------------------
    @app.get("/api/knowledge", dependencies=[viewer])
    def knowledge(q: str = "", limit: int = 50) -> list[dict[str, Any]]:
        return [e.model_dump() for e in store.kb_entities(q, limit)]

    @app.get("/api/knowledge/{key}", dependencies=[viewer])
    def knowledge_entity(key: str) -> list[dict[str, Any]]:
        rows = store.kb_evidence(key)
        if not rows:
            raise HTTPException(404, "entity not found")
        return rows

    # -- UI ---------------------------------------------------------------------------
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC / "index.html")

    return app
