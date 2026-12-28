"""Authenticated endpoints for publishing test data and comparing runs."""

from collections.abc import Callable

from fastapi import APIRouter, Response
from pydantic import Field

from qtrade_agent.domain.models import DEFAULT_WORKSPACE
from qtrade_agent.evaluation.models import (
    Dataset,
    DatasetSpec,
    EvalCase,
    Evaluation,
    Expectations,
    Report,
    ReportInfo,
)
from qtrade_agent.service.contracts import Command, Limit, NonBlank, Offset
from qtrade_agent.service.resources import Runtime


class TraceCase(Command):
    expect: Expectations
    case_id: NonBlank | None = None
    input: NonBlank | None = None
    tags: tuple[NonBlank, ...] = ()


class StartEvaluation(Command):
    dataset_id: NonBlank
    agent: NonBlank
    baseline_id: NonBlank | None = None
    min_pass_rate: float = Field(default=1, ge=0, le=1, strict=True)


def evaluation_router(check_entry: Callable) -> APIRouter:
    router = APIRouter(tags=["Evaluations"])

    @router.post("/runs/{run_id}/eval-case")
    async def regression(run_id: str, body: TraceCase, rt: Runtime, response: Response) -> EvalCase:
        response.headers["Cache-Control"] = "no-store"
        return rt.evaluations.from_trace(
            run_id, expect=body.expect, case_id=body.case_id, input=body.input, tags=body.tags
        )

    @router.post("/datasets", status_code=201)
    async def publish(
        body: DatasetSpec, rt: Runtime, workspace_id: str = DEFAULT_WORKSPACE
    ) -> Dataset:
        return rt.evaluations.publish(body, workspace_id=workspace_id)

    @router.get("/datasets")
    async def datasets(rt: Runtime, workspace_id: str = DEFAULT_WORKSPACE) -> list[Dataset]:
        return rt.evaluations.datasets(workspace_id)

    @router.get("/datasets/{dataset_id}")
    async def dataset(dataset_id: str, rt: Runtime) -> Dataset:
        return rt.evaluations.dataset(dataset_id)

    @router.post("/evaluations", status_code=202)
    async def start_evaluation(body: StartEvaluation, rt: Runtime) -> Evaluation:
        check_entry(rt, body.agent)
        return await rt.evaluations.start(**body.model_dump())

    @router.get("/evaluations")
    async def evaluations(
        rt: Runtime, workspace_id: str = DEFAULT_WORKSPACE, limit: Limit = 50, offset: Offset = 0
    ) -> list[ReportInfo]:
        jobs = rt.evaluations.list(workspace_id, limit=limit, offset=offset)
        return [
            ReportInfo(evaluation=job, summary=rt.evaluations.summarize(job).summary)
            for job in jobs
        ]

    @router.get("/evaluations/{job_id}")
    async def report(job_id: str, rt: Runtime, baseline_id: str | None = None) -> Report:
        return rt.evaluations.report(job_id, baseline_id=baseline_id)

    @router.post("/evaluations/{job_id}/cancel")
    async def cancel_evaluation(job_id: str, rt: Runtime) -> Report:
        return await rt.evaluations.cancel(job_id)

    return router
