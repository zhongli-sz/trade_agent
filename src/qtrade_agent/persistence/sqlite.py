"""Local, single-owner backend. Transactions never cross an await boundary."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path

from qtrade_agent.domain.models import (
    DEFAULT_WORKSPACE,
    AgentEvent,
    Artifact,
    Attempt,
    MemoryItem,
    Record,
    Run,
    Session,
    Step,
    Task,
    Workspace,
)

TABLES = {
    Workspace: "workspaces",
    Session: "sessions",
    MemoryItem: "memories",
    Artifact: "artifacts",
    Task: "tasks",
    Run: "runs",
    Step: "steps",
    Attempt: "attempts",
}


class Repository:
    def __init__(self, root: Path):
        root.mkdir(parents=True, exist_ok=True)
        self.root = root.resolve()
        # A separate SQLite write lock is released by the OS even on process death.
        self._owner = sqlite3.connect(root / "owner.sqlite", timeout=0)
        try:
            self._owner.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            self._owner.close()
            raise RuntimeError(f"Runtime directory already in use: {root}") from exc
        self.db = sqlite3.connect(root / "lifecycle.sqlite")
        self.db.execute("PRAGMA journal_mode=WAL")
        for table in TABLES.values():
            self.db.execute(f"""CREATE TABLE IF NOT EXISTS {table}(
                id TEXT PRIMARY KEY, parent TEXT, ordinal INTEGER, body TEXT NOT NULL,
                UNIQUE(parent, ordinal))""")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS artifact_contents(
                artifact_id TEXT PRIMARY KEY, content BLOB NOT NULL);
            CREATE UNIQUE INDEX IF NOT EXISTS artifact_version ON artifacts(
                json_extract(body,'$.task_id'), json_extract(body,'$.name'),json_extract(body,'$.version'));
            CREATE UNIQUE INDEX IF NOT EXISTS memory_key ON memories(
                parent,json_extract(body,'$.agent'),coalesce(json_extract(body,'$.session_id'),''),
                json_extract(body,'$.key'));
            CREATE INDEX IF NOT EXISTS task_session ON tasks(json_extract(body,'$.session_id'));
            CREATE TABLE IF NOT EXISTS events(
                sequence INTEGER PRIMARY KEY, run_id TEXT, body TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS run_events ON events(run_id, sequence);
            CREATE UNIQUE INDEX IF NOT EXISTS active_run ON runs(parent)
                WHERE json_extract(body, '$.status') IN ('queued','running','waiting','cancelling');
        """)

        with self.transaction():
            if not self.db.execute(
                "SELECT 1 FROM workspaces WHERE id=?", (DEFAULT_WORKSPACE,)
            ).fetchone():
                self.save(Workspace(id=DEFAULT_WORKSPACE, name="Default"))
            # Pre-v0.4 tasks used free-form session IDs. Backfill once without rewriting runs.
            self.db.execute(
                """
                INSERT OR IGNORE INTO sessions(id,parent,body)
                SELECT sid, ?, json_object('id',sid,'workspace_id',?,'title',substr(sid,1,200),
                                          'created_at',min(created))
                FROM (SELECT json_extract(body,'$.session_id') sid,
                             json_extract(body,'$.created_at') created FROM tasks)
                WHERE sid IS NOT NULL AND sid!='' AND sid NOT IN (SELECT id FROM sessions)
                GROUP BY sid
            """,
                (DEFAULT_WORKSPACE, DEFAULT_WORKSPACE),
            )

    def close(self):
        self.db.close()
        self._owner.close()

    @contextmanager
    def transaction(self):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            yield

    def save(self, record: Record):
        parent, ordinal = None, None
        if isinstance(record, (MemoryItem, Session)):
            parent = record.workspace_id
        elif isinstance(record, Artifact):
            parent = record.run_id
        elif isinstance(record, Run):
            parent, ordinal = record.task_id, record.run_no
        elif isinstance(record, Step):
            parent, ordinal = record.run_id, record.sequence
        elif isinstance(record, Attempt):
            parent, ordinal = record.step_id, record.attempt_no
        self.db.execute(
            f"""INSERT INTO {TABLES[type(record)]} VALUES (?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET body=excluded.body""",
            (record.id, parent, ordinal, record.model_dump_json()),
        )

    def get[T: Record](self, model: type[T], key: str) -> T:
        row = self.db.execute(f"SELECT body FROM {TABLES[model]} WHERE id=?", (key,)).fetchone()
        if not row:
            raise KeyError(f"{model.__name__} {key}")
        return model.model_validate_json(row[0])

    def list[T: Record](self, model: type[T], parent: str | None = None) -> list[T]:
        query = f"SELECT body FROM {TABLES[model]}"
        rows = (
            self.db.execute(query + " ORDER BY rowid")
            if parent is None
            else self.db.execute(query + " WHERE parent=? ORDER BY ordinal, rowid", (parent,))
        )
        return [model.model_validate_json(row[0]) for row in rows]

    def tasks(
        self, *, workspace_id: str | None = None, session_id: str | None = None
    ) -> list[Task]:
        sql = "SELECT body FROM tasks WHERE 1"
        params = []
        if session_id is not None:
            sql += " AND json_extract(body,'$.session_id')=?"
            params.append(session_id)
        if workspace_id is not None:
            sql += " AND coalesce(json_extract(body,'$.workspace_id'),?)=?"
            params.extend([DEFAULT_WORKSPACE, workspace_id])
        return [
            Task.model_validate_json(row[0])
            for row in self.db.execute(sql + " ORDER BY rowid", params)
        ]

    def memories(self, workspace_id: str, agent: str, session_id: str | None):
        rows = self.db.execute(
            """SELECT body FROM memories WHERE parent=?
                AND json_extract(body,'$.agent')=?
                AND (json_extract(body,'$.session_id') IS NULL OR json_extract(body,'$.session_id')=?)""",
            (workspace_id, agent, session_id),
        )
        return [MemoryItem.model_validate_json(row[0]) for row in rows]

    def remove_memory(self, key: str):
        self.db.execute("DELETE FROM memories WHERE id=?", (key,))

    def save_artifact(
        self, run_id: str, name: str, media_type: str, content: bytes, step_id: str | None
    ) -> Artifact:
        # Parallel nodes share an invocation snapshot. Merge against the row inside this transaction.
        run = self.get(Run, run_id)
        version = self.db.execute(
            """SELECT coalesce(max(json_extract(body,'$.version')),0)+1
            FROM artifacts WHERE json_extract(body,'$.task_id')=? AND json_extract(body,'$.name')=?""",
            (run.task_id, name),
        ).fetchone()[0]
        artifact = Artifact(
            workspace_id=run.workspace_id,
            task_id=run.task_id,
            run_id=run.id,
            step_id=step_id,
            name=name,
            media_type=media_type,
            version=version,
            size=len(content),
            sha256=sha256(content).hexdigest(),
        )
        self.save(artifact)
        self.db.execute("INSERT INTO artifact_contents VALUES (?,?)", (artifact.id, content))
        self.save(run.model_copy(update={"artifact_ids": (*run.artifact_ids, artifact.id)}))
        return artifact

    def read_artifact(self, artifact: Artifact) -> bytes:
        row = self.db.execute(
            "SELECT content FROM artifact_contents WHERE artifact_id=?", (artifact.id,)
        ).fetchone()
        if row is None or sha256(row[0]).hexdigest() != artifact.sha256:
            raise OSError("Missing or corrupted artifact content")
        return row[0]

    def recent_runs(self, task: Task, limit: int) -> tuple[str, ...]:
        if not task.session_id or not limit:
            return ()
        # One completed answer per distinct task, even when the task was rerun.
        rows = self.db.execute(
            """
            SELECT r.id FROM tasks t
            JOIN runs r ON r.id=json_extract(t.body, '$.latest_run_id')
            WHERE t.id != ? AND json_extract(t.body, '$.session_id')=?
              AND coalesce(json_extract(t.body,'$.workspace_id'),?)=?
              AND json_extract(t.body, '$.agent')=? AND json_extract(r.body, '$.status')='succeeded'
            ORDER BY json_extract(r.body, '$.finished_at') DESC, r.rowid DESC LIMIT ?
        """,
            (task.id, task.session_id, DEFAULT_WORKSPACE, task.workspace_id, task.agent, limit),
        )
        return tuple(reversed([row[0] for row in rows]))

    def history(self, run: Run) -> list[tuple[str, str]]:
        turns = []
        for key in run.history_run_ids:
            previous = self.get(Run, key)
            turns.append((self.get(Task, previous.task_id).input, previous.output))
        return turns

    def next_ordinal(self, model: type[Record], parent: str) -> int:
        return self.db.execute(
            f"SELECT coalesce(max(ordinal), 0)+1 FROM {TABLES[model]} WHERE parent=?", (parent,)
        ).fetchone()[0]

    def append_event(self, **fields):
        seq = self.db.execute("SELECT coalesce(max(sequence),0)+1 FROM events").fetchone()[0]
        event = AgentEvent(sequence=seq, **fields)
        self.db.execute(
            "INSERT INTO events VALUES (?,?,?)", (seq, event.run_id, event.model_dump_json())
        )

    def events(
        self,
        run_id: str | None = None,
        after: int = 0,
        *,
        workspace_id: str | None = None,
        session_id: str | None = None,
    ) -> list[AgentEvent]:
        query = "SELECT body FROM events WHERE sequence>?"
        params = (after,)
        if run_id:
            query += " AND run_id=?"
            params += (run_id,)
        if workspace_id is not None:
            query += " AND coalesce(json_extract(body,'$.workspace_id'),?)=?"
            params += (DEFAULT_WORKSPACE, workspace_id)
        if session_id is not None:
            query += " AND json_extract(body,'$.session_id')=?"
            params += (session_id,)
        rows = self.db.execute(query + " ORDER BY sequence", params)
        return [AgentEvent.model_validate_json(row[0]) for row in rows]
