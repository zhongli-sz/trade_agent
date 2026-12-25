from qtrade_agent.domain.models import (
    Attempt,
    Run,
    Step,
    Task,
)
from qtrade_agent.domain.models import AttemptStatus as A
from qtrade_agent.domain.models import RunStatus as R
from qtrade_agent.domain.models import StepStatus as S
from qtrade_agent.domain.models import TaskStatus as T


class LifecycleError(ValueError):
    """The requested command conflicts with the current lifecycle state."""


# Keep different StrEnum types in separate maps: identically named values compare equal.
ALLOWED = {
    Task: {
        T.CREATED: {T.ACTIVE},
        T.ACTIVE: {T.SUCCEEDED, T.FAILED, T.CANCELLED},
        T.FAILED: {T.ACTIVE},
        T.CANCELLED: {T.ACTIVE},
        T.SUCCEEDED: {T.ACTIVE},
    },
    Run: {
        R.QUEUED: {R.RUNNING, R.CANCELLING},
        R.RUNNING: {R.WAITING, R.SUCCEEDED, R.FAILED, R.CANCELLING},
        R.WAITING: {R.RUNNING, R.CANCELLING},
        R.CANCELLING: {R.CANCELLED},
    },
    Step: {
        S.PENDING: {S.RUNNING, S.SKIPPED, S.CANCELLED},
        S.RUNNING: {S.SUCCEEDED, S.WAITING, S.RETRYING, S.FAILED, S.CANCELLED},
        S.RETRYING: {S.RUNNING, S.CANCELLED, S.FAILED},
        S.WAITING: {S.RUNNING, S.CANCELLED, S.SUCCEEDED, S.FAILED},
    },
    Attempt: {A.RUNNING: set(A) - {A.RUNNING}},
}


def transition(record, status, **changes):
    if type(status) is not type(record.status) or status not in ALLOWED[type(record)].get(
        record.status, ()
    ):
        raise LifecycleError(f"{type(record).__name__}: {record.status} -> {status}")
    return type(record).model_validate({**record.model_dump(), "status": status, **changes})
