"""Versioned datasets and sequential case execution on a single runtime owner."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from qtrade_agent.domain.models import DEFAULT_WORKSPACE, Run, Workspace, now
from qtrade_agent.evaluation.models import (
    Dataset,
    DatasetSpec,
    EvalCase,
    Evaluation,
    Expectations,
    Report,
)
from qtrade_agent.evaluation.regression import from_trace
from qtrade_agent.evaluation.scoring import score, summarize
from qtrade_agent.governance.policy import PolicyViolation
from qtrade_agent.kernel.lifecycle.transitions import LifecycleError

if TYPE_CHECKING:
    from qtrade_agent.kernel.runtime import AgentRuntime


class Evaluations:
    def __init__(self, runtime: AgentRuntime):
        self.rt = runtime
        self.repo = runtime.repo
        self.jobs: dict[str, asyncio.Task] = {}

    def from_trace(
        self,
        run_id: str,
        *,
        expect: Expectations,
        case_id: str | None = None,
        input: str | None = None,
        tags: tuple[str, ...] = (),
    ) -> EvalCase:
        return from_trace(self.repo, run_id, expect, case_id, input, tags)

    def publish(self, spec: DatasetSpec, *, workspace_id: str = DEFAULT_WORKSPACE) -> Dataset:
        self.repo.get(Workspace, workspace_id)
        for case in spec.cases:
            if (
                case.source_run_id
                and self.repo.get(Run, case.source_run_id).workspace_id != workspace_id
            ):
                raise PermissionError("Trace belongs to another workspace")
        with self.rt.lifecycle.atomic():
            previous = self.repo.latest_dataset(workspace_id, spec.name)
            if previous and previous.spec == spec:
                return previous
            item = Dataset(
                workspace_id=workspace_id,
                spec=spec,
                version=previous.version + 1 if previous else 1,
            )
            self.repo.save(item)
            self.repo.append_event(
                event_type="dataset.published",
                workspace_id=workspace_id,
                payload={"dataset_id": item.id, "version": item.version},
            )
        return item

    def datasets(self, workspace_id: str = DEFAULT_WORKSPACE) -> list[Dataset]:
        return self.repo.list(Dataset, workspace_id)[::-1]

    def dataset(self, dataset_id: str) -> Dataset:
        return self.repo.get(Dataset, dataset_id)

    def list(
        self, workspace_id: str = DEFAULT_WORKSPACE, *, limit: int = -1, offset: int = 0
    ) -> list[Evaluation]:
        return self.repo.evaluations(workspace_id, limit, offset)

    def report(self, job_id: str, *, baseline_id: str | None = None) -> Report:
        return self.summarize(self.repo.get(Evaluation, job_id), baseline_id)

    def summarize(self, job: Evaluation, baseline_id: str | None = None) -> Report:
        baseline = self._baseline(job.dataset_id, baseline_id or job.baseline_id)
        return summarize(job, self.dataset(job.dataset_id), baseline)

    def _baseline(self, dataset_id, baseline_id):
        if baseline_id is None:
            return None
        base = self.repo.get(Evaluation, baseline_id)
        if base.dataset_id != dataset_id or base.status != "completed":
            raise LifecycleError("Baseline must be complete and use the same dataset version")
        return base

    def _save(self, job: Evaluation, event: str, **changes) -> Evaluation:
        updated = job.model_copy(update=changes)
        with self.rt.lifecycle.atomic():
            self.repo.save(updated)
            self.repo.append_event(
                event_type="evaluation." + event,
                workspace_id=job.workspace_id,
                payload={
                    "evaluation_id": job.id,
                    "dataset_id": job.dataset_id,
                    "completed": len(updated.results),
                    "active_run_id": updated.active_run_id,
                },
            )
        return updated

    async def start(
        self,
        dataset_id: str,
        agent: str,
        *,
        baseline_id: str | None = None,
        min_pass_rate: float = 1,
    ) -> Evaluation:
        dataset = self.dataset(dataset_id)
        self._baseline(dataset.id, baseline_id)
        role = self.rt.agents[agent]
        if agent in self.rt.supervisor.policy.deny_agents:
            raise PolicyViolation("Agent denied by policy")
        job = Evaluation(
            workspace_id=dataset.workspace_id,
            dataset_id=dataset.id,
            dataset_name=dataset.spec.name,
            dataset_version=dataset.version,
            agent=agent,
            agent_version=role.spec.version if hasattr(role, "spec") else role.version,
            baseline_id=baseline_id,
            min_pass_rate=min_pass_rate,
            total=len(dataset.spec.cases),
        )
        self._save(job, "started")
        driver = asyncio.create_task(self._execute(job, dataset), name="evaluation-" + job.id)
        self.jobs[job.id] = driver
        driver.add_done_callback(lambda _: self.jobs.pop(job.id, None))
        return job

    async def _execute(self, job: Evaluation, dataset: Dataset):
        try:
            for case in dataset.spec.cases:
                task = self.rt.lifecycle.create(
                    job.agent,
                    case.input,
                    workspace_id=dataset.workspace_id,
                    evaluation_id=job.id,
                    case_id=case.id,
                    read_fixtures=case.read_fixtures,
                )
                run = await self.rt.runs.start(task.id)
                job = self._save(job, "case_started", active_run_id=run.id)
                run = await self.rt.runs.wait(run.id)
                if not run.finished_at:
                    run = await self.rt.runs.cancel(run.id)
                result = score(self.rt, case, run)
                job = self._save(
                    job, "case_finished", active_run_id=None, results=(*job.results, result)
                )
            self._save(job, "completed", status="completed", finished_at=now())
        except asyncio.CancelledError:
            await self._stop(job, "cancelled")
        except Exception as exc:  # noqa: BLE001 -- persist failure of the background job
            await self._stop(job, "error", f"{type(exc).__name__}: {exc}")

    async def _stop(self, job: Evaluation, status: str, error: str | None = None):
        # Also find a run created just before a crash between enqueue and case_started.
        rows = self.repo.db.execute(
            """SELECT r.id FROM runs r JOIN tasks t ON t.id=r.parent
          WHERE json_extract(t.body,'$.evaluation_id')=? AND json_extract(t.body,'$.parent_run_id') IS NULL
            AND json_extract(r.body,'$.finished_at') IS NULL""",
            (job.id,),
        ).fetchall()
        for (run_id,) in rows:
            await self.rt.runs.cancel(run_id)
        self._save(job, status, status=status, error=error, active_run_id=None, finished_at=now())

    async def interrupt_abandoned(self):
        rows = self.repo.db.execute(
            "SELECT body FROM evaluations WHERE json_extract(body,'$.status')='running'"
        ).fetchall()
        for (body,) in rows:
            await self._stop(Evaluation.model_validate_json(body), "interrupted")

    async def wait(self, job_id: str) -> Report:
        if driver := self.jobs.get(job_id):
            try:
                await asyncio.shield(driver)
            except asyncio.CancelledError:
                if asyncio.current_task().cancelling() or not driver.cancelled():
                    raise
        return self.report(job_id)

    async def cancel(self, job_id: str) -> Report:
        job = self.repo.get(Evaluation, job_id)
        if job.status == "cancelled":
            return self.report(job_id)
        if job.status != "running":
            raise LifecycleError("Evaluation is not running")
        driver = self.jobs[job_id]
        if not driver.cancelling():
            driver.cancel()
            # A task cancelled before its coroutine starts never enters its try block.
            if job.active_run_id is None:
                await self._stop(job, "cancelled")
        return await self.wait(job_id)
