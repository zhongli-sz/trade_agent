"""Employee drafts, immutable role snapshots, system grants and runtime invocation."""

from __future__ import annotations

import json
import secrets
from hashlib import sha256
from typing import TYPE_CHECKING

from qtrade_agent.domain.models import Acceptance, Run, RunStatus, Task, new_id
from qtrade_agent.employees.agent import Models, compile_employee, encode
from qtrade_agent.employees.capabilities import CATALOG
from qtrade_agent.employees.knowledge import SEARCH, Knowledge
from qtrade_agent.employees.library import EmployeeLibrary
from qtrade_agent.employees.models import (
    Delivery,
    Employee,
    InvalidEmployee,
    Payload,
    Profile,
    Release,
)
from qtrade_agent.employees.prompt import evaluate
from qtrade_agent.kernel.lifecycle.transitions import LifecycleError
from qtrade_agent.persistence.requests import RequestKey

if TYPE_CHECKING:
    from qtrade_agent.kernel.runtime import AgentRuntime


def _binding(agent, published: bool) -> str:
    # Keep legacy records comparable. A restart must not silently expand the set
    # of tools authorized through a published Skill or change the Skill contents.
    if published and (
        agent.spec.skills or any(t.source.startswith("mcp:") for t in agent.tools.values())
    ):
        snapshot = agent.snapshot()
        return encode(
            {
                "model": agent.spec.model.model_dump(mode="json"),
                "skills": snapshot.get("skills", {}),
                "sources": snapshot.get("sources", {}),
                "definitions": snapshot["definitions"],
            }
        )
    return agent.spec.model.model_dump_json()


class Employees:
    def __init__(self, rt: AgentRuntime, models: Models, library: EmployeeLibrary):
        self.library = library
        self.rt = rt
        self.db = rt.repo.db
        self.models = dict(models)
        self.knowledge = Knowledge(rt)
        if "rules" in self.models:
            raise ValueError("rules is reserved for the built-in provider")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS employee_drafts(
                id TEXT PRIMARY KEY, revision INTEGER NOT NULL, profile TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS employee_snapshots(
                role TEXT PRIMARY KEY, employee TEXT NOT NULL, revision INTEGER NOT NULL,
                version INTEGER, profile TEXT NOT NULL, model TEXT NOT NULL, UNIQUE(employee,version));
            CREATE INDEX IF NOT EXISTS employee_calls ON events(
              json_extract(body,'$.payload.employee_id'),sequence)
              WHERE json_extract(body,'$.event_type')='employee.invoked';
            CREATE TABLE IF NOT EXISTS employee_clients(
                employee TEXT NOT NULL, system TEXT NOT NULL, digest BLOB UNIQUE,
                PRIMARY KEY(employee,system));
        """)
        # Only unfinished graph work needs rebinding after a process restart.
        for (role,) in self.db.execute("""
            SELECT DISTINCT s.role FROM employee_snapshots s JOIN tasks t
            ON json_extract(t.body,'$.agent')=s.role JOIN runs r ON r.parent=t.id
            WHERE json_extract(r.body,'$.finished_at') IS NULL""").fetchall():
            try:
                self.bind(role)
            except InvalidEmployee:
                # A missing provider must not prevent other roles from starting.
                continue

    def _event(self, kind, employee, **fields):
        self.rt.repo.append_event(
            event_type="employee." + kind, payload={"employee_id": employee, **fields}
        )

    def get(self, employee_id: str, revision: int | None = None) -> Employee:
        row = self.db.execute(
            "SELECT revision,profile FROM employee_drafts WHERE id=?", (employee_id,)
        ).fetchone()
        if not row:
            raise KeyError(employee_id)
        if revision is not None and revision != row[0]:
            raise LifecycleError("岗位已修改，请刷新后重试")
        live = self.db.execute(
            "SELECT version,profile FROM employee_snapshots WHERE employee=? AND version IS NOT NULL ORDER BY version DESC LIMIT 1",
            (employee_id,),
        ).fetchone()
        release = None
        if live:
            clients = self.db.execute(
                "SELECT system FROM employee_clients WHERE employee=? ORDER BY rowid",
                (employee_id,),
            )
            release = Release(
                version=live[0],
                profile=Profile.model_validate_json(live[1]),
                systems=tuple(s for (s,) in clients),
            )
        return Employee(
            id=employee_id,
            revision=row[0],
            draft=Profile.model_validate_json(row[1]),
            release=release,
        )

    def list(self) -> list[Employee]:
        return [
            self.get(key)
            for (key,) in self.db.execute("SELECT id FROM employee_drafts ORDER BY rowid DESC")
        ]

    def create(self, profile: Profile, *, employee_id: str | None = None) -> Employee:
        key = employee_id or new_id()
        with self.rt.lifecycle.atomic():
            # Reusing a deleted ID would attach the old snapshots and calls to a new employee.
            if (
                employee_id
                and self.db.execute(
                    "SELECT 1 FROM employee_snapshots WHERE employee=?", (key,)
                ).fetchone()
            ):
                raise LifecycleError("该岗位 ID 已有历史版本，请使用新 ID")
            self.db.execute(
                "INSERT INTO employee_drafts VALUES(?,1,?)", (key, profile.model_dump_json())
            )
            self._event("created", key)
        return self.get(key)

    def edit(self, key: str, revision: int, profile: Profile) -> Employee:
        with self.rt.lifecycle.atomic():
            if self.get(key, revision).draft != profile:
                self.db.execute(
                    "UPDATE employee_drafts SET revision=revision+1,profile=? WHERE id=?",
                    (profile.model_dump_json(), key),
                )
                self._event("saved", key, revision=revision + 1)
        return self.get(key)

    def delete(
        self, key: str, revision: int, *, version: int | None = None, systems: tuple[str, ...] = ()
    ):
        with self.rt.lifecycle.atomic():
            live = self.get(key, revision).release
            # Publishing and granting access do not increment the draft revision.
            if version != (live.version if live else None) or set(systems) != set(
                live.systems if live else ()
            ):
                raise LifecycleError("发布版本或接入系统已变化，请刷新后重新确认删除")
            self.db.execute("DELETE FROM employee_clients WHERE employee=?", (key,))
            self.db.execute("DELETE FROM employee_drafts WHERE id=?", (key,))
            self._event("deleted", key, revision=revision, version=version, systems=list(systems))

    def _snapshot(self, e: Employee, version: int | None):
        label = f"v{version}" if version else f"draft-{e.revision}"
        role = f"employee.{e.id}.{label}"
        agent = compile_employee(e.draft, role, label, self.models, self.knowledge, self.library)
        self.db.execute(
            """INSERT INTO employee_snapshots VALUES(?,?,?,?,?,?)
            ON CONFLICT(role) DO NOTHING""",
            (
                role,
                e.id,
                e.revision,
                version,
                e.draft.model_dump_json(),
                _binding(agent, version is not None),
            ),
        )
        return role

    def publish(self, key: str, revision: int) -> Employee:
        with self.rt.lifecycle.atomic():
            e = self.get(key, revision)
            if e.release and e.release.profile == e.draft:
                return e
            version = e.release.version + 1 if e.release else 1
            self._snapshot(e, version)
            self._event("published", key, revision=revision, version=version)
        return self.get(key)

    def grant(self, key: str, system: str, *, rotate=False) -> tuple[Employee, str]:
        system = system.strip()
        if not system or len(system) > 100:
            raise InvalidEmployee("请填写业务系统名称")
        token = "qt_emp_" + secrets.token_urlsafe(32)
        digest = sha256(token.encode()).digest()
        with self.rt.lifecycle.atomic():
            live = self.get(key).release
            if not live:
                raise LifecycleError("请先发布数字员工")
            if rotate != (system in live.systems):
                raise LifecycleError("调用方状态已变化，请刷新")
            self.db.execute(
                """INSERT INTO employee_clients VALUES(?,?,?)
             ON CONFLICT(employee,system) DO UPDATE SET digest=excluded.digest""",
                (key, system, digest),
            )
            self._event("rotated" if rotate else "granted", key, system=system)
        return self.get(key), token

    def revoke(self, key: str, system: str) -> Employee:
        with self.rt.lifecycle.atomic():
            if not self.db.execute(
                "DELETE FROM employee_clients WHERE employee=? AND system=?", (key, system)
            ).rowcount:
                raise KeyError(system)
            self._event("revoked", key, system=system)
        return self.get(key)

    def authenticate(self, key: str, token: str) -> str:
        match = self.db.execute(
            "SELECT system FROM employee_clients WHERE employee=? AND digest=?",
            (key, sha256(token.encode()).digest()),
        ).fetchone()
        if not match:
            raise PermissionError
        return match[0]

    def recent(self, key: str, limit: int):
        if not self.db.execute(
            """SELECT 1 FROM employee_drafts WHERE id=?
               UNION ALL SELECT 1 FROM employee_snapshots WHERE employee=? LIMIT 1""",
            (key, key),
        ).fetchone():
            raise KeyError(key)
        rows = self.db.execute(
            """SELECT e.body,r.body FROM events e JOIN runs r ON r.id=e.run_id
            WHERE json_extract(e.body,'$.event_type')='employee.invoked'
              AND json_extract(e.body,'$.payload.employee_id')=?
            ORDER BY e.sequence DESC LIMIT ?""",
            (key, limit),
        )
        for event, body in rows:
            payload = json.loads(event)["payload"]
            run = json.loads(body)
            yield {
                **payload,
                "run_id": run["id"],
                "created_at": run["created_at"],
                "status": run["status"],
            }

    def bind(self, role):
        profile, model, revision, version = self.db.execute(
            "SELECT profile,model,revision,version FROM employee_snapshots WHERE role=?", (role,)
        ).fetchone()
        if role not in self.rt.agents:
            saved = Profile.model_validate_json(profile)
            agent = compile_employee(
                saved,
                role,
                role.rsplit(".", 1)[1],
                self.models,
                self.knowledge,
                self.library,
            )
            if _binding(agent, version is not None) != model:
                if saved.agent_skills or saved.mcp_tools:
                    raise InvalidEmployee(
                        "已发布的模型或能力配置发生变化，请恢复原配置或修改草稿后重新发布"
                    )
                raise InvalidEmployee("已发布模型配置发生变化，请使用对应的模型配置")
            self.rt._roles[role] = agent
        return revision

    def has_upload(self, key, source, version, idempotency_key, digest) -> bool:
        request = RequestKey.make(
            idempotency_key,
            ("employee", key, source, "test" if version is not None else "invoke"),
            [None, version, digest],
        )
        return request is not None and request.lookup(self.rt.repo, Run) is not None

    async def execute(
        self,
        key: str,
        data: Payload,
        *,
        revision: int | None = None,
        source: str | None = None,
        version: int | None = None,
        invoice_facts: dict[str, str] | None = None,
        idempotency_key: str | None = None,
        attachment_digest: str | None = None,
    ) -> Delivery:
        e = self.get(key)
        mode = "debug" if source is None else "test" if version is not None else "invoke"
        if source is not None and (not e.release or source not in e.release.systems):
            raise PermissionError
        request = RequestKey.make(
            idempotency_key,
            ("employee", key, source, mode),
            [revision, version, attachment_digest]
            if attachment_digest
            else [revision, version, data, invoice_facts],
        )
        run = request.lookup(self.rt.repo, Run) if request else None
        if run:
            task = self.rt.repo.get(Task, run.task_id)
            row = self.db.execute(
                "SELECT profile,revision,version FROM employee_snapshots WHERE role=?",
                (task.agent,),
            ).fetchone()
            profile = Profile.model_validate_json(row[0])
            revision, version = row[1:]
            saved = json.loads(task.input)
            if isinstance(saved.get("input"), dict):
                data, invoice_facts = saved["input"], saved["invoice"]
            else:
                data, invoice_facts = saved, None
            if not run.finished_at and run.id not in self.rt.runs.drivers:
                raise LifecycleError(f"Original run requires recovery: {run.id}")
        else:
            if source is None:
                if revision is None:
                    raise InvalidEmployee("调试需要草稿修订号")
                self.get(key, revision)
                profile = e.draft
                profile.check()
                profile.check_input(data)
                with self.rt.lifecycle.atomic():
                    role = self._snapshot(e, None)
                version = None
            else:
                if version is not None and e.release.version != version:
                    raise LifecycleError("发布版本已变化，请刷新")
                version = e.release.version
                profile = e.release.profile
                profile.check_input(data)
                role = f"employee.{key}.v{version}"
            revision = self.bind(role)
            task_input = {"input": data, "invoice": invoice_facts} if invoice_facts else data
            required = [CATALOG[k].key for k in profile.skills]
            if profile.knowledge:
                required.append(SEARCH)
            if profile.agent_skills:
                required.append("load_skill")
            criteria = Acceptance(
                required_fields=tuple(f.name.strip() for f in profile.for_input(data).outputs),
                required_tools=tuple(required),
            )
            # Commit the identity and all submission records before scheduling the driver.
            with self.rt.lifecycle.atomic():
                task = self.rt.lifecycle.create(role, encode(task_input), acceptance=criteria)
                run = self.rt.runs.queue(task.id, rerun=False, request=request)
                self.rt.lifecycle.emit(
                    "employee.invoked",
                    task,
                    run,
                    employee_id=key,
                    mode=mode,
                    model=profile.model,
                    source=source,
                    version=version,
                    revision=revision,
                )
            self.rt.runs._launch(run, "start")
        run = await self.rt.runs.wait(run.id)
        if not run.finished_at:
            run = await self.rt.runs.cancel(run.id)
        ok = run.status == RunStatus.SUCCEEDED
        lookup = {}
        if ok and profile.knowledge:
            lookup = next(
                s.output for s in await self.rt.steps.list(run.id) if s.name == SEARCH and s.output
            )
        profile = profile.for_input(data)
        facts = (
            evaluate(profile.instructions()[0], data)[0]
            if ok and profile.model != "rules" and profile.kind == "standard"
            else {}
        )
        passages = lookup.get("passages", [])
        return Delivery(
            knowledge_mode=lookup.get("mode"),
            knowledge_path=lookup.get("path"),
            knowledge_chars=sum(len(item["text"]) for item in passages) if mode == "debug" else 0,
            citations=[{k: v for k, v in passage.items() if k != "text"} for passage in passages],
            model=profile.model,
            employee_id=key,
            version=version,
            revision=revision,
            source=source or "草稿调试",
            task_id=task.id,
            run_id=run.id,
            status=run.status,
            result=json.loads(run.output) if ok else None,
            facts={**facts, **lookup.get("facts", {}), **(invoice_facts or {})},
            error=None if ok else (run.error or "执行已取消"),
        )
