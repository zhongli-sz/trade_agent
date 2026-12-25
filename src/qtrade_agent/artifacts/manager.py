"""Immutable artifact versions. Binary content lives outside model and checkpoint data."""

import mimetypes
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

from qtrade_agent.domain.models import Artifact, Attempt, Run, Step, Task

if TYPE_CHECKING:
    from qtrade_agent.kernel.lifecycle.manager import Lifecycle
    from qtrade_agent.workspace.manager import Workspaces


@dataclass(frozen=True)
class ArtifactDraft:
    name: str
    content: bytes | str
    media_type: str | None = None

    def __post_init__(self):
        if (
            not self.name.strip()
            or len(self.name) > 255
            or self.name in (".", "..")
            or any(c in self.name for c in ("/", "\\", "\x00"))
        ):
            raise ValueError("Artifact name must be a file name")
        if not isinstance(self.content, (bytes, str)):
            raise TypeError("Artifact content must be bytes or text")

    def data(self) -> bytes:
        return self.content.encode() if isinstance(self.content, str) else self.content


def persist(
    lifecycle: "Lifecycle",
    run: Run,
    draft: ArtifactDraft,
    step: Step | None = None,
    attempt: Attempt | None = None,
) -> Artifact:
    """Caller owns the same transaction as the success event and step output."""
    media = draft.media_type or mimetypes.guess_type(draft.name)[0] or "application/octet-stream"
    artifact = lifecycle.repo.save_artifact(
        run.id, draft.name, media, draft.data(), step.id if step else None
    )
    lifecycle.emit(
        "artifact.created",
        lifecycle.repo.get(Task, run.task_id),
        run,
        step,
        attempt,
        artifact_id=artifact.id,
        version=artifact.version,
        size=artifact.size,
    )
    return artifact


class Artifacts:
    def __init__(self, lifecycle: "Lifecycle", workspaces: "Workspaces"):
        self.lifecycle = lifecycle
        self.repo = lifecycle.repo
        self.workspaces = workspaces

    async def create(
        self, run_id: str, name: str, content: bytes | str, *, media_type: str | None = None
    ) -> Artifact:
        draft = ArtifactDraft(name, content, media_type)
        with self.lifecycle.atomic():
            return persist(self.lifecycle, self.repo.get(Run, run_id), draft)

    async def publish(
        self, run_id: str, path: str, *, name: str | None = None, media_type: str | None = None
    ) -> Artifact:
        run = self.repo.get(Run, run_id)
        data = await self.workspaces.read(run.workspace_id, path)
        return await self.create(
            run_id, name or PurePosixPath(path).name, data, media_type=media_type
        )

    async def get(self, artifact_id: str, *, workspace_id: str | None = None) -> Artifact:
        artifact = self.repo.get(Artifact, artifact_id)
        if workspace_id is not None and workspace_id != artifact.workspace_id:
            raise PermissionError("Artifact belongs to a different workspace")
        return artifact

    async def read(self, artifact_id: str, *, workspace_id: str | None = None) -> bytes:
        return self.repo.read_artifact(await self.get(artifact_id, workspace_id=workspace_id))

    async def list(
        self,
        run_id: str | None = None,
        *,
        task_id: str | None = None,
        workspace_id: str | None = None,
        name: str | None = None,
    ) -> list[Artifact]:
        return [
            a
            for a in self.repo.list(Artifact, run_id)
            if (task_id is None or task_id == a.task_id)
            and (workspace_id is None or workspace_id == a.workspace_id)
            and (name is None or name == a.name)
        ]

    async def checkout(self, artifact_id: str, path: str, *, overwrite: bool = False):
        artifact = await self.get(artifact_id)
        await self.workspaces.write(
            artifact.workspace_id, path, self.repo.read_artifact(artifact), overwrite=overwrite
        )
