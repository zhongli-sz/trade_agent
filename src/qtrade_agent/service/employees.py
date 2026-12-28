"""Studio commands require operator authentication. Invoke uses a separate system token."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import Field

from qtrade_agent.employees.capabilities import CATALOG
from qtrade_agent.employees.knowledge import Publication
from qtrade_agent.employees.knowledge import Revision as DocumentUpdate
from qtrade_agent.employees.models import Delivery, Employee, Payload, Profile
from qtrade_agent.service.contracts import Command, IdempotencyKey, Limit, NonBlank
from qtrade_agent.service.resources import Runtime

from .documents import parse_document, parse_knowledge

prefix = "/digital-employees"
studio = APIRouter(prefix=prefix, tags=["Digital employees"])
external = APIRouter(prefix="/v1" + prefix, tags=["System integration"])
bearer = HTTPBearer(scheme_name="EmployeeSystem", auto_error=False)


class Revision(Command):
    revision: int = Field(ge=1, strict=True)


class Update(Revision):
    draft: Profile


class Debug(Revision):
    input: Payload


class Client(Command):
    system: NonBlank = Field(max_length=100)


class TestCall(Client):
    version: int = Field(ge=1, strict=True)
    input: Payload


class Grant(Command):
    employee: Employee
    token: str


studio.add_api_route("/knowledge-text", parse_knowledge, methods=["POST"])
studio.add_api_route("/document-text", parse_document, methods=["POST"])
studio.add_api_route("/resume-text", parse_document, methods=["POST"], include_in_schema=False)


@studio.get("")
async def employees(rt: Runtime) -> list[Employee]:
    return rt.employees.list()


@studio.get("/catalog")
async def catalog(rt: Runtime):
    models = rt.employees.models
    labels = {"codex": "Codex CLI", "ollama": "Ollama", "jev": "System One 本地判断"}
    return {
        "default_model": "codex"
        if "codex" in models
        else next((k for k in models if k != "jev"), None),
        "models": {
            "rules": "规则与模板",
            **{k: f"{labels.get(k, k)} · {m.name}" for k, (m, _) in models.items()},
        },
        "mcp_tools": rt.employees.library.mcp,
        "skills": rt.employees.library.methods,
        "rule_tools": {
            k: {"requires": s.requires, "description": s.description} for k, s in CATALOG.items()
        },
    }


@studio.post("", status_code=201)
async def create(rt: Runtime, body: Profile) -> Employee:
    return rt.employees.create(body)


@studio.get("/knowledge")
async def documents(rt: Runtime, summary: bool = False, q: str = ""):
    knowledge = rt.employees.knowledge
    return knowledge.summaries(q.strip()) if summary else knowledge.list()


@studio.post("/knowledge", status_code=201)
async def publish_document(
    rt: Runtime,
    body: Publication,
    key: Annotated[str | None, Query(pattern=r"^[a-zA-Z0-9_-]{1,80}$")] = None,
):
    return rt.employees.knowledge.publish(body, key)


@studio.get("/knowledge/{key}")
async def editions(rt: Runtime, key: str):
    return rt.employees.knowledge.history(key)


@studio.get("/knowledge/{key}/okf")
async def export_okf(rt: Runtime, key: str, version: Annotated[int, Query(ge=1)]):
    return Response(
        rt.employees.knowledge.export_okf(key, version),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="knowledge-okf.zip"'},
    )


@studio.put("/knowledge/{key}")
async def update_document(rt: Runtime, key: str, body: DocumentUpdate):
    return rt.employees.knowledge.publish(body, key, body.version)


@studio.get("/{key}")
async def get(key: str, rt: Runtime) -> Employee:
    return rt.employees.get(key)


@studio.get("/{key}/calls")
async def recent(key: str, rt: Runtime, limit: Limit = 10):
    return list(rt.employees.recent(key, limit))


@studio.put("/{key}/draft")
async def save(key: str, body: Update, rt: Runtime) -> Employee:
    return rt.employees.edit(key, body.revision, body.draft)


@studio.delete("/{key}", status_code=204)
async def remove(
    key: str,
    revision: int,
    rt: Runtime,
    version: Annotated[int | None, Query(ge=1)] = None,
    system: Annotated[list[str] | None, Query()] = None,
):
    rt.employees.delete(key, revision, version=version, systems=tuple(system or ()))
    return Response(status_code=204)


@studio.post("/{key}/debug")
async def debug(
    key: str, body: Debug, rt: Runtime, idempotency_key: IdempotencyKey = None
) -> Delivery:
    return await rt.employees.execute(
        key, body.input, revision=body.revision, idempotency_key=idempotency_key
    )


@studio.post("/{key}/publish")
async def publish(key: str, body: Revision, rt: Runtime) -> Employee:
    return rt.employees.publish(key, body.revision)


@studio.post("/{key}/systems", status_code=201)
async def grant(key: str, body: Client, rt: Runtime, response: Response) -> Grant:
    response.headers["Cache-Control"] = "no-store"
    employee, token = rt.employees.grant(key, body.system)
    return Grant(employee=employee, token=token)


@studio.post("/{key}/systems/rotate")
async def rotate(key: str, body: Client, rt: Runtime, response: Response) -> Grant:
    response.headers["Cache-Control"] = "no-store"
    employee, token = rt.employees.grant(key, body.system, rotate=True)
    return Grant(employee=employee, token=token)


@studio.post("/{key}/systems/revoke")
async def revoke(key: str, body: Client, rt: Runtime) -> Employee:
    return rt.employees.revoke(key, body.system)


@studio.post("/{key}/test")
async def test_release(
    key: str, body: TestCall, rt: Runtime, idempotency_key: IdempotencyKey = None
) -> Delivery:
    return await rt.employees.execute(
        key, body.input, source=body.system, version=body.version, idempotency_key=idempotency_key
    )


@external.post("/{key}/invoke", responses={502: {"model": Delivery}})
async def invoke(
    key: str,
    body: Payload,
    rt: Runtime,
    response: Response,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    idempotency_key: IdempotencyKey = None,
) -> Delivery:
    if not credentials:
        raise HTTPException(401, "Missing system token", headers={"WWW-Authenticate": "Bearer"})
    source = rt.employees.authenticate(key, credentials.credentials)
    delivery = await rt.employees.execute(key, body, source=source, idempotency_key=idempotency_key)
    response.headers["Cache-Control"] = "no-store"
    if delivery.error is not None:
        response.status_code = 502
        return delivery.model_copy(update={"error": "Employee execution failed"})
    return delivery
