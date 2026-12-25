"""Workspace file operations rooted at directory descriptors on macOS and Linux."""

from __future__ import annotations

import asyncio
import os
import stat
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

from qtrade_agent.domain.models import Workspace, new_id

if TYPE_CHECKING:
    from qtrade_agent.kernel.lifecycle.manager import Lifecycle


def _parts(path: str) -> list[str]:
    parts = path.split("/")
    if (
        "\\" in path
        or "\x00" in path
        or any(part in ("", ".", "..") or part.startswith(".pending-") for part in parts)
    ):
        raise ValueError("Expected a relative workspace path without traversal")
    return parts


@contextmanager
def _directory(root: Path, parts: list[str], *, create: bool = False):
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(root, flags)
    try:
        for part in parts:
            if create:
                try:
                    os.mkdir(part, mode=0o700, dir_fd=fd)
                except FileExistsError:
                    pass
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def _read(root: Path, parts: list[str]) -> bytes:
    with _directory(root, parts[:-1]) as parent:
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError("Expected a regular workspace file")
            return stream.read()


def _write(root: Path, parts: list[str], data: bytes, overwrite: bool):
    with _directory(root, parts[:-1], create=True) as parent:
        temp = ".pending-" + new_id()
        fd = os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=parent)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(fd)
            if overwrite:
                os.replace(temp, parts[-1], src_dir_fd=parent, dst_dir_fd=parent)
            else:
                os.link(
                    temp, parts[-1], src_dir_fd=parent, dst_dir_fd=parent, follow_symlinks=False
                )
        finally:
            try:
                os.unlink(temp, dir_fd=parent)
            except FileNotFoundError:
                pass


def _list(root: Path, parts: list[str], prefix: str = "") -> list[str]:
    result = []
    with _directory(root, parts) as fd, os.scandir(fd) as entries:
        for entry in entries:
            if entry.is_dir(follow_symlinks=False):
                result.extend(_list(root, [*parts, entry.name], prefix + entry.name + "/"))
            elif entry.is_file(follow_symlinks=False) and not entry.name.startswith(".pending-"):
                result.append(prefix + entry.name)
    return sorted(result)


class Workspaces:
    def __init__(self, lifecycle: Lifecycle):
        self.lifecycle = lifecycle
        self.repo = lifecycle.repo

    async def create(self, name: str) -> Workspace:
        workspace = Workspace(name=name.strip())
        with self.lifecycle.atomic():
            self.repo.save(workspace)
            self.repo.append_event(event_type="workspace.created", workspace_id=workspace.id)
        return workspace

    async def get(self, workspace_id: str) -> Workspace:
        return self.repo.get(Workspace, workspace_id)

    async def list(self) -> list[Workspace]:
        return self.repo.list(Workspace)

    async def rename(self, workspace_id: str, name: str) -> Workspace:
        old = await self.get(workspace_id)
        updated = Workspace.model_validate({**old.model_dump(), "name": name.strip()})
        with self.lifecycle.atomic():
            self.repo.save(updated)
            self.repo.append_event(event_type="workspace.renamed", workspace_id=workspace_id)
        return updated

    def _base(self, workspace_id: str) -> list[str]:
        workspace = self.repo.get(Workspace, workspace_id)
        return ["workspaces", *_parts(workspace.id), "files"]

    async def write(
        self, workspace_id: str, path: str, content: bytes | str, *, overwrite: bool = False
    ):
        data = content.encode() if isinstance(content, str) else content
        parts = self._base(workspace_id) + _parts(path)
        await asyncio.to_thread(_write, self.repo.root, parts, data, overwrite)

    async def read(self, workspace_id: str, path: str) -> bytes:
        return await asyncio.to_thread(
            _read, self.repo.root, self._base(workspace_id) + _parts(path)
        )

    async def files(self, workspace_id: str) -> list[str]:
        try:
            return await asyncio.to_thread(_list, self.repo.root, self._base(workspace_id))
        except FileNotFoundError:
            return []
