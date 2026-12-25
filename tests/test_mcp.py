import sys
from pathlib import Path

import httpx
import pytest
from mcp.server.fastmcp import FastMCP

from qtrade_agent import (
    Action,
    AgentRuntime,
    AgentSpec,
    Decision,
    LifecycleError,
    MCPClientManager,
    MCPToolError,
    ModelResponse,
    RunStatus,
    Tool,
    ToolRegistry,
    build_agent,
)

SERVER = str(Path(__file__).parents[1] / "examples/sample_mcp.py")


async def connect(manager, version="1"):
    return await manager.connect_stdio(
        "demo",
        command=sys.executable,
        args=[SERVER],
        read_only={"sample.lookup", "broken"},
        version=version,
    )


async def test_stdio_tool_schema_and_resources():
    tools = ToolRegistry()
    async with MCPClientManager(tools) as manager:
        names = await connect(manager)
        assert set(names) == {"demo__sample_lookup", "demo__save", "demo__broken"}
        lookup = tools["demo__sample_lookup"]
        assert not lookup.write and tools["demo__save"].write
        with pytest.raises(ValueError, match="Invalid arguments"):
            lookup.validate("lookup", {"symbol": "C"})
        assert await lookup.handler({"symbol": "A"}, None) == {"symbol": "A", "value": 12}
        resources = await manager.list_resources("demo")
        resource = await manager.read_resource("demo", str(resources[0].uri))
        assert resource.contents[0].text == "Offline sample data"
        prompts = await manager.list_prompts("demo")
        prompt = await manager.get_prompt("demo", prompts[0].name, {"symbol": "A"})
        assert prompt.messages[0].content.text == "Compare sample A"
        with pytest.raises(MCPToolError) as exc:
            await tools["demo__broken"].handler({}, None)
        assert "internal test detail" not in str(exc.value)
        with pytest.raises(ValueError, match="duplicate"):
            await connect(manager)
    assert not tools


async def test_mcp_collision_does_not_replace_local_registration():
    tools = ToolRegistry()
    existing = Tool(lambda *_: None)
    tools.register("demo__save", existing)
    async with MCPClientManager(tools) as manager:
        with pytest.raises(ValueError, match="Duplicate tool"):
            await connect(manager)
    assert dict(tools) == {"demo__save": existing}


class SaveProvider:
    async def generate(self, request):
        if request.messages[-1]["role"] == "tool":
            return ModelResponse(decision=Decision(answer="done"))
        return ModelResponse(
            decision=Decision(actions=[Action(tool="demo__save", arguments={"note": "demo"})])
        )


async def test_mcp_approval_reopen_and_deduplicate(tmp_path):
    spec = AgentSpec(
        name="writer",
        version="1",
        model={"provider": "mock", "name": "test"},
        instructions="demo",
        tools=["demo__save"],
    )
    tools = ToolRegistry()
    for phase in ("start", "changed", "resume"):
        async with MCPClientManager(tools) as manager:
            await connect(manager, version="2" if phase == "changed" else "1")
            agent = build_agent(spec, providers={"mock": SaveProvider()}, tools=tools)
            assert list(agent.tools) == ["demo__save"]
            async with AgentRuntime.open(tmp_path, {"writer": agent}) as rt:
                if phase == "start":
                    task = await rt.tasks.create("writer", "save")
                    run = await rt.runs.start(task.id)
                    paused = await rt.runs.wait(run.id)
                    assert paused.status == RunStatus.WAITING
                    gate = paused.waiting_payload["interrupt_id"]
                    step = (await rt.steps.list(run.id))[-1]
                    assert step.operation_id and not await rt.attempts.list(step.id)
                elif phase == "changed":
                    with pytest.raises(LifecycleError, match="saved agent"):
                        await rt.runs.resume(run.id, interrupt_id=gate, approved=True)
                else:
                    await rt.runs.resume(run.id, interrupt_id=gate, approved=True)
                    done = await rt.runs.wait(run.id)
                    assert done.output == "done", done.error
                    await rt.runs.resume(run.id, interrupt_id=gate, approved=True)
                    assert len(await rt.attempts.list(step.id)) == 1
                    completed = [
                        e for e in rt.events.history(run.id) if e.event_type == "tool.completed"
                    ]
                    assert len(completed) == 1 and completed[0].payload["status"] == "succeeded"
                    saved = await rt.steps.get(step.id)
                    assert saved.output == {"saved": "demo", "id": step.operation_id}


async def test_streamable_http():
    server = FastMCP("demo", stateless_http=True, json_response=True)

    @server.tool()
    def hello(who: str) -> str:
        return f"hello {who}"

    app = server.streamable_http_app()
    tools = ToolRegistry()
    async with server.session_manager.run(), MCPClientManager(tools, timeout_seconds=3) as manager:
        aliases = await manager.connect_http(
            "http",
            url="http://127.0.0.1:8000/mcp",
            transport=httpx.ASGITransport(app=app),
            read_only={"hello"},
        )
        assert aliases == ("http__hello",)
        result = await tools["http__hello"].handler({"who": "user"}, None)
        assert result == {"result": "hello user"} or result == "hello user"
