"""SQLite-backed workspace: projects, versioned runs and team notes.

A single file (default ``./parallax.db``) so a workspace can be backed up, shared or
checked into a data-room. Runs are stored as JSON documents and are immutable once
complete; re-running a question creates the next version, which keeps history
comparable.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from parallax.models import Note, Project, Run

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  version INTEGER NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL, data TEXT NOT NULL,
  UNIQUE(project_id, version)
);
CREATE TABLE IF NOT EXISTS notes (
  id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
  candidate_id TEXT, criterion_id TEXT, author TEXT, body TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_runs_project ON runs(project_id);
CREATE INDEX IF NOT EXISTS idx_notes_run ON notes(run_id);
"""


class Store:
    def __init__(self, path: str | Path = "parallax.db") -> None:
        self.path = str(path)
        self._local = threading.local()
        with self._conn() as c:
            c.executescript(SCHEMA)

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self.path, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA journal_mode = WAL")
            self._local.conn = conn
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise

    # -- projects -----------------------------------------------------------------
    def create_project(self, name: str, description: str = "") -> Project:
        p = Project(name=name, description=description)
        with self._conn() as c:
            c.execute(
                "INSERT INTO projects VALUES (?,?,?,?)",
                (p.id, p.name, p.description, p.created_at.isoformat()),
            )
        return p

    def get_or_create_project(self, name: str, description: str = "") -> Project:
        with self._conn() as c:
            row = c.execute("SELECT * FROM projects WHERE name = ?", (name,)).fetchone()
        return Project(**dict(row)) if row else self.create_project(name, description)

    def list_projects(self) -> list[dict[str, Any]]:
        with self._conn() as c:
            rows = c.execute(
                """SELECT p.*, COUNT(r.id) AS run_count, MAX(r.version) AS latest_version
                   FROM projects p LEFT JOIN runs r ON r.project_id = p.id
                   GROUP BY p.id ORDER BY p.created_at DESC"""
            ).fetchall()
        return [dict(r) for r in rows]

    def get_project(self, project_id: str) -> Project | None:
        with self._conn() as c:
            row = c.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        return Project(**dict(row)) if row else None

    # -- runs ---------------------------------------------------------------------
    def next_version(self, project_id: str) -> int:
        with self._conn() as c:
            row = c.execute(
                "SELECT COALESCE(MAX(version), 0) FROM runs WHERE project_id = ?", (project_id,)
            ).fetchone()
        return int(row[0]) + 1

    def save_run(self, run: Run) -> Run:
        with self._conn() as c:
            c.execute(
                """INSERT INTO runs (id, project_id, version, status, created_at, data)
                   VALUES (?,?,?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET status = excluded.status, data = excluded.data""",
                (
                    run.id,
                    run.project_id,
                    run.version,
                    run.status.value,
                    run.created_at.isoformat(),
                    run.model_dump_json(),
                ),
            )
        return run

    def get_run(self, run_id: str) -> Run | None:
        with self._conn() as c:
            row = c.execute("SELECT data FROM runs WHERE id = ?", (run_id,)).fetchone()
        return Run.model_validate_json(row["data"]) if row else None

    def list_runs(self, project_id: str) -> list[dict[str, Any]]:
        with self._conn() as c:
            rows = c.execute(
                "SELECT id, version, status, created_at, data FROM runs WHERE project_id = ? ORDER BY version DESC",
                (project_id,),
            ).fetchall()
        out = []
        for r in rows:
            run = Run.model_validate_json(r["data"])
            out.append(
                {
                    "id": r["id"],
                    "version": r["version"],
                    "status": r["status"],
                    "created_at": r["created_at"],
                    "title": run.question.title,
                    "candidates": len(run.candidates),
                    "evidence": len(run.evidence),
                    "llm": run.llm,
                    "illustrative": run.illustrative,
                }
            )
        return out

    # -- notes --------------------------------------------------------------------
    def add_note(self, note: Note) -> Note:
        with self._conn() as c:
            c.execute(
                "INSERT INTO notes VALUES (?,?,?,?,?,?,?)",
                (
                    note.id,
                    note.run_id,
                    note.candidate_id,
                    note.criterion_id,
                    note.author,
                    note.body,
                    note.created_at.isoformat(),
                ),
            )
        return note

    def list_notes(self, run_id: str) -> list[Note]:
        with self._conn() as c:
            rows = c.execute(
                "SELECT * FROM notes WHERE run_id = ? ORDER BY created_at", (run_id,)
            ).fetchall()
        return [Note(**dict(r)) for r in rows]
