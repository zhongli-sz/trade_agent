"""Async application facade. One owner per directory, one driver per active Run."""

import asyncio
from contextlib import asynccontextmanager
from contextvars import Context as AsyncContext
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
from qtrade_agent.employees.agent import Models
from qtrade_agent.employees.library import EmployeeLibrary
from qtrade_agent.employees.manager import Employees
from qtrade_agent.engine.contracts import Agent, Settings
from qtrade_agent.engine.graph import Context, UncertainWrite, build_graph
from qtrade_agent.evaluation.manager import Evaluations
from qtrade_agent.governance.policy import Governance, PolicyViolation
from qtrade_agent.kernel.events import EventBus
from qtrade_agent.kernel.lifecycle.manager import Lifecycle
from qtrade_agent.kernel.lifecycle.transitions import LifecycleError
from qtrade_agent.memory.manager import Memory
from qtrade_agent.observability.models import ModelPrice
from qtrade_agent.observability.queries import Observability
from qtrade_agent.orchestration.supervisor import Supervisor
from qtrade_agent.persistence.sqlite import Repository
from qtrade_agent.session.manager import Sessions
from qtrade_agent.skills.registry import SkillRegistry
from qtrade_agent.tools.registry import ToolRegistry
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
        supervisor = self.runtime.supervisor
        children = supervisor.snapshots(task.agent)
        return {
            **({"subagents": children} if children else {}),
            **(
                {"governance": supervisor.policy.model_dump(mode="json")}
                if supervisor.policy != Governance()
                else {}
            ),
            "graph": "1",
            "agent": self.runtime.agents[task.agent].snapshot(),
            "settings": self.runtime.settings.model_dump(),
        }

    def enqueue(self, task_id: str, *, rerun: bool, delegated: bool = False) -> Run:
        task = self.repo.get(Task, task_id)
        if task.evaluation_id and rerun:
            raise LifecycleError("Start a new evaluation to repeat this case")
        if bool(task.parent_step_id) != delegated or (delegated and rerun):
            raise LifecycleError("A delegated task belongs to its parent step")
        if task.agent in self.runtime.supervisor.policy.deny_agents:
            raise PolicyViolation(f"Agent denied by policy: {task.agent}")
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
        for item in (run, *self.runtime.supervisor.ancestors(run)):
            if self._snapshot(self.repo.get(Task, item.task_id)) != item.config_snapshot:
                raise LifecycleError(
                    "Restore the saved agent version and settings before continuing"
                )

    def _launch(self, run: Run, mode: str, decisions=None):
        self._check(run)
        payload = run.waiting_payload
        run = self.lifecycle.invoke(run.id, mode, decisions)
        # Do not inherit LangGraph execution metadata or tool context from the parent.
        driver = asyncio.create_task(
            self._drive(run, mode, payload),
            name=f"qtrade-{run.id}",
            context=AsyncContext() if run.parent_run_id else None,
        )
        self.drivers[run.id] = driver
        driver.add_done_callback(lambda done: self._release(run.id, done))
        return run

    def _release(self, run_id, driver):
        if self.drivers.get(run_id) is driver:
            del self.drivers[run_id]

    async def wait(self, run_id: str) -> Run:
        """Join completed branches once, or return with outstanding human decisions."""
        while True:
            run = await self._wait_driver(run_id)
            if run.waiting_reason != W.SUBAGENT:
                return run
            children = [
                await self.wait(item["child_run_id"]) for item in run.waiting_payload["children"]
            ]
            current = await self.get(run_id)
            if current.status != R.WAITING or current.invocation_id != run.invocation_id:
                continue
            if not all(child.finished_at for child in children):
                return current
            self._launch(current, "join")

    async def _wait_driver(self, run_id: str) -> Run:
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

    async def _recover_child(self, child: Run):
        if (
            child.id not in self.drivers
            and not child.finished_at
            and (child.status != R.WAITING or child.waiting_reason == W.SUBAGENT)
        ):
            await self.recover(child.id)

    async def recover(self, run_id: str) -> Run:
        run = await self.get(run_id)
        self._check(run)
        if run.status == R.CANCELLING:
            return await self.cancel(run_id)
        if run.waiting_reason == W.SUBAGENT:
            for child in self.repo.children(run_id):
                await self._recover_child(child)
            return await self.wait(run_id)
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
        if run_id in self._cancellations:
            return await self.wait(run_id)
        tree = [run, *(r for r in self.runtime.supervisor.descendants(run_id) if not r.finished_at)]
        if any(
            s.operation_id and s.status in (S.RUNNING, S.WAITING)
            for item in tree
            for s in self.repo.list(Step, item.id)
        ):
            raise LifecycleError("Verify the external operation before cancellation")
        # Mark the entire tree before yielding so no sibling can start a new write.
        owned = []
        pending = []
        drivers = []
        for item in tree:
            if signal := self._cancellations.get(item.id):
                pending.append(signal.wait())
                continue
            if item.status != R.CANCELLING:
                self.lifecycle.cancelling(item.id)
            self._cancellations[item.id] = asyncio.Event()
            owned.append(item.id)
            if driver := self.drivers.get(item.id):
                driver.cancel()
                drivers.append(driver)
        try:
            await asyncio.gather(*drivers, *pending, return_exceptions=True)
            for key in reversed(owned):
                self.lifecycle.finish(key, R.CANCELLED)
            return await self.get(run_id)
        finally:
            for key in owned:
                self._cancellations.pop(key).set()

    def _pause(self, run: Run, interrupts):
        gate = interrupts[0]
        if gate.value.get("kind") == "subagent":
            children = [{"interrupt_id": item.id, **item.value} for item in interrupts]
            self.lifecycle.pause(
                run.id, W.SUBAGENT, {"step_id": gate.value["step_id"], "children": children}
            )
        else:
            self.lifecycle.pause(run.id, W.APPROVAL, {"interrupt_id": gate.id, **gate.value})

    async def _drive(self, run: Run, mode: str, payload: dict):
        task = self.repo.get(Task, run.task_id)
        ctx = Context(
            task,
            run,
            self.runtime.agents[task.agent],
            self.lifecycle,
            self.runtime.settings,
            self.runtime.supervisor,
        )
        config = {
            "configurable": {"thread_id": run.thread_id},
            "run_id": UUID(run.invocation_id),
            "recursion_limit": ctx.settings.max_rounds * 5 + 5,
        }
        graph = self.runtime.graph
        try:
            data = {"round_no": 0, "observations": []}
            if mode == "join":
                data = Command(resume={item["interrupt_id"]: True for item in payload["children"]})
            elif mode == "resume":
                gate_id = payload["interrupt_id"]
                data = Command(resume={gate_id: run.decisions[gate_id]})
            elif mode == "recover":
                saved = await graph.aget_state(config)
                if saved.interrupts:
                    pending = saved.interrupts[0]
                    if pending.id not in run.decisions:
                        self._pause(run, saved.interrupts)
                        return
                    data = Command(resume={pending.id: run.decisions[pending.id]})
                elif saved.created_at:
                    data = None
                    if not saved.next and saved.values.get("answer"):
                        self.lifecycle.finish(run.id, R.SUCCEEDED, output=saved.values["answer"])
                        return

            result = await graph.ainvoke(data, config, context=ctx, durability="sync")
            if pending := result.get("__interrupt__"):
                self._pause(run, pending)
            elif result.get("answer"):
                self.lifecycle.finish(run.id, R.SUCCEEDED, output=result["answer"])
            else:
                raise RuntimeError("Graph ended without a final answer")
        except UncertainWrite as exc:
            self._uncertain(run, self.repo.get(Step, exc.args[0]))
        except Exception as exc:  # noqa: BLE001 -- graph/plugin failures end this Run
            self.lifecycle.finish(run.id, R.FAILED, error=f"{type(exc).__name__}: {exc}")


class AgentRuntime:
    def __init__(
        self,
        repo,
        graph,
        agents,
        settings,
        governance,
        prices,
        employee_models=None,
        employee_tools=None,
        employee_skills=None,
    ):
        self._roles = dict(agents)
        if any(name.startswith("employee.") for name in agents):
            raise ValueError("employee. is reserved for versioned employees")
        self.agents = MappingProxyType(self._roles)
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
        self.supervisor = Supervisor(self, governance)
        self.observability = Observability(repo, self.runs.drivers, prices)
        self.steps = Steps(repo)
        self.attempts = Attempts(repo)
        self.evaluations = Evaluations(self)
        library = EmployeeLibrary(
            agents, governance, employee_tools or ToolRegistry(), employee_skills or SkillRegistry()
        )
        self.employees = Employees(self, employee_models or {}, library)

    @classmethod
    @asynccontextmanager
    async def open(
        cls,
        directory: str | Path,
        agents: dict[str, Agent | ModelAgent],
        *,
        settings: Settings | None = None,
        governance: Governance | None = None,
        prices: dict[tuple[str, str], ModelPrice] | None = None,
        employee_models: Models | None = None,
        employee_tools: ToolRegistry | None = None,
        employee_skills: SkillRegistry | None = None,
    ):
        root = Path(directory)
        settings = settings or Settings()
        repo = Repository(root)
        try:
            async with AsyncSqliteSaver.from_conn_string(str(root / "graph.sqlite")) as saver:
                runtime = cls(
                    repo,
                    build_graph(saver, settings),
                    agents,
                    settings,
                    governance or Governance(),
                    prices,
                    employee_models,
                    employee_tools,
                    employee_skills,
                )
                await runtime.evaluations.interrupt_abandoned()
                try:
                    yield runtime
                finally:
                    await asyncio.gather(*runtime.evaluations.jobs.values(), return_exceptions=True)
                    await asyncio.gather(*runtime.runs.drivers.values())
        finally:
            repo.close()
