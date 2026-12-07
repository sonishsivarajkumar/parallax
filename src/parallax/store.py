"""SQLite-backed workspace: projects, versioned runs, threaded notes, users and a
persistent cross-run knowledge base.

A single file (default ``./parallax.db``) so a workspace can be backed up, shared or
checked into a data-room. Runs are stored as JSON documents and are immutable once
complete; re-running a question creates the next version, which keeps history
comparable.
"""

from __future__ import annotations

import hashlib
import secrets
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from parallax.models import KnowledgeEntity, Note, Project, Role, Run, RunStatus, User, utcnow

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
CREATE TABLE IF NOT EXISTS users (
  id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE, role TEXT NOT NULL,
  token_hash TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL
);
-- Knowledge base: every evidence item from every completed run, keyed by entity name.
CREATE TABLE IF NOT EXISTS kb_evidence (
  entity_key TEXT NOT NULL, entity_name TEXT NOT NULL, claim TEXT NOT NULL,
  stance TEXT NOT NULL, strength REAL NOT NULL, criteria TEXT NOT NULL,
  source TEXT NOT NULL, identifier TEXT NOT NULL, title TEXT, url TEXT, year INTEGER,
  snippet TEXT, run_id TEXT NOT NULL, project_id TEXT NOT NULL, created_at TEXT NOT NULL,
  illustrative INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (entity_key, source, identifier, claim)
);
CREATE INDEX IF NOT EXISTS idx_kb_entity ON kb_evidence(entity_key);
"""

MIGRATIONS = [
    # v0.2: threaded notes
    ("notes", "parent_id", "ALTER TABLE notes ADD COLUMN parent_id TEXT"),
]


def entity_key(name: str) -> str:
    return " ".join(name.casefold().split())


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Store:
    def __init__(self, path: str | Path = "parallax.db") -> None:
        self.path = str(path)
        self._local = threading.local()
        with self._conn() as c:
            c.executescript(SCHEMA)
            for table, column, sql in MIGRATIONS:
                cols = {r["name"] for r in c.execute(f"PRAGMA table_info({table})")}
                if column not in cols:
                    c.execute(sql)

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
        if run.status is RunStatus.complete:
            self.index_run(run)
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
                """INSERT INTO notes (id, run_id, candidate_id, criterion_id, author, body, created_at, parent_id)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (
                    note.id,
                    note.run_id,
                    note.candidate_id,
                    note.criterion_id,
                    note.author,
                    note.body,
                    note.created_at.isoformat(),
                    note.parent_id,
                ),
            )
        return note

    def list_notes(self, run_id: str) -> list[Note]:
        with self._conn() as c:
            rows = c.execute(
                "SELECT * FROM notes WHERE run_id = ? ORDER BY created_at", (run_id,)
            ).fetchall()
        return [Note(**dict(r)) for r in rows]

    def get_note(self, note_id: str) -> Note | None:
        with self._conn() as c:
            row = c.execute("SELECT * FROM notes WHERE id = ?", (note_id,)).fetchone()
        return Note(**dict(row)) if row else None

    # -- users --------------------------------------------------------------------
    def add_user(self, name: str, role: Role = Role.viewer) -> tuple[User, str]:
        """Create a user and return it with a freshly generated API token (shown once)."""
        user = User(name=name, role=role)
        token = "plx_" + secrets.token_urlsafe(32)
        with self._conn() as c:
            c.execute(
                "INSERT INTO users VALUES (?,?,?,?,?)",
                (user.id, user.name, user.role.value, _hash(token), user.created_at.isoformat()),
            )
        return user, token

    def user_for_token(self, token: str) -> User | None:
        with self._conn() as c:
            row = c.execute(
                "SELECT id, name, role, created_at FROM users WHERE token_hash = ?", (_hash(token),)
            ).fetchone()
        return User(**dict(row)) if row else None

    def list_users(self) -> list[User]:
        with self._conn() as c:
            rows = c.execute(
                "SELECT id, name, role, created_at FROM users ORDER BY created_at"
            ).fetchall()
        return [User(**dict(r)) for r in rows]

    def remove_user(self, name: str) -> bool:
        with self._conn() as c:
            return c.execute("DELETE FROM users WHERE name = ?", (name,)).rowcount > 0

    # -- knowledge base -----------------------------------------------------------
    def index_run(self, run: Run) -> int:
        """Add a completed run's evidence to the knowledge base. Idempotent."""
        names = {c.id: c.name for c in run.candidates}
        now = utcnow().isoformat()
        rows = [
            (
                entity_key(names[e.candidate_id]),
                names[e.candidate_id],
                e.claim,
                e.stance.value,
                e.strength,
                ",".join(e.criterion_ids),
                e.citation.source,
                e.citation.identifier,
                e.citation.title,
                e.citation.url,
                e.citation.year,
                e.snippet,
                run.id,
                run.project_id,
                now,
                int(run.illustrative),
            )
            for e in run.evidence
            if e.candidate_id in names
        ]
        with self._conn() as c:
            before = c.total_changes
            c.executemany(
                "INSERT OR IGNORE INTO kb_evidence VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows
            )
            return c.total_changes - before

    def kb_entities(self, query: str = "", limit: int = 50) -> list[KnowledgeEntity]:
        with self._conn() as c:
            rows = c.execute(
                """SELECT entity_key, MAX(entity_name) AS name, COUNT(*) AS n,
                          SUM(stance = 'supports') AS sup, SUM(stance = 'conflicts') AS con,
                          COUNT(DISTINCT run_id) AS runs, GROUP_CONCAT(DISTINCT project_id) AS projects,
                          MAX(created_at) AS last_seen
                   FROM kb_evidence WHERE entity_key LIKE ?
                   GROUP BY entity_key ORDER BY n DESC LIMIT ?""",
                (f"%{entity_key(query)}%", limit),
            ).fetchall()
        return [
            KnowledgeEntity(
                key=r["entity_key"],
                name=r["name"],
                evidence_count=r["n"],
                supporting=r["sup"] or 0,
                conflicting=r["con"] or 0,
                runs=r["runs"],
                projects=(r["projects"] or "").split(","),
                last_seen=r["last_seen"],
            )
            for r in rows
        ]

    def kb_evidence(self, key: str, limit: int = 200) -> list[dict[str, Any]]:
        with self._conn() as c:
            rows = c.execute(
                """SELECT * FROM kb_evidence WHERE entity_key = ?
                   ORDER BY strength DESC, created_at DESC LIMIT ?""",
                (entity_key(key), limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def kb_keys(self) -> list[str]:
        with self._conn() as c:
            return [r[0] for r in c.execute("SELECT DISTINCT entity_key FROM kb_evidence")]
