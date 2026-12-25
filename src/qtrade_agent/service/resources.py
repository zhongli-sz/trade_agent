"""Console projections and workspace-scoped operator commands."""

from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field

from qtrade_agent.domain.models import (
    DEFAULT_WORKSPACE,
    AgentEvent,
    Artifact,
    MemoryItem,
    Message,
    Session,
    Task,
    TaskStatus,
    Workspace,
)
from qtrade_agent.kernel.runtime import AgentRuntime
from qtrade_agent.observability.models import Overview
from qtrade_agent.service.contracts import Command, Limit, NonBlank, Offset, RunView


async def runtime(request: Request) -> AgentRuntime:
    return request.app.state.runtime


Runtime = Annotated[AgentRuntime, Depends(runtime)]

router = APIRouter()
Name = Annotated[NonBlank, Field(max_length=200)]


class Rename(Command):
    name: Name


class NewSession(Rename):
    workspace_id: str = DEFAULT_WORKSPACE


class Note(Command):
    workspace_id: str
    session_id: NonBlank | None = None
    agent: NonBlank
    key: Name
    value: Annotated[NonBlank, Field(max_length=16384)]
    pinned: bool = False
    tags: tuple[str, ...] = ()
    ttl_seconds: float | None = Field(default=None, gt=0, le=315360000)


class FilePath(Command):
    path: NonBlank


class TextFile(FilePath):
    content: str = Field(max_length=2_000_000)


def download(name: str, data: bytes):
    return Response(
        data,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": "attachment; filename*=UTF-8''" + quote(name, safe=""),
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/workspaces")
async def workspaces(rt: Runtime) -> list[Workspace]:
    return await rt.workspaces.list()


@router.post("/workspaces", status_code=201)
async def create_workspace(body: Rename, rt: Runtime) -> Workspace:
    return await rt.workspaces.create(body.name)


@router.patch("/workspaces/{wid}")
async def rename_workspace(wid: str, body: Rename, rt: Runtime) -> Workspace:
    return await rt.workspaces.rename(wid, body.name)


@router.get("/workspaces/{wid}/files")
async def files(wid: str, rt: Runtime) -> list[str]:
    return await rt.workspaces.files(wid)


@router.post("/workspaces/{wid}/files", status_code=204)
async def create_file(wid: str, body: TextFile, rt: Runtime):
    await rt.workspaces.write(wid, body.path, body.content)


@router.get("/workspaces/{wid}/download")
async def get_file(wid: str, path: str, rt: Runtime):
    return download(path.split("/")[-1], await rt.workspaces.read(wid, path))


@router.get("/sessions")
async def sessions(
    rt: Runtime, workspace_id: str = DEFAULT_WORKSPACE, include_archived: bool = False
) -> list[Session]:
    return await rt.sessions.list(workspace_id, include_archived=include_archived)


@router.post("/sessions", status_code=201)
async def create_session(body: NewSession, rt: Runtime) -> Session:
    return await rt.sessions.create(body.name, workspace_id=body.workspace_id)


@router.patch("/sessions/{sid}")
async def rename_session(sid: str, body: Rename, rt: Runtime) -> Session:
    return await rt.sessions.rename(sid, body.name)


@router.post("/sessions/{sid}/archive")
async def archive_session(sid: str, rt: Runtime) -> Session:
    return await rt.sessions.archive(sid)


@router.post("/sessions/{sid}/restore")
async def restore_session(sid: str, rt: Runtime) -> Session:
    return await rt.sessions.restore(sid)


@router.get("/sessions/{sid}/messages")
async def session_messages(sid: str, rt: Runtime) -> list[Message]:
    return await rt.sessions.messages(sid)


@router.get("/memory")
async def memories(
    rt: Runtime,
    agent: str,
    workspace_id: str,
    session_id: str | None = None,
    query: str = "",
    limit: Limit = 100,
) -> list[MemoryItem]:
    return await rt.memory.search(
        agent, query, workspace_id=workspace_id, session_id=session_id, limit=limit
    )


@router.put("/memory")
async def put_memory(rt: Runtime, body: Note) -> MemoryItem:
    if body.agent not in rt.agents:
        raise KeyError(body.agent)
    return await rt.memory.put(**body.model_dump())


@router.delete("/memory/{item_id}", status_code=204)
async def forget(rt: Runtime, item_id: str, workspace_id: str):
    item = rt.repo.get(MemoryItem, item_id)
    if workspace_id != item.workspace_id:
        raise PermissionError
    await rt.memory.forget(
        item.agent, item.key, workspace_id=workspace_id, session_id=item.session_id
    )


@router.get("/artifacts")
async def artifacts(rt: Runtime, workspace_id: str, run_id: str | None = None) -> list[Artifact]:
    return await rt.artifacts.list(run_id, workspace_id=workspace_id)


@router.get("/artifacts/{key}/download")
async def get_artifact(rt: Runtime, key: str, workspace_id: str):
    artifact = await rt.artifacts.get(key, workspace_id=workspace_id)
    return download(artifact.name, await rt.artifacts.read(key, workspace_id=workspace_id))


@router.post("/artifacts/{key}/checkout", status_code=204)
async def checkout(rt: Runtime, key: str, workspace_id: str, body: FilePath):
    await rt.artifacts.get(key, workspace_id=workspace_id)
    await rt.artifacts.checkout(key, body.path)


class Activity(BaseModel):
    task: Task
    run: RunView | None


@router.get("/activity")
async def activity(
    rt: Runtime,
    workspace_id: str,
    query: str = "",
    status: TaskStatus | None = None,
    agent: str | None = None,
    session_id: str | None = None,
    roots: bool = True,
    limit: Limit = 50,
    offset: Offset = 0,
) -> list[Activity]:
    filters = ["coalesce(json_extract(t.body,'$.workspace_id'),?)=?"]
    params = [DEFAULT_WORKSPACE, workspace_id]
    if session_id is not None:
        filters.append("json_extract(t.body,'$.session_id')=?")
        params.append(session_id)
    if roots:
        filters.append("json_extract(t.body,'$.parent_run_id') IS NULL")
    if status:
        filters.append("json_extract(t.body,'$.status')=?")
        params.append(status)
    if agent:
        filters.append("json_extract(t.body,'$.agent')=?")
        params.append(agent)
    if query:
        filters.append("""instr(lower(t.id || ' ' || json_extract(t.body,'$.input') || ' ' ||
                       json_extract(t.body,'$.agent') || ' ' || coalesce(r.id,'')),lower(?))>0""")
        params.append(query)
    rows = rt.repo.db.execute(
        """SELECT t.body,r.body FROM tasks t
         LEFT JOIN runs r ON r.id=json_extract(t.body,'$.latest_run_id') WHERE """
        + " AND ".join(filters)
        + """ ORDER BY coalesce(json_extract(r.body,'$.created_at'),
         json_extract(t.body,'$.created_at')) DESC,t.rowid DESC LIMIT ? OFFSET ?""",
        [*params, limit, offset],
    )
    return [
        Activity(
            task=Task.model_validate_json(t), run=RunView.model_validate_json(r) if r else None
        )
        for t, r in rows
    ]


@router.get("/events")
async def latest_events(
    rt: Runtime, workspace_id: str, limit: Limit = 100, before: Offset = 2**63 - 1
) -> list[AgentEvent]:
    rows = rt.repo.db.execute(
        """SELECT body FROM events WHERE sequence<?
        AND coalesce(json_extract(body,'$.workspace_id'),?)=? ORDER BY sequence DESC LIMIT ?""",
        (before, DEFAULT_WORKSPACE, workspace_id, limit),
    )
    return [AgentEvent.model_validate_json(row[0]) for row in rows]


@router.get("/overview")
async def overview(
    rt: Runtime, workspace_id: str, period: Literal["24h", "7d", "30d"] = "24h"
) -> Overview:
    return rt.observability.overview(workspace_id, period)
