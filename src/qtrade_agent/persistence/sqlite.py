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
from qtrade_agent.evaluation.models import Dataset, Evaluation

RUN_TREE = """
    WITH RECURSIVE tree(id) AS (
        SELECT id FROM runs WHERE id=?
        UNION ALL
        SELECT r.id FROM runs r JOIN tree ON json_extract(r.body,'$.parent_run_id')=tree.id
    )
"""

TABLES = {
    Dataset: "datasets",
    Evaluation: "evaluations",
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
            CREATE TABLE IF NOT EXISTS model_calls(
                attempt_id TEXT PRIMARY KEY, root_id TEXT NOT NULL, run_id TEXT NOT NULL,
                request TEXT, response TEXT, tokens INTEGER NOT NULL, cost TEXT,
                confirmed INTEGER NOT NULL DEFAULT 0);
            CREATE INDEX IF NOT EXISTS calls_root ON model_calls(root_id);
            CREATE TABLE IF NOT EXISTS requests(
                identity TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, target TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS paused_http_agents(name TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS artifact_contents(
                artifact_id TEXT PRIMARY KEY, content BLOB NOT NULL);
            CREATE UNIQUE INDEX IF NOT EXISTS dataset_version ON datasets(
                parent,json_extract(body,'$.spec.name'),json_extract(body,'$.version'));
            CREATE INDEX IF NOT EXISTS eval_tasks ON tasks(json_extract(body,'$.evaluation_id'))
                WHERE json_extract(body,'$.evaluation_id') IS NOT NULL;
            CREATE UNIQUE INDEX IF NOT EXISTS artifact_version ON artifacts(
                json_extract(body,'$.task_id'), json_extract(body,'$.name'),json_extract(body,'$.version'));
            CREATE UNIQUE INDEX IF NOT EXISTS memory_key ON memories(
                parent,json_extract(body,'$.agent'),coalesce(json_extract(body,'$.session_id'),''),
                json_extract(body,'$.key'));
            CREATE INDEX IF NOT EXISTS task_session ON tasks(json_extract(body,'$.session_id'));
            CREATE UNIQUE INDEX IF NOT EXISTS delegated_step ON tasks(json_extract(body,'$.parent_step_id'));
            CREATE INDEX IF NOT EXISTS run_parent ON runs(json_extract(body,'$.parent_run_id'));
            CREATE INDEX IF NOT EXISTS run_root ON runs(json_extract(body,'$.root_run_id'));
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
        if isinstance(record, (MemoryItem, Session, Dataset, Evaluation)):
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

    def latest_dataset(self, workspace_id: str, name: str) -> Dataset | None:
        row = self.db.execute(
            """SELECT body FROM datasets WHERE parent=? AND json_extract(body,'$.spec.name')=?
            ORDER BY json_extract(body,'$.version') DESC LIMIT 1""",
            (workspace_id, name),
        ).fetchone()
        return Dataset.model_validate_json(row[0]) if row else None

    def evaluations(self, workspace_id: str, limit: int, offset: int) -> list[Evaluation]:
        rows = self.db.execute(
            "SELECT body FROM evaluations WHERE parent=? ORDER BY rowid DESC LIMIT ? OFFSET ?",
            (workspace_id, limit, offset),
        )
        return [Evaluation.model_validate_json(body) for (body,) in rows]

    def http_paused(self, name: str) -> bool:
        return (
            self.db.execute("SELECT 1 FROM paused_http_agents WHERE name=?", (name,)).fetchone()
            is not None
        )

    def set_http_paused(self, name: str, paused: bool):
        statement = (
            "INSERT OR IGNORE INTO paused_http_agents(name) VALUES (?)"
            if paused
            else "DELETE FROM paused_http_agents WHERE name=?"
        )
        if self.db.execute(statement, (name,)).rowcount:
            self.append_event(
                event_type="agent.http_paused" if paused else "agent.http_resumed",
                payload={"agent": name},
            )

    def runs(
        self,
        *,
        task_id: str | None = None,
        workspace_id: str | None = None,
        status: str | None = None,
        pending: bool = False,
        limit: int = 100,
        offset: int = 0,
    ) -> list[Run]:
        sql = "SELECT body FROM runs WHERE 1"
        params = []
        if task_id is not None:
            sql += " AND parent=?"
            params.append(task_id)
        if workspace_id is not None:
            sql += " AND coalesce(json_extract(body,'$.workspace_id'),?)=?"
            params.extend([DEFAULT_WORKSPACE, workspace_id])
        if status is not None:
            sql += " AND json_extract(body,'$.status')=?"
            params.append(status)
        if pending:
            sql += " AND json_extract(body,'$.waiting_reason') IN ('approval','reconciliation')"
        rows = self.db.execute(
            sql + " ORDER BY rowid DESC LIMIT ? OFFSET ?", [*params, limit, offset]
        )
        return [Run.model_validate_json(row[0]) for row in rows]

    def child_task(self, step_id: str) -> Task | None:
        row = self.db.execute(
            "SELECT body FROM tasks WHERE json_extract(body,'$.parent_step_id')=?", (step_id,)
        ).fetchone()
        return Task.model_validate_json(row[0]) if row else None

    def children(self, run_id: str) -> list[Run]:
        rows = self.db.execute(
            "SELECT body FROM runs WHERE json_extract(body,'$.parent_run_id')=? ORDER BY rowid",
            (run_id,),
        )
        return [Run.model_validate_json(row[0]) for row in rows]

    def action_counts(self, root_id: str, run_id: str, round_no: int) -> dict[str, int]:
        # Exclude this exact round on checkpoint replay. This query and planning
        # run without yielding to any other driver in the single-owner runtime.
        rows = self.db.execute(
            """
            SELECT json_extract(s.body,'$.type'),count(*)
            FROM steps s JOIN runs r ON r.id=s.parent
            WHERE (r.id=? OR json_extract(r.body,'$.root_run_id')=?)
              AND s.id NOT GLOB ?
            GROUP BY json_extract(s.body,'$.type')
        """,
            (root_id, root_id, f"{run_id}:{round_no}:tool:*"),
        )
        return dict(rows)

    def tasks(
        self,
        *,
        workspace_id: str | None = None,
        session_id: str | None = None,
        limit: int = -1,
        offset: int = 0,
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
            for row in self.db.execute(
                sql + " ORDER BY rowid LIMIT ? OFFSET ?", [*params, limit, offset]
            )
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
        tree: bool = False,
        limit: int = -1,
    ) -> list[AgentEvent]:
        query = "SELECT body FROM events WHERE sequence>?"
        params = (after,)
        if tree and run_id is not None:
            query = RUN_TREE + query + " AND run_id IN (SELECT id FROM tree)"
            params = (run_id, after)
        elif run_id is not None:
            query += " AND run_id=?"
            params += (run_id,)
        if workspace_id is not None:
            query += " AND coalesce(json_extract(body,'$.workspace_id'),?)=?"
            params += (DEFAULT_WORKSPACE, workspace_id)
        if session_id is not None:
            query += " AND json_extract(body,'$.session_id')=?"
            params += (session_id,)
        rows = self.db.execute(query + " ORDER BY sequence LIMIT ?", (*params, limit))
        return [AgentEvent.model_validate_json(row[0]) for row in rows]
