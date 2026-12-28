"""Single-owner, transactionally reserved tree budget and provider call recordings."""

import asyncio
import json
from collections.abc import Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from pydantic import BaseModel

from qtrade_agent.domain.models import Attempt, Budget, Run, Task, now
from qtrade_agent.models.base import ModelProvider, ModelRequest, ModelResponse
from qtrade_agent.observability.models import ModelPrice
from qtrade_agent.persistence.sqlite import Repository

if TYPE_CHECKING:
    from qtrade_agent.kernel.lifecycle.manager import Lifecycle


class BudgetExceeded(RuntimeError):
    pass


class BudgetReport(BaseModel):
    root_run_id: str
    limits: Budget | None
    deadline_at: datetime | None
    tokens: int
    cost_usd: Decimal | None
    unconfirmed_calls: int


def report(repo: Repository, run: Run) -> BudgetReport:
    root = run.root_run_id or run.id
    rows = repo.db.execute(
        "SELECT tokens,cost,confirmed FROM model_calls WHERE root_id=?", (root,)
    ).fetchall()
    return BudgetReport(
        root_run_id=root,
        limits=run.budget,
        deadline_at=run.deadline_at,
        tokens=sum(row[0] for row in rows),
        cost_usd=sum((Decimal(row[1]) for row in rows), Decimal(0))
        if all(row[1] is not None for row in rows)
        else None,
        unconfirmed_calls=sum(not row[2] for row in rows),
    )


def remaining(run: Run) -> float | None:
    if not run.deadline_at:
        return None
    seconds = (run.deadline_at - now()).total_seconds()
    if seconds <= 0:
        raise BudgetExceeded("Run tree time budget exceeded")
    return seconds


@asynccontextmanager
async def before_deadline(run: Run):
    try:
        async with asyncio.timeout(remaining(run)):
            yield
    except TimeoutError as exc:
        raise BudgetExceeded("Run tree time budget exceeded") from exc
    remaining(run)


def check(repo, run, tokens=0, cost=Decimal(0)):
    remaining(run)
    limits = run.budget
    if not limits or (limits.max_tokens is None and limits.max_cost_usd is None):
        return
    spent = report(repo, run)
    if limits.max_tokens is not None and spent.tokens + tokens > limits.max_tokens:
        raise BudgetExceeded("Run tree token budget exceeded")
    if limits.max_cost_usd is not None:
        if cost is None or spent.cost_usd is None:
            raise BudgetExceeded("Model price required for cost budget")
        if spent.cost_usd + cost > limits.max_cost_usd:
            raise BudgetExceeded("Run tree cost budget exceeded")


@dataclass
class RecordedProvider:
    """One instance per Attempt. Capture after any employee request transformation."""

    provider: ModelProvider
    lifecycle: "Lifecycle"
    run: Run
    attempt: Attempt
    prices: Mapping[tuple[str, str], ModelPrice]
    capture: bool

    async def generate(self, request: ModelRequest) -> ModelResponse:
        life, run = self.lifecycle, self.run
        repo = life.repo
        payload = {
            "model": request.model.model_dump(mode="json"),
            "messages": request.messages,
            "tools": request.tools,
            "response_schema": request.response_schema,
        }
        body = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        # Conservative local estimate, including schemas and space for the entire reply.
        inputs = len(body.encode("utf-8")) + 32
        outputs = request.model.max_output_tokens
        price = self.prices.get((request.model.provider, request.model.name))
        cost = price.estimate(inputs, outputs) if price else None
        with life.atomic():
            check(repo, run, inputs + outputs, cost)
            repo.db.execute(
                """INSERT INTO model_calls(attempt_id,root_id,run_id,request,tokens,cost)
                   VALUES(?,?,?,?,?,?)""",
                (
                    self.attempt.id,
                    run.root_run_id or run.id,
                    run.id,
                    body if self.capture else None,
                    inputs + outputs,
                    str(cost) if cost is not None else None,
                ),
            )
            self.attempt = self.attempt.model_copy(update={"provider_started": True})
            repo.save(self.attempt)
            life.emit(
                "model.reserved",
                repo.get(Task, run.task_id),
                run,
                attempt=self.attempt,
                estimated_tokens=inputs + outputs,
                captured=self.capture,
            )
        response = ModelResponse.model_validate(await self.provider.generate(request))
        usage = response.usage
        with life.atomic():
            if usage is not None:
                inputs, outputs = usage.input_tokens, usage.output_tokens
                cost = price.estimate(inputs, outputs) if price else None
            repo.db.execute(
                """UPDATE model_calls SET response=?,tokens=?,cost=?,confirmed=?
                   WHERE attempt_id=?""",
                (
                    response.model_dump_json() if self.capture else None,
                    inputs + outputs,
                    str(cost) if cost is not None else None,
                    int(usage is not None),
                    self.attempt.id,
                ),
            )
            life.model_completed(run, self.attempt, usage)
        # The actual bill is durable even when a provider reports an overrun.
        check(repo, run)
        return response
