"""Query the existing ledger without storing or replaying a second set of events."""

from collections.abc import Mapping
from datetime import datetime
from decimal import Decimal
from types import MappingProxyType
from typing import Literal

from qtrade_agent.domain.models import DEFAULT_WORKSPACE, Attempt, Run, RunStatus, Step, Task, now
from qtrade_agent.observability.models import (
    AttemptSpan,
    Bucket,
    Metrics,
    ModelPrice,
    ModelUsage,
    Overview,
    RunSpan,
    StepSpan,
    Trace,
    UsageReport,
)
from qtrade_agent.persistence.sqlite import RUN_TREE, Repository


class Observability:
    def __init__(
        self,
        repo: Repository,
        drivers: Mapping,
        prices: Mapping[tuple[str, str], ModelPrice] | None = None,
    ):
        self.repo = repo
        self.drivers = drivers
        self.prices = MappingProxyType(dict(prices or {}))

    def trace(self, run_id: str) -> Trace:
        def visit(run: Run) -> Trace:
            recorded = {
                k
                for (k,) in self.repo.db.execute(
                    "SELECT attempt_id FROM model_calls WHERE run_id=? AND request IS NOT NULL",
                    (run.id,),
                )
            }
            steps = []
            for step in self.repo.list(Step, run.id):
                span = StepSpan.model_validate(step)
                span.attempts = [
                    AttemptSpan.model_validate(a).model_copy(
                        update={"has_recording": a.id in recorded}
                    )
                    for a in self.repo.list(Attempt, step.id)
                ]
                steps.append(span)
            return Trace(
                **RunSpan.model_validate(run).model_dump(exclude={"duration_ms"}),
                agent=self.repo.get(Task, run.task_id).agent,
                steps=steps,
                children=[visit(c) for c in self.repo.children(run.id)],
            )

        return visit(self.repo.get(Run, run_id))

    def usage(
        self,
        run_id: str | None = None,
        *,
        workspace_id: str | None = None,
    ) -> UsageReport:
        """Include failed attempts with reported tokens. Never sum parent rollups again."""
        prefix = ""
        params = []
        filters = [
            "json_extract(s.body,'$.type')='model_call'",
            "coalesce(json_extract(a.body,'$.provider_started'),1)=1",
            "json_extract(r.body,'$.config_snapshot.agent.spec.model') IS NOT NULL",
        ]
        if run_id is not None:
            self.repo.get(Run, run_id)
            prefix = RUN_TREE
            filters.append("r.id IN (SELECT id FROM tree)")
            params.append(run_id)
        if workspace_id is not None:
            filters.append("coalesce(json_extract(r.body,'$.workspace_id'),?)=?")
            params.extend([DEFAULT_WORKSPACE, workspace_id])
        rows = self.repo.db.execute(
            prefix
            + """
            SELECT json_extract(r.body,'$.config_snapshot.agent.spec.model.provider'),
                   json_extract(r.body,'$.config_snapshot.agent.spec.model.name'),
                   count(*),count(*)-count(json_extract(a.body,'$.usage')),
                   coalesce(sum(json_extract(a.body,'$.usage.input_tokens')),0),
                   coalesce(sum(json_extract(a.body,'$.usage.output_tokens')),0)
            FROM attempts a JOIN steps s ON s.id=a.parent JOIN runs r ON r.id=s.parent
            WHERE """
            + " AND ".join(filters)
            + " GROUP BY 1,2 ORDER BY 1,2",
            params,
        )
        models = []
        for provider, name, calls, missing, inputs, outputs in rows:
            price = self.prices.get((provider, name))
            known = Decimal(0)
            if price is not None:
                known = price.estimate(inputs, outputs)
            models.append(
                ModelUsage(
                    provider=provider,
                    model=name,
                    price=price,
                    calls=calls,
                    missing_usage=missing,
                    input_tokens=inputs,
                    output_tokens=outputs,
                    known_cost_usd=known,
                    estimated_cost_usd=known if price and not missing else None,
                )
            )
        total = sum((m.known_cost_usd for m in models), start=Decimal(0))
        return UsageReport(
            models=models,
            calls=sum(m.calls for m in models),
            missing_usage=sum(m.missing_usage for m in models),
            input_tokens=sum(m.input_tokens for m in models),
            output_tokens=sum(m.output_tokens for m in models),
            known_cost_usd=total,
            estimated_cost_usd=total
            if all(m.estimated_cost_usd is not None for m in models)
            else None,
        )

    def metrics(self) -> Metrics:
        db = self.repo.db
        counts = dict(
            db.execute("SELECT json_extract(body,'$.status'),count(*) FROM runs GROUP BY 1")
        )
        waiting = dict(
            db.execute("""SELECT json_extract(body,'$.waiting_reason'),count(*) FROM runs
            WHERE json_extract(body,'$.status')='waiting' GROUP BY 1""")
        )
        attempts = dict(
            db.execute("SELECT json_extract(body,'$.status'),count(*) FROM attempts GROUP BY 1")
        )
        (duration,) = db.execute("""SELECT avg((julianday(json_extract(body,'$.finished_at'))-
                         julianday(json_extract(body,'$.created_at')))*86400000) FROM runs""").fetchone()
        return Metrics(
            runs={s: counts.get(s, 0) for s in RunStatus},
            waiting=waiting,
            attempts=attempts,
            active_drivers=len(self.drivers),
            mean_duration_ms=round(duration, 2) if duration is not None else None,
        )

    def overview(self, workspace_id: str, period: Literal["24h", "7d", "30d"] = "24h") -> Overview:
        """Compare adjacent rolling periods, grouping each run by its start time."""
        count, width = {"24h": (24, 3600), "7d": (7, 86400), "30d": (30, 86400)}[period]
        end = now()
        start = end.timestamp() - count * width * 2
        points = [
            Bucket(start=datetime.fromtimestamp(start + i * width, end.tzinfo))
            for i in range(count * 2)
        ]
        agents = {}
        rows = self.repo.db.execute(
            """
            SELECT json_extract(r.body,'$.created_at'),json_extract(t.body,'$.agent'),
            json_extract(r.body,'$.status'),json_extract(r.body,'$.config_snapshot.agent.spec.model.provider'),
            json_extract(r.body,'$.config_snapshot.agent.spec.model.name'),
            count(a.id),count(json_extract(a.body,'$.usage')),
            coalesce(sum(json_extract(a.body,'$.usage.input_tokens')),0),
            coalesce(sum(json_extract(a.body,'$.usage.output_tokens')),0)
            FROM runs r JOIN tasks t ON r.parent=t.id
            LEFT JOIN steps s ON s.parent=r.id AND json_extract(s.body,'$.type')='model_call'
            LEFT JOIN attempts a ON a.parent=s.id
                AND coalesce(json_extract(a.body,'$.provider_started'),1)=1
            WHERE coalesce(json_extract(r.body,'$.workspace_id'),?)=?
            AND unixepoch(json_extract(r.body,'$.created_at'))>=?
            GROUP BY r.id""",
            (DEFAULT_WORKSPACE, workspace_id, int(start)),
        )
        for stamp, agent, status, provider, model, calls, known, inputs, outputs in rows:
            index = int((datetime.fromisoformat(stamp).timestamp() - start) // width)
            if not 0 <= index < len(points):
                continue
            point = points[index]
            if index >= count:
                agents[agent] = agents.get(agent, 0) + 1
            point.total += 1
            point.completed += status in ("succeeded", "failed", "cancelled")
            point.succeeded += status == "succeeded"
            point.tokens += inputs + outputs
            if provider and calls and point.cost is not None:
                price = self.prices.get((provider, model))
                if price is None or calls != known:
                    point.cost = None
                else:
                    point.cost += price.estimate(inputs, outputs)
        return Overview(current=points[count:], previous=points[:count], agents=agents)
