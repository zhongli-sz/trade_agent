"""Async application facade. One owner per directory, one driver per active Run."""

import asyncio
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from types import MappingProxyType
from uuid import UUID

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.types import Command

from qtrade_agent.agents.factory import ModelAgent
from qtrade_agent.artifacts.manager import Artifacts
from qtrade_agent.domain.models import (
    Attempt,
    Run,
    Step,
    Task,
)
from qtrade_agent.domain.models import RunStatus as R
from qtrade_agent.domain.models import StepStatus as S
from qtrade_agent.domain.models import WaitingReason as W
from qtrade_agent.engine.contracts import Agent, Settings
from qtrade_agent.engine.graph import Context, UncertainWrite, build_graph
from qtrade_agent.kernel.events import EventBus
from qtrade_agent.kernel.lifecycle.manager import Lifecycle
from qtrade_agent.kernel.lifecycle.transitions import LifecycleError
from qtrade_agent.memory.manager import Memory
from qtrade_agent.persistence.sqlite import Repository
from qtrade_agent.session.manager import Sessions
from qtrade_agent.workspace.manager import Workspaces


class Tasks:
    def __init__(self, runtime):
        self.runtime = runtime

    async def create(
        self,
        agent: str,
        input: str,
        session_id: str | None = None,
        *,
        workspace_id: str | None = None,
        input_artifact_ids: tuple[str, ...] = (),
    ) -> Task:
        if agent not in self.runtime.agents:
            raise KeyError(agent)
        return self.runtime.lifecycle.create(
            agent,
            input,
            session_id,
            workspace_id=workspace_id,
            input_artifact_ids=input_artifact_ids,
        )

    async def get(self, task_id: str) -> Task:
        return self.runtime.repo.get(Task, task_id)

    async def list(
        self, *, workspace_id: str | None = None, session_id: str | None = None
    ) -> list[Task]:
        return self.runtime.repo.tasks(workspace_id=workspace_id, session_id=session_id)

    async def rerun(self, task_id: str) -> Run:
        return self.runtime.runs.enqueue(task_id, rerun=True)


class Steps:
    def __init__(self, repo):
        self.repo = repo

    async def get(self, step_id: str) -> Step:
        return self.repo.get(Step, step_id)

    async def list(self, run_id: str) -> list[Step]:
        return self.repo.list(Step, run_id)


class Attempts:
    def __init__(self, repo):
        self.repo = repo

    async def list(self, step_id: str) -> list[Attempt]:
        return self.repo.list(Attempt, step_id)


class Runs:
    def __init__(self, runtime):
        self.runtime = runtime
        self.repo = runtime.repo
        self.lifecycle = runtime.lifecycle
        self.drivers: dict[str, asyncio.Task] = {}
        self._cancellations: dict[str, asyncio.Event] = {}

    async def get(self, run_id: str) -> Run:
        return self.repo.get(Run, run_id)

    async def list(self, task_id: str) -> list[Run]:
        return self.repo.list(Run, task_id)

    def stream(self, run_id: str, *, after: int = 0):
        return self.runtime.events.stream(run_id, after=after)

    def _snapshot(self, task: Task):
        return {
            "graph": "1",
            "agent": self.runtime.agents[task.agent].snapshot(),
            "settings": self.runtime.settings.model_dump(),
        }

    def enqueue(self, task_id: str, *, rerun: bool) -> Run:
        task = self.repo.get(Task, task_id)
        agent = self.runtime.agents[task.agent]
        history_turns = agent.spec.context.history_turns if isinstance(agent, ModelAgent) else 0
        run = self.lifecycle.enqueue(
            task_id,
            self._snapshot(task),
            rerun=rerun,
            history_turns=history_turns,
            memory_items=agent.spec.context.memory_items if isinstance(agent, ModelAgent) else 0,
        )
        return self._launch(run, "start")

    async def start(self, task_id: str) -> Run:
        return self.enqueue(task_id, rerun=False)

    def _check(self, run: Run):
        if (driver := self.drivers.get(run.id)) and not driver.done():
            raise LifecycleError("Run is already executing")
        if self._snapshot(self.repo.get(Task, run.task_id)) != run.config_snapshot:
            raise LifecycleError("Restore the saved agent version and settings before continuing")

    def _launch(self, run: Run, mode: str, decisions=None):
        self._check(run)
        gate_id = run.waiting_payload.get("interrupt_id")
        run = self.lifecycle.invoke(run.id, mode, decisions)
        driver = asyncio.create_task(self._drive(run, mode, gate_id), name=f"qtrade-{run.id}")
        self.drivers[run.id] = driver
        driver.add_done_callback(lambda done: self._release(run.id, done))
        return run

    def _release(self, run_id, driver):
        if self.drivers.get(run_id) is driver:
            del self.drivers[run_id]

    async def wait(self, run_id: str) -> Run:
        if driver := self.drivers.get(run_id):
            try:
                await asyncio.shield(driver)
            except asyncio.CancelledError:
                # The command may cancel the driver while separate callers await its result.
                if asyncio.current_task().cancelling() or not driver.cancelled():
                    raise
        run = await self.get(run_id)
        if run.status == R.CANCELLING and run_id in self._cancellations:
            await self._cancellations[run_id].wait()
            return await self.get(run_id)
        return run

    async def resume(self, run_id: str, *, interrupt_id: str, approved: bool) -> Run:
        run = await self.get(run_id)
        if type(approved) is not bool:
            raise TypeError("approved must be boolean")
        if interrupt_id in run.decisions:
            if run.decisions[interrupt_id] is not approved:
                raise LifecycleError("Conflicting approval decision")
            return run
        if run.waiting_reason != W.APPROVAL or run.waiting_payload["interrupt_id"] != interrupt_id:
            raise LifecycleError("No matching pending approval")
        return self._launch(run, "resume", {**run.decisions, interrupt_id: approved})

    async def reconcile(self, run_id: str, *, operation_id: str, output) -> Run:
        """Attach a verified external receipt without executing the write again."""
        run = await self.get(run_id)
        self._check(run)
        if (
            run.waiting_reason != W.RECONCILIATION
            or run.waiting_payload["operation_id"] != operation_id
        ):
            raise LifecycleError("No matching uncertain operation")
        step = self.repo.get(Step, run.waiting_payload["step_id"])
        if step.status == S.SUCCEEDED:
            if step.output != output:
                raise LifecycleError("Conflicting external receipt")
        else:
            self.lifecycle.reconcile(run, step, output)
        return self._launch(run, "recover")

    async def recover(self, run_id: str) -> Run:
        run = await self.get(run_id)
        self._check(run)
        if run.status == R.CANCELLING:
            return self.lifecycle.finish(run_id, R.CANCELLED)
        if run.status not in (R.RUNNING, R.QUEUED):
            raise LifecycleError("Only abandoned queued/running work can be recovered")
        if step := self.lifecycle.inspect_interrupted(run):
            return self._uncertain(run, step)
        return self._launch(run, "recover")

    def _uncertain(self, run, step):
        return self.lifecycle.pause(
            run.id, W.RECONCILIATION, {"step_id": step.id, "operation_id": step.operation_id}
        )

    async def cancel(self, run_id: str) -> Run:
        run = await self.get(run_id)
        if run.status == R.CANCELLED:
            return run
        if any(
            s.operation_id and s.status in (S.RUNNING, S.WAITING)
            for s in self.repo.list(Step, run_id)
        ):
            raise LifecycleError("Verify the external operation before cancellation")
        if run_id in self._cancellations:
            return await self.wait(run_id)
        self.lifecycle.cancelling(run_id)
        self._cancellations[run_id] = asyncio.Event()
        try:
            if driver := self.drivers.get(run_id):
                driver.cancel()
                with suppress(asyncio.CancelledError):
                    await driver
            return self.lifecycle.finish(run_id, R.CANCELLED)
        finally:
            self._cancellations.pop(run_id).set()

    async def _drive(self, run: Run, mode: str, gate_id: str | None):
        task = self.repo.get(Task, run.task_id)
        ctx = Context(
            task,
            run,
            self.runtime.agents[task.agent],
            self.lifecycle,
            self.runtime.settings,
        )
        config = {
            "configurable": {"thread_id": run.thread_id},
            "run_id": UUID(run.invocation_id),
            "recursion_limit": ctx.settings.max_rounds * 5 + 5,
        }
        graph = self.runtime.graph
        try:
            data = {"round_no": 0, "observations": []}
            if mode == "resume":
                data = Command(resume={gate_id: run.decisions[gate_id]})
            elif mode == "recover":
                saved = await graph.aget_state(config)
                if saved.interrupts:
                    pending = saved.interrupts[0]
                    if pending.id not in run.decisions:
                        self.lifecycle.pause(
                            run.id, W.APPROVAL, {"interrupt_id": pending.id, **pending.value}
                        )
                        return
                    data = Command(resume={pending.id: run.decisions[pending.id]})
                elif saved.created_at:
                    data = None
                    if not saved.next and saved.values.get("answer"):
                        self.lifecycle.finish(run.id, R.SUCCEEDED, output=saved.values["answer"])
                        return

            result = await graph.ainvoke(data, config, context=ctx, durability="sync")
            if pending := result.get("__interrupt__"):
                gate = pending[0]
                self.lifecycle.pause(run.id, W.APPROVAL, {"interrupt_id": gate.id, **gate.value})
            elif result.get("answer"):
                self.lifecycle.finish(run.id, R.SUCCEEDED, output=result["answer"])
            else:
                raise RuntimeError("Graph ended without a final answer")
        except UncertainWrite as exc:
            self._uncertain(run, self.repo.get(Step, exc.args[0]))
        except Exception as exc:  # noqa: BLE001 -- graph/plugin failures end this Run
            self.lifecycle.finish(run.id, R.FAILED, error=f"{type(exc).__name__}: {exc}")


class AgentRuntime:
    def __init__(self, repo, graph, agents, settings):
        self.agents = MappingProxyType(dict(agents))
        self.settings = settings
        self.graph = graph
        self.repo = repo
        self.events = EventBus(repo)
        self.lifecycle = Lifecycle(repo, self.events)
        self.sessions = Sessions(self.lifecycle)
        self.workspaces = Workspaces(self.lifecycle)
        self.memory = Memory(self.lifecycle)
        self.artifacts = Artifacts(self.lifecycle, self.workspaces)
        self.tasks = Tasks(self)
        self.runs = Runs(self)
        self.steps = Steps(repo)
        self.attempts = Attempts(repo)

    @classmethod
    @asynccontextmanager
    async def open(
        cls,
        directory: str | Path,
        agents: dict[str, Agent | ModelAgent],
        *,
        settings: Settings | None = None,
    ):
        root = Path(directory)
        settings = settings or Settings()
        repo = Repository(root)
        try:
            async with AsyncSqliteSaver.from_conn_string(str(root / "graph.sqlite")) as saver:
                runtime = cls(repo, build_graph(saver, settings), agents, settings)
                try:
                    yield runtime
                finally:
                    await asyncio.gather(*runtime.runs.drivers.values())
        finally:
            repo.close()
