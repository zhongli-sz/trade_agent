"""Stable request identities. Save the binding in the transaction creating its target."""

import json
from dataclasses import dataclass
from hashlib import sha256

from qtrade_agent.kernel.lifecycle.transitions import LifecycleError


def fingerprint(value) -> str:
    data = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(data.encode()).hexdigest()


@dataclass(frozen=True)
class RequestKey:
    identity: str
    fingerprint: str

    @classmethod
    def make(cls, key: str | None, scope: tuple, payload) -> "RequestKey | None":
        if key is None:
            return None
        if not isinstance(key, str) or not 1 <= len(key) <= 200 or not key.strip():
            raise ValueError("Invalid Idempotency-Key")
        return cls(fingerprint([scope, key]), fingerprint(payload))

    def lookup(self, repo, model):
        row = repo.db.execute(
            "SELECT fingerprint,target FROM requests WHERE identity=?", (self.identity,)
        ).fetchone()
        if not row:
            return None
        if row[0] != self.fingerprint:
            raise LifecycleError("Idempotency-Key already used for a different request")
        return repo.get(model, row[1])

    def bind(self, repo, record):
        repo.db.execute(
            "INSERT INTO requests(identity,fingerprint,target) VALUES(?,?,?)",
            (self.identity, self.fingerprint, record.id),
        )
