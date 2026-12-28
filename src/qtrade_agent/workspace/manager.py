"""Workspace file operations rooted at directory descriptors on POSIX with Windows fallback."""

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

_HAS_DIR_FD = os.name != "nt" and hasattr(os, "O_DIRECTORY") and hasattr(os, "O_NOFOLLOW")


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


def _is_reparse_link(path: Path) -> bool:
    return path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction())


def _directory_windows(root: Path, parts: list[str], *, create: bool = False) -> Path:
    base = root.resolve()
    current = base
    for part in parts:
        current = current / part
        try:
            info = os.lstat(current)
        except FileNotFoundError:
            if not create:
                raise
            try:
                os.mkdir(current)
            except FileExistsError:
                pass
            info = os.lstat(current)
        if stat.S_ISLNK(info.st_mode) or _is_reparse_link(current):
            raise OSError(f"Refusing to traverse symlink or junction: {current}")
        if not stat.S_ISDIR(info.st_mode):
            raise NotADirectoryError(str(current))
    if not current.resolve().is_relative_to(base):
        raise OSError(f"Path escapes workspace root: {current}")
    return current


def _read_posix(root: Path, parts: list[str]) -> bytes:
    with _directory(root, parts[:-1]) as parent:
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError("Expected a regular workspace file")
            return stream.read()


def _read_windows(root: Path, parts: list[str]) -> bytes:
    parent = _directory_windows(root, parts[:-1])
    target = parent / parts[-1]
    info = os.lstat(target)
    if stat.S_ISLNK(info.st_mode) or _is_reparse_link(target):
        raise OSError(f"Refusing to read symlink: {target}")
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("Expected a regular workspace file")
    with target.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        if not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1:
            raise ValueError("Expected a regular workspace file")
        return stream.read()


def _read(root: Path, parts: list[str]) -> bytes:
    if _HAS_DIR_FD:
        return _read_posix(root, parts)
    return _read_windows(root, parts)


def _write_posix(root: Path, parts: list[str], data: bytes, overwrite: bool):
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


def _write_windows(root: Path, parts: list[str], data: bytes, overwrite: bool):
    parent = _directory_windows(root, parts[:-1], create=True)
    target = parent / parts[-1]
    try:
        info = os.lstat(target)
    except FileNotFoundError:
        info = None
    if info is not None:
        if stat.S_ISLNK(info.st_mode) or _is_reparse_link(target):
            raise OSError(f"Refusing to write through symlink: {target}")
        if not overwrite:
            raise FileExistsError(str(target))
    temp = parent / (".pending-" + new_id())
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0)
    fd = os.open(temp, flags, 0o600)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(fd)
        if overwrite:
            os.replace(temp, target)
        else:
            os.link(temp, target)
    finally:
        try:
            os.unlink(temp)
        except FileNotFoundError:
            pass


def _write(root: Path, parts: list[str], data: bytes, overwrite: bool):
    if _HAS_DIR_FD:
        _write_posix(root, parts, data, overwrite)
    else:
        _write_windows(root, parts, data, overwrite)


def _list_posix(root: Path, parts: list[str], prefix: str = "") -> list[str]:
    result = []
    with _directory(root, parts) as fd, os.scandir(fd) as entries:
        for entry in entries:
            if entry.is_dir(follow_symlinks=False):
                result.extend(_list_posix(root, [*parts, entry.name], prefix + entry.name + "/"))
            elif entry.is_file(follow_symlinks=False) and not entry.name.startswith(".pending-"):
                result.append(prefix + entry.name)
    return sorted(result)


def _list_windows(root: Path, parts: list[str], prefix: str = "") -> list[str]:
    result = []
    directory = _directory_windows(root, parts)
    with os.scandir(directory) as entries:
        for entry in entries:
            if entry.is_symlink() or (hasattr(entry, "is_junction") and entry.is_junction()):
                continue
            if entry.is_dir(follow_symlinks=False):
                result.extend(_list_windows(root, [*parts, entry.name], prefix + entry.name + "/"))
            elif entry.is_file(follow_symlinks=False) and not entry.name.startswith(".pending-"):
                result.append(prefix + entry.name)
    return sorted(result)


def _list(root: Path, parts: list[str], prefix: str = "") -> list[str]:
    if _HAS_DIR_FD:
        return _list_posix(root, parts, prefix)
    return _list_windows(root, parts, prefix)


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
