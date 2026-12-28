from contextlib import contextmanager
from datetime import timedelta

from qtrade_agent.artifacts.manager import ArtifactDraft, persist
from qtrade_agent.domain.models import (
    Acceptance,
    ApprovalBinding,
    Artifact,
    Attempt,
    AttemptReason,
    Budget,
    Run,
    Step,
    StepType,
    Task,
    TokenUsage,
    ToolFixture,
    WaitingReason,
    new_id,
    now,
)
from qtrade_agent.domain.models import AttemptStatus as A
from qtrade_agent.domain.models import RunStatus as R
from qtrade_agent.domain.models import StepStatus as S
from qtrade_agent.domain.models import TaskStatus as T
from qtrade_agent.kernel.acceptance import check_result
from qtrade_agent.kernel.events import EventBus
from qtrade_agent.kernel.lifecycle.transitions import LifecycleError, transition
from qtrade_agent.memory.manager import recall
from qtrade_agent.persistence.requests import RequestKey
from qtrade_agent.persistence.sqlite import Repository
from qtrade_agent.session.manager import ensure_session, scope


class Lifecycle:
    def __init__(self, repo: Repository, events: EventBus):
        self.repo = repo
        self.events = events

    @contextmanager
    def atomic(self):
        # An employee submission groups task, queued run, request key and event.
        if self.repo.db.in_transaction:
            yield
            return
        with self.repo.transaction():
            yield
        self.events.notify()

    def emit(
        self,
        kind,
        task: Task,
        run: Run | None = None,
        step: Step | None = None,
        attempt: Attempt | None = None,
        **payload,
    ):
        self.repo.append_event(
            event_type=kind,
            task_id=task.id,
            workspace_id=task.workspace_id,
            session_id=task.session_id,
            run_id=run.id if run else None,
            invocation_id=run.invocation_id if run else None,
            step_id=step.id if step else None,
            attempt_id=attempt.id if attempt else None,
            payload=payload,
        )

    def create(
        self,
        agent: str,
        input: str,
        session_id: str | None = None,
        *,
        workspace_id: str | None = None,
        input_artifact_ids: tuple[str, ...] = (),
        parent_step: Step | None = None,
        idempotency_key: str | None = None,
        acceptance: Acceptance | None = None,
        budget: Budget | None = None,
        read_fixtures: tuple[ToolFixture, ...] | None = None,
        evaluation_id: str | None = None,
        case_id: str | None = None,
    ) -> Task:
        with self.atomic():
            workspace_id = ensure_session(self.repo, workspace_id, session_id)
            request = RequestKey.make(
                idempotency_key,
                ("task", workspace_id),
                [
                    agent,
                    input,
                    session_id,
                    input_artifact_ids,
                    acceptance.model_dump() if acceptance else None,
                    *([budget.model_dump(mode="json")] if budget else []),
                ],
            )
            if request and (saved := request.lookup(self.repo, Task)):
                return saved
            if parent_step:
                parent = self.repo.get(Task, self.repo.get(Run, parent_step.run_id).task_id)
                evaluation_id, case_id = parent.evaluation_id, parent.case_id
            task = Task(
                acceptance=acceptance,
                budget=budget,
                read_fixtures=read_fixtures,
                evaluation_id=evaluation_id,
                case_id=case_id,
                parent_run_id=parent_step.run_id if parent_step else None,
                parent_step_id=parent_step.id if parent_step else None,
                agent=agent,
                input=input,
                session_id=session_id,
                workspace_id=workspace_id,
                input_artifact_ids=input_artifact_ids,
            )
            for key in task.input_artifact_ids:
                if self.repo.get(Artifact, key).workspace_id != workspace_id:
                    raise PermissionError("Artifact belongs to a different workspace")
            self.repo.save(task)
            if request:
                request.bind(self.repo, task)
            self.emit("task.created", task)
        return task

    def enqueue(
        self,
        task_id: str,
        snapshot: dict,
        *,
        rerun: bool,
        history_turns: int = 0,
        memory_items: int = 0,
        request: RequestKey | None = None,
        budget: Budget | None = None,
        acceptance: Acceptance | None = None,
    ) -> Run:
        with self.atomic():
            task = self.repo.get(Task, task_id)
            scope(self.repo, task.workspace_id, task.session_id, writable=True)
            if rerun != bool(task.latest_run_id):
                raise LifecycleError("Use start for the first run and rerun for subsequent runs")
            parent = self.repo.get(Run, task.parent_run_id) if task.parent_run_id else None
            limits = parent.budget if parent else Budget.combine(budget, task.budget)
            deadline = parent.deadline_at if parent else None
            if not parent and limits and limits.max_seconds:
                deadline = now() + timedelta(seconds=limits.max_seconds)
            run = Run(
                budget=limits,
                deadline_at=deadline,
                acceptance=tuple(c for c in (acceptance, task.acceptance) if c),
                task_id=task.id,
                parent_run_id=task.parent_run_id,
                parent_step_id=task.parent_step_id,
                root_run_id=(parent.root_run_id or parent.id) if parent else None,
                workspace_id=task.workspace_id,
                memory_snapshot=tuple(
                    recall(
                        self.repo,
                        task.workspace_id,
                        task.agent,
                        task.session_id,
                        task.input,
                        0 if task.evaluation_id else memory_items,
                    )
                ),
                run_no=self.repo.next_ordinal(Run, task_id),
                source_run_id=task.latest_run_id,
                config_snapshot=snapshot,
                history_run_ids=self.repo.recent_runs(task, history_turns),
            )
            task = transition(task, T.ACTIVE, latest_run_id=run.id)
            self.repo.save(task)
            self.repo.save(run)
            if request:
                request.bind(self.repo, run)
            self.emit("task.started", task, run)
            self.emit("run.queued", task, run, run_no=run.run_no)
            if parent:
                self.emit(
                    "delegation.started",
                    self.repo.get(Task, parent.task_id),
                    parent,
                    self.repo.get(Step, task.parent_step_id),
                    agent=task.agent,
                    child_run_id=run.id,
                    child_task_id=task.id,
                )
            if run.memory_snapshot:
                self.emit(
                    "memory.recalled", task, run, memory_ids=[m.id for m in run.memory_snapshot]
                )
        return run

    def invoke(self, run_id: str, mode: str, decisions: dict[str, bool] | None = None) -> Run:
        with self.atomic():
            run = self.repo.get(Run, run_id)
            task = self.repo.get(Task, run.task_id)
            fields = {
                "invocation_id": new_id(),
                "started_at": run.started_at or now(),
                "waiting_reason": None,
                "waiting_payload": {},
                "decisions": decisions or run.decisions,
            }
            if mode == "recover" and run.status == R.RUNNING:
                run = run.model_copy(update=fields)
            else:
                run = transition(run, R.RUNNING, **fields)
            self.repo.save(run)
            self.emit(
                {
                    "start": "run.started",
                    "join": "run.resumed",
                    "resume": "run.resumed",
                    "recover": "run.recovered",
                }[mode],
                task,
                run,
            )
            self.emit("invocation.started", task, run, mode=mode)
        return run

    def pause(self, run_id: str, reason: WaitingReason, payload: dict) -> Run:
        with self.atomic():
            run = transition(
                self.repo.get(Run, run_id),
                R.WAITING,
                waiting_reason=reason,
                waiting_payload=payload,
            )
            task = self.repo.get(Task, run.task_id)
            self.repo.save(run)
            self.emit("invocation.finished", task, run)
            step = self.repo.get(Step, payload["step_id"])
            self.emit(
                "run.waiting",
                task,
                run,
                step,
                reason=reason,
                **{key: value for key, value in payload.items() if key != "step_id"},
            )
        return run

    def issue_approval(
        self, run: Run, step: Step, binding: ApprovalBinding, reason: str | None = None
    ):
        payload = {
            "step_id": step.id,
            "actions": step.input,
            "interrupt_id": binding.interrupt_id,
            "expires_at": binding.expires_at.isoformat(),
            "resource_versions": list(binding.resource_versions),
        }
        with self.atomic():
            if self.repo.get(Run, run.id) != run:
                raise LifecycleError("Pending approval changed")
            self.repo.save(step.model_copy(update={"approval": binding}))
            if reason is None:
                self.pause(run.id, WaitingReason.APPROVAL, payload)
            else:
                payload["renewed_reason"] = reason
                updated = run.model_copy(update={"waiting_payload": payload})
                self.repo.save(updated)
                self.emit(
                    "approval.renewed",
                    self.repo.get(Task, run.task_id),
                    updated,
                    step,
                    previous_id=run.waiting_payload["interrupt_id"],
                    **{k: v for k, v in payload.items() if k != "step_id"},
                )

    def cancelling(self, run_id: str):
        with self.atomic():
            previous = self.repo.get(Run, run_id)
            run = transition(previous, R.CANCELLING, waiting_reason=None, waiting_payload={})
            self.repo.save(run)
            task = self.repo.get(Task, run.task_id)
            self.emit("run.cancelling", task, run)
            if previous.status == R.RUNNING:
                self.emit("invocation.cancel_requested", task, run)

    def finish(self, run_id: str, status: R, *, output=None, error=None) -> Run:
        with self.atomic():
            run = self.repo.get(Run, run_id)
            failures = ()
            if status == R.SUCCEEDED and run.acceptance:
                failures = check_result(self.repo, run, output)
                self.emit(
                    "acceptance.failed" if failures else "acceptance.passed",
                    self.repo.get(Task, run.task_id),
                    run,
                    failures=list(failures),
                )
                if failures:
                    status = R.FAILED
                    error = "Acceptance failed: " + ", ".join(failures)
                    output = None
            run = transition(
                run,
                status,
                finished_at=now(),
                output=output,
                error=error,
                acceptance_failures=failures,
            )
            task = transition(self.repo.get(Task, run.task_id), T(status.value))
            for step in self.repo.list(Step, run_id):
                if step.finished_at:
                    continue
                if status == R.SUCCEEDED:
                    raise LifecycleError("Unfinished steps")
                self._close_open_attempt(task, run, step)
                step = transition(step, S.CANCELLED, finished_at=now())
                self.repo.save(step)
                self.emit("step.cancelled", task, run, step)
            self.repo.save(run)
            self.repo.save(task)
            if run.invocation_id and status != R.CANCELLED:
                self.emit("invocation.finished", task, run)
            if run.parent_run_id:
                parent = self.repo.get(Run, run.parent_run_id)
                self.emit(
                    "delegation.completed",
                    self.repo.get(Task, parent.task_id),
                    parent,
                    self.repo.get(Step, run.parent_step_id),
                    child_run_id=run.id,
                    status=status,
                    agent=task.agent,
                )
            self.emit(f"run.{status}", task, run, error=error)
            self.emit(f"task.{task.status}", task, run)
        return run

    def plan(
        self,
        run: Run,
        key: str,
        kind: StepType,
        name: str,
        data,
        parents: list[str],
        *,
        write: bool = False,
    ) -> Step:
        step_id = f"{run.id}:{key}"
        with self.atomic():
            try:
                step = self.repo.get(Step, step_id)
            except KeyError:
                step = Step(
                    id=step_id,
                    run_id=run.id,
                    name=name,
                    type=kind,
                    input=data,
                    sequence=self.repo.next_ordinal(Step, run.id),
                    depends_on=parents,
                    operation_id=new_id() if write else None,
                )
                self.repo.save(step)
                self.emit(
                    "step.created",
                    self.repo.get(Task, run.task_id),
                    run,
                    step,
                    name=name,
                    type=kind,
                )
            if (step.name, step.type, step.input, bool(step.operation_id)) != (
                name,
                kind,
                data,
                write,
            ):
                raise LifecycleError("Step identity conflicts with saved plan")
        return step

    def begin(
        self, run: Run, step: Step, *, lg_task_id: str, lg_node_attempt: int, lg_checkpoint_id: str
    ) -> Attempt:
        with self.atomic():
            task = self.repo.get(Task, run.task_id)
            previous = self.repo.list(Attempt, step.id)
            reason = AttemptReason.INITIAL
            if previous:
                last = previous[-1]
                if last.invocation_id == run.invocation_id:
                    reason = AttemptReason.RETRY
                elif last.status == A.INTERRUPTED:
                    reason = AttemptReason.RESUME
                else:
                    reason = AttemptReason.RECOVER
            attempt = Attempt(
                provider_started=False if step.type == StepType.MODEL_CALL else None,
                step_id=step.id,
                attempt_no=len(previous) + 1,
                reason=reason,
                invocation_id=run.invocation_id,
                lg_task_id=lg_task_id,
                lg_node_attempt=lg_node_attempt,
                lg_checkpoint_id=lg_checkpoint_id,
            )
            step = transition(step, S.RUNNING)
            self.repo.save(step)
            self.repo.save(attempt)
            self.emit("step.started", task, run, step)
            self.emit(
                "attempt.started",
                task,
                run,
                step,
                attempt,
                reason=reason,
                attempt_no=attempt.attempt_no,
            )
            if step.type == StepType.TOOL_CALL:
                self.emit("tool.started", task, run, step, attempt, name=step.name)
        return attempt

    def context_built(self, run: Run, attempt: Attempt, **stats):
        with self.atomic():
            step = self.repo.get(Step, attempt.step_id)
            task = self.repo.get(Task, run.task_id)
            self.emit("context.built", task, run, step, attempt, **stats)

    def model_completed(self, run: Run, attempt: Attempt, usage: TokenUsage | None):
        # Account for a returned response even if its requested tools later fail validation.
        with self.atomic():
            current = self.repo.get(Run, run.id)
            step = self.repo.get(Step, attempt.step_id)
            task = self.repo.get(Task, run.task_id)
            if usage is not None:
                total = current.usage + usage if current.usage else usage
                self.repo.save(current.model_copy(update={"usage": total}))
                self.repo.save(attempt.model_copy(update={"usage": usage}))
            self.emit(
                "model.completed",
                task,
                run,
                step,
                attempt,
                usage=usage.model_dump() if usage else None,
            )

    def end(self, run: Run, attempt: Attempt, status: A, *, output=None, error=None, retry=False):
        with self.atomic():
            step = self.repo.get(Step, attempt.step_id)
            task = self.repo.get(Task, run.task_id)
            attempt = transition(
                self.repo.get(Attempt, attempt.id), status, error=error, finished_at=now()
            )
            if status == A.SUCCEEDED:
                if isinstance(output, ArtifactDraft):
                    artifact = persist(self, run, output, step, attempt)
                    output = artifact.reference()
                target = S.SUCCEEDED
            elif status in (A.INTERRUPTED, A.UNKNOWN):
                target = S.WAITING
            elif status == A.CANCELLED:
                target = S.CANCELLED
            else:
                target = S.RETRYING if retry else S.FAILED
            done = target in (S.SUCCEEDED, S.FAILED, S.CANCELLED)
            step = transition(step, target, output=output, finished_at=now() if done else None)
            self.repo.save(attempt)
            self.repo.save(step)
            self.emit(f"attempt.{status}", task, run, step, attempt, error=error)
            if step.type == StepType.TOOL_CALL:
                self.emit(
                    "tool.completed",
                    task,
                    run,
                    step,
                    attempt,
                    name=step.name,
                    status=status,
                    duration_ms=attempt.duration_ms,
                )
            if target == S.SUCCEEDED and step.type == StepType.SKILL_LOAD:
                self.emit("skill.loaded", task, run, step, attempt, name=step.input["name"])
            self.emit(f"step.{target}", task, run, step)
        return step.output

    def _close_open_attempt(self, task: Task, run: Run, step: Step):
        for attempt in self.repo.list(Attempt, step.id):
            if attempt.status == A.RUNNING:
                attempt = transition(attempt, A.UNKNOWN, finished_at=now())
                self.repo.save(attempt)
                self.emit("attempt.unknown", task, run, step, attempt)
                if step.type == StepType.TOOL_CALL:
                    self.emit(
                        "tool.completed",
                        task,
                        run,
                        step,
                        attempt,
                        name=step.name,
                        status=A.UNKNOWN,
                        duration_ms=attempt.duration_ms,
                    )

    def inspect_interrupted(self, run: Run) -> Step | None:
        """Call only after taking exclusive ownership of the runtime directory."""
        with self.atomic():
            task = self.repo.get(Task, run.task_id)
            for step in self.repo.list(Step, run.id):
                if step.status == S.RUNNING:
                    self._close_open_attempt(task, run, step)
                    step = transition(step, S.WAITING if step.operation_id else S.RETRYING)
                    self.repo.save(step)
                    self.emit(f"step.{step.status}", task, run, step)
                if step.operation_id and step.status == S.WAITING:
                    return step
        return None

    def reconcile(self, run: Run, step: Step, output):
        with self.atomic():
            step = transition(step, S.SUCCEEDED, output=output, finished_at=now())
            self.repo.save(step)
            task = self.repo.get(Task, run.task_id)
            self.emit("operation.reconciled", task, run, step, operation_id=step.operation_id)
            self.emit("step.succeeded", task, run, step)
