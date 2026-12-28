"""Single-owner FastAPI adapter for trusted operators."""

import asyncio
import logging
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager, nullcontext
from importlib.metadata import version
from pathlib import Path
from secrets import compare_digest
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from sse_starlette import EventSourceResponse

from qtrade_agent.agents.factory import ModelAgent
from qtrade_agent.domain.models import AgentEvent, Run, RunStatus, Task
from qtrade_agent.employees.agent import Models
from qtrade_agent.employees.models import InvalidEmployee
from qtrade_agent.engine.contracts import Agent, Settings
from qtrade_agent.governance.policy import Governance
from qtrade_agent.kernel.budget import BudgetReport
from qtrade_agent.kernel.lifecycle.transitions import LifecycleError
from qtrade_agent.kernel.runtime import AgentRuntime
from qtrade_agent.observability.models import Metrics, ModelPrice, Trace, UsageReport
from qtrade_agent.observability.prometheus import render
from qtrade_agent.observability.replay import Recording, Replay
from qtrade_agent.orchestration.contracts import AgentMessage
from qtrade_agent.service.contracts import (
    AgentInfo,
    Approval,
    Availability,
    CreateTask,
    IdempotencyKey,
    Limit,
    Offset,
    Receipt,
    RunView,
)
from qtrade_agent.service.employees import external, studio
from qtrade_agent.service.evaluations import evaluation_router
from qtrade_agent.service.resources import Runtime, router
from qtrade_agent.skills.registry import SkillRegistry
from qtrade_agent.tools.registry import ToolRegistry

logger = logging.getLogger(__name__)


def create_app(
    directory: str | Path,
    agents: dict[str, Agent | ModelAgent],
    *,
    api_key: str,
    console_dir: str | Path | None = None,
    entrypoints: set[str] | None = None,
    settings: Settings | None = None,
    governance: Governance | None = None,
    prices: dict[tuple[str, str], ModelPrice] | None = None,
    employee_models: Models | None = None,
    employee_capabilities: Callable[
        [], AbstractAsyncContextManager[tuple[ToolRegistry, SkillRegistry]]
    ]
    | None = None,
) -> FastAPI:
    """Mount pre-bound roles. By default only roles without parents are public entry points."""
    if not api_key or not api_key.isascii() or not api_key.isprintable() or " " in api_key:
        raise ValueError("Provide a non-empty ASCII bearer token without whitespace")
    agents = dict(agents)
    if entrypoints is None:
        entrypoints = set(agents) - {name for agent in agents.values() for name in agent.subagents}
    if not entrypoints <= agents.keys():
        raise ValueError("Unknown entry point")
    policy = governance or Governance()
    allowed = entrypoints.difference(policy.deny_agents)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        capabilities = (
            employee_capabilities() if employee_capabilities else nullcontext((None, None))
        )
        async with (
            capabilities as (tools, skills),
            AgentRuntime.open(
                directory,
                agents,
                settings=settings,
                governance=policy,
                prices=prices,
                employee_models=employee_models,
                employee_tools=tools,
                employee_skills=skills,
            ) as rt,
        ):
            app.state.runtime = rt
            async with asyncio.TaskGroup() as watchers:
                app.state.watchers = watchers
                yield

    app = FastAPI(title="QTrade Agent", version=version("qtrade-agent"), lifespan=lifespan)
    auth = HTTPBearer(auto_error=False)

    async def authenticate(
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(auth)],
    ):
        if not credentials or not compare_digest(
            credentials.credentials.encode(), api_key.encode()
        ):
            raise HTTPException(401, "Invalid bearer token", headers={"WWW-Authenticate": "Bearer"})

    api = APIRouter(prefix="/v1", dependencies=[Depends(authenticate)])

    @app.exception_handler(KeyError)
    async def missing(request, exc):
        return JSONResponse({"detail": "Resource not found"}, 404)

    @app.exception_handler(PermissionError)
    async def forbidden(request, exc):
        return JSONResponse({"detail": "Operation not allowed"}, 403)

    @app.exception_handler(LifecycleError)
    async def conflict(request, exc):
        return JSONResponse({"detail": str(exc)}, 409)

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        return JSONResponse(
            {
                "detail": [
                    {"loc": e["loc"], "type": e["type"], "msg": e["msg"]} for e in exc.errors()
                ]
            },
            422,
        )

    @app.get("/healthz")
    async def health(rt: Runtime):
        rt.repo.db.execute("SELECT 1")
        return {"status": "ok"}

    @app.get("/metrics", response_class=PlainTextResponse, dependencies=[Depends(authenticate)])
    async def scrape(rt: Runtime):
        return PlainTextResponse(
            render(rt.observability.metrics()), media_type="text/plain; version=0.0.4"
        )

    def describe(rt: Runtime, name: str) -> AgentInfo:
        agent = agents[name]
        spec = agent.spec if isinstance(agent, ModelAgent) else None
        return AgentInfo(
            name=name,
            version=spec.version if spec else agent.version,
            description=spec.description if spec else "",
            provider=spec.model.provider if spec else None,
            model=spec.model.name if spec else None,
            tools=list(agent.tools),
            subagents=agent.subagents,
            entrypoint=name in allowed,
            can_start=name in allowed and not rt.repo.http_paused(name),
        )

    @api.get("/agents")
    async def list_agents(rt: Runtime) -> list[AgentInfo]:
        return [describe(rt, name) for name in agents]

    @api.get("/agents/{name}")
    async def get_agent(name: str, rt: Runtime) -> AgentInfo:
        return describe(rt, name)

    @api.put("/agents/{name}/availability")
    async def availability(name: str, body: Availability, rt: Runtime) -> AgentInfo:
        """Pause or reopen new HTTP tasks and starts, without changing active runs."""
        if name not in agents:
            raise KeyError(name)
        if name not in allowed:
            raise PermissionError
        with rt.lifecycle.atomic():
            rt.repo.set_http_paused(name, not body.enabled)
        return describe(rt, name)

    def check_entry(rt: Runtime, name: str):
        if name not in agents:
            raise KeyError(name)
        if name not in allowed:
            raise PermissionError

        if rt.repo.http_paused(name):
            raise LifecycleError("HTTP entry point is paused")

    @api.post("/tasks", status_code=201)
    async def create_task(
        body: CreateTask, rt: Runtime, idempotency_key: IdempotencyKey = None
    ) -> Task:
        check_entry(rt, body.agent)
        return await rt.tasks.create(
            **body.model_dump(exclude={"acceptance", "budget"}),
            budget=body.budget,
            acceptance=body.acceptance,
            idempotency_key=idempotency_key,
        )

    @api.get("/tasks")
    async def list_tasks(
        rt: Runtime,
        workspace_id: str | None = None,
        session_id: str | None = None,
        limit: Limit = 100,
        offset: Offset = 0,
    ) -> list[Task]:
        return rt.repo.tasks(
            workspace_id=workspace_id,
            session_id=session_id,
            limit=limit,
            offset=offset,
        )

    @api.get("/tasks/{task_id}")
    async def get_task(task_id: str, rt: Runtime) -> Task:
        return await rt.tasks.get(task_id)

    @api.post("/tasks/{task_id}/runs", status_code=202)
    async def start_run(
        task_id: str, rt: Runtime, idempotency_key: IdempotencyKey = None
    ) -> RunView:
        check_entry(rt, (await rt.tasks.get(task_id)).agent)
        return RunView.model_validate(await rt.runs.start(task_id, idempotency_key=idempotency_key))

    @api.post("/tasks/{task_id}/rerun", status_code=202)
    async def rerun(task_id: str, rt: Runtime, idempotency_key: IdempotencyKey = None) -> RunView:
        check_entry(rt, (await rt.tasks.get(task_id)).agent)
        return RunView.model_validate(
            await rt.tasks.rerun(task_id, idempotency_key=idempotency_key)
        )

    @api.get("/runs")
    async def list_runs(
        rt: Runtime,
        task_id: str | None = None,
        workspace_id: str | None = None,
        status: RunStatus | None = None,
        limit: Limit = 100,
        offset: Offset = 0,
    ) -> list[RunView]:
        return [
            RunView.model_validate(r)
            for r in rt.repo.runs(
                task_id=task_id,
                workspace_id=workspace_id,
                status=status,
                limit=limit,
                offset=offset,
            )
        ]

    @api.get("/runs/{run_id}")
    async def get_run(run_id: str, rt: Runtime) -> RunView:
        return RunView.model_validate(await rt.runs.get(run_id))

    @api.get("/pending")
    async def pending(
        rt: Runtime,
        workspace_id: str | None = None,
        limit: Limit = 100,
        offset: Offset = 0,
    ) -> list[RunView]:
        """Actionable approval and reconciliation requests, excluding waiting parents."""
        return [
            RunView.model_validate(r)
            for r in rt.repo.runs(
                pending=True,
                workspace_id=workspace_id,
                limit=limit,
                offset=offset,
            )
        ]

    @api.get("/runs/{run_id}/pending")
    async def pending_tree(run_id: str, rt: Runtime) -> list[RunView]:
        return [RunView.model_validate(r) for r in await rt.supervisor.pending(run_id)]

    async def join(rt: AgentRuntime, root_id: str):
        try:
            await rt.runs.wait(root_id)
        except Exception:
            logger.exception("Cannot join run %s", root_id)

    def follow(rt: AgentRuntime, run: Run, *, recovering: bool = False) -> RunView:
        # The HTTP client can disconnect without interrupting the child or the parent join.
        if run.root_run_id or recovering:
            app.state.watchers.create_task(join(rt, run.root_run_id or run.id))
        return RunView.model_validate(run)

    @api.post("/runs/{run_id}/resume", status_code=202)
    async def resume(run_id: str, body: Approval, rt: Runtime) -> RunView:
        return follow(rt, await rt.runs.resume(run_id, **body.model_dump()))

    @api.post("/runs/{run_id}/reconcile", status_code=202)
    async def reconcile(run_id: str, body: Receipt, rt: Runtime) -> RunView:
        return follow(rt, await rt.runs.reconcile(run_id, **body.model_dump()))

    @api.post("/runs/{run_id}/recover", status_code=202)
    async def recover(run_id: str, rt: Runtime) -> RunView:
        return follow(rt, await rt.runs.recover(run_id), recovering=True)

    @api.post("/runs/{run_id}/cancel")
    async def cancel(run_id: str, rt: Runtime) -> RunView:
        return follow(rt, await rt.runs.cancel(run_id))

    @api.get("/runs/{run_id}/messages")
    async def messages(run_id: str, rt: Runtime) -> list[AgentMessage]:
        return await rt.supervisor.messages(run_id)

    @api.get("/runs/{run_id}/budget")
    async def tree_budget(run_id: str, rt: Runtime) -> BudgetReport:
        return rt.runs.budget(run_id)

    @api.get("/runs/{run_id}/attempts/{attempt_id}/input")
    async def model_input(
        run_id: str, attempt_id: str, rt: Runtime, response: Response
    ) -> Recording:
        response.headers["Cache-Control"] = "no-store"
        return rt.runs.model_input(run_id, attempt_id)

    @api.post("/runs/{run_id}/replay")
    async def replay_run(
        run_id: str, rt: Runtime, response: Response, from_step_id: str | None = None
    ) -> Replay:
        response.headers["Cache-Control"] = "no-store"
        return rt.runs.replay(run_id, from_step_id=from_step_id)

    @api.get("/runs/{run_id}/trace")
    async def trace(run_id: str, rt: Runtime) -> Trace:
        return rt.observability.trace(run_id)

    @api.get("/runs/{run_id}/usage")
    async def tree_usage(run_id: str, rt: Runtime) -> UsageReport:
        return rt.observability.usage(run_id)

    @api.get("/usage")
    async def usage(rt: Runtime, workspace_id: str | None = None) -> UsageReport:
        return rt.observability.usage(workspace_id=workspace_id)

    @api.get("/metrics")
    async def metrics(rt: Runtime) -> Metrics:
        return rt.observability.metrics()

    @api.get("/runs/{run_id}/events")
    async def events(
        run_id: str, rt: Runtime, after: Offset = 0, tree: bool = False, limit: Limit = 100
    ) -> list[AgentEvent]:
        await rt.runs.get(run_id)
        return rt.events.history(run_id, after=after, tree=tree, limit=limit)

    @api.get(
        "/runs/{run_id}/stream",
        response_class=EventSourceResponse,
        responses={200: {"content": {"text/event-stream": {}}}},
    )
    async def stream(
        run_id: str,
        rt: Runtime,
        last_event_id: Annotated[
            int | None, Header(alias="Last-Event-ID", ge=0, le=2**63 - 1)
        ] = None,
        after: Offset = 0,
        tree: bool = False,
    ):
        await rt.runs.get(run_id)

        async def replay():
            async for event in rt.events.stream(
                run_id, after=max(after, last_event_id or 0), tree=tree
            ):
                yield {
                    "id": str(event.sequence),
                    "event": event.event_type,
                    "data": event.model_dump_json(),
                }

        return EventSourceResponse(replay(), ping=15, send_timeout=30)

    @app.exception_handler(FileExistsError)
    async def exists(request, exc):
        return JSONResponse({"detail": "File already exists"}, 409)

    @app.exception_handler(FileNotFoundError)
    async def no_file(request, exc):
        return JSONResponse({"detail": "File not found"}, 404)

    @app.exception_handler(ValueError)
    async def invalid_value(request, exc):
        return JSONResponse({"detail": "Invalid value or file path"}, 422)

    @app.exception_handler(InvalidEmployee)
    async def invalid_employee(request, exc):
        return JSONResponse({"detail": str(exc)}, 422)

    api.include_router(studio)
    app.include_router(external)
    api.include_router(evaluation_router(check_entry))
    api.include_router(router)
    app.include_router(api)
    if console_dir is not None:
        app.mount("/console", StaticFiles(directory=console_dir, html=True), name="console")
    return app
