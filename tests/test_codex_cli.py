import asyncio
import json
import sys
from pathlib import Path

import pytest
from pydantic import BaseModel, ValidationError

from qtrade_agent import (
    AgentRuntime,
    AgentSpec,
    CodexCLIProvider,
    ModelError,
    ModelRequest,
    ModelSpec,
    RunStatus,
    Settings,
    TokenUsage,
    Tool,
    build_agent,
)


def request(name="default"):
    model = ModelSpec(provider="codex", name=name)
    return ModelRequest(model, [{"role": "user", "content": "private question"}], [])


@pytest.fixture
def cli(monkeypatch):
    """Run a small Python subprocess in place of Codex, without credentials or network."""
    spawn = asyncio.create_subprocess_exec
    calls = []

    def install(script, *, expected_schema=None):
        async def start(executable, *args, **kwargs):
            assert executable == "codex" and args[0] == "exec" and args[-1] == "-"
            assert "--json" in args and "--ignore-user-config" in args
            assert args[args.index("--sandbox") + 1] == "read-only"
            assert "private question" not in str(args)
            assert {"QTRADE_API_KEY", "OPENAI_API_KEY", "CODEX_API_KEY"}.isdisjoint(kwargs["env"])
            schema = Path(args[args.index("--output-schema") + 1])
            spec = json.loads(schema.read_text())
            if expected_schema is None:
                assert set(spec["required"]) == {"answer", "actions"}
            else:
                assert spec == expected_schema
            assert "plugins" in args and "remote_plugin" in args
            proc = await spawn(sys.executable, "-c", script, *args, **kwargs)
            calls.append((args, schema, proc))
            return proc

        monkeypatch.setattr(asyncio, "create_subprocess_exec", start)
        return calls

    return install


async def test_codex_decisions_with_approval_and_usage(tmp_path, cli):
    calls = cli("""
import json, sys
payload = json.loads(sys.stdin.read().splitlines()[-1])
messages = payload["messages"]
assert messages[0]["content"] == "研究员" and messages[1]["content"] == "private question"
assert payload["tools"][0]["function"]["name"] == "save"
if messages[-1]["role"] == "tool":
    assert messages[-1]["tool_call_id"] == messages[-2]["tool_calls"][0]["id"]
    assert json.loads(messages[-1]["content"]) == 6
    reply = {"answer": "完成", "actions": []}
else:
    action = {"tool": "save", "arguments": json.dumps({"amount": 6})}
    reply = {"answer": None, "actions": [action]}
print(json.dumps({"type": "item.completed", "item": {"type": "reasoning"}}))
print(json.dumps({"type": "item.completed", "item": {
    "type": "agent_message", "text": json.dumps(reply)}}))
print(json.dumps({"type": "turn.completed", "usage": {
    "input_tokens": 12, "cached_input_tokens": 5, "output_tokens": 3}}))
""")
    writes = []

    class Args(BaseModel):
        amount: int

    async def save(args, key):
        writes.append(key)
        return args["amount"]

    (tmp_path / "role.md").write_text("研究员", encoding="utf-8")
    config = tmp_path / "agent.yaml"
    config.write_text(
        'name: test\nversion: "1"\ninstructions: role.md\ntools: [save]\n'
        "model: {provider: codex, name: test-model, reasoning_effort: medium}\n",
        encoding="utf-8",
    )
    agent = build_agent(
        AgentSpec.load(config),
        tools={"save": Tool(save, write=True, description="save amount", args_schema=Args)},
    )
    assert agent.snapshot()["spec"]["model"]["reasoning_effort"] == "medium"
    async with AgentRuntime.open(tmp_path, {"test": agent}) as rt:
        task = await rt.tasks.create("test", "private question")
        waiting = await rt.runs.wait((await rt.runs.start(task.id)).id)
        assert waiting.status == RunStatus.WAITING and not writes
        await rt.runs.resume(
            waiting.id, interrupt_id=waiting.waiting_payload["interrupt_id"], approved=True
        )
        result = await rt.runs.wait(waiting.id)
        assert result.output == "完成" and len(writes) == 1
        assert result.usage == TokenUsage(input_tokens=24, output_tokens=6)
    assert len(calls) == 2
    for args, schema, _ in calls:
        assert args[args.index("--model") + 1] == "test-model"
        assert args[args.index('model_reasoning_effort="medium"') - 1] == "-c"
        assert not schema.exists()


def output(reply, *, complete=True):
    item = {"type": "agent_message", "text": json.dumps(reply)}
    events = [{"type": "item.completed", "item": item}]
    if complete:
        events.append({"type": "turn.completed"})
    return "\n".join(f"print({json.dumps(event)!r})" for event in events)


async def test_codex_default_model_and_optional_usage(cli, monkeypatch):
    for key in ("QTRADE_API_KEY", "OPENAI_API_KEY", "CODEX_API_KEY"):
        monkeypatch.setenv(key, "private")
    calls = cli(output({"answer": "ok", "actions": []}))
    response = await CodexCLIProvider().generate(request())
    assert response.decision.answer == "ok" and response.usage is None
    assert "--model" not in calls[0][0]
    assert 'model_reasoning_effort="high"' in calls[0][0]


def test_default_provider_and_explicit_registry():
    spec = AgentSpec(name="test", version="1", instructions="role")
    assert spec.model == ModelSpec(provider="codex", name="default")
    assert spec.model.reasoning_effort == "high"
    assert "reasoning_effort" not in ModelSpec(provider="chat", name="test").model_dump()
    assert ModelSpec(name="chosen").provider == "codex"
    assert ModelSpec(provider="codex").name == "default"
    assert isinstance(build_agent(spec).provider, CodexCLIProvider)
    custom = CodexCLIProvider(executable="/custom/codex")
    assert build_agent(spec, providers={"codex": custom}).provider is custom
    with pytest.raises(ValueError, match="Unknown model"):
        build_agent(spec, providers={})
    with pytest.raises(ValidationError):
        ModelSpec(provider="chat")
    with pytest.raises(ValidationError):
        ModelSpec(name=" ")


@pytest.mark.parametrize("effort", ["invalid", "", False])
def test_invalid_reasoning_effort(effort):
    with pytest.raises(ValidationError, match="reasoning_effort"):
        ModelSpec(reasoning_effort=effort)


def test_researcher_uses_yaml_unless_overridden(monkeypatch):
    root = Path(__file__).parents[1]
    monkeypatch.syspath_prepend(str(root))
    from examples.researcher import OfflineProvider, make_agent

    role = AgentSpec.load(root / "agents/researcher/agent.yaml")
    monkeypatch.setenv("QTRADE_CODEX_MODEL", "temporary")
    monkeypatch.delenv("QTRADE_API_KEY", raising=False)
    agent = make_agent(role)
    assert agent.spec.model == role.model and isinstance(agent.provider, CodexCLIProvider)
    role = role.model_copy(update={"model": ModelSpec(reasoning_effort="xhigh")})
    override = make_agent(role, "codex")
    assert override.spec.model.name == "temporary"
    assert override.spec.model.reasoning_effort == "xhigh"
    offline = make_agent(role, "offline")
    assert offline.spec.model.reasoning_effort is None
    assert isinstance(offline.provider, OfflineProvider)
    assert isinstance(make_agent(offline.spec).provider, OfflineProvider)
    with pytest.raises(SystemExit, match="QTRADE_API_KEY"):
        make_agent(role, "chat")


async def test_unavailable_model_reports_setting_without_exposing_cli_output(cli):
    cli("print('model_not_found: private'); raise SystemExit(1)")
    with pytest.raises(ModelError, match="model.name") as error:
        await CodexCLIProvider().generate(request("unavailable"))
    assert "private" not in str(error.value)


@pytest.mark.parametrize(
    "script",
    [
        "import sys; print('private', file=sys.stderr); sys.exit(1)",
        "print('private')",
        output({"answer": "private", "actions": []}, complete=False),
        output({"answer": None, "actions": [{"tool": "save", "arguments": "private"}]}),
        output({"answer": "private", "actions": [{"tool": "save", "arguments": "{}"}]}),
    ],
)
async def test_codex_failures_are_sanitized(cli, script):
    cli(script)
    with pytest.raises(ModelError) as error:
        await CodexCLIProvider().generate(request())
    assert "private" not in str(error.value)


async def test_missing_cli(tmp_path):
    with pytest.raises(ModelError, match="installation"):
        await CodexCLIProvider(executable=tmp_path / "missing").generate(request())


async def test_timeout_reaps_cli_and_removes_schema(cli):
    calls = cli("import time; time.sleep(30)")
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.3):
            await CodexCLIProvider().generate(request())
    [(_, schema, process)] = calls
    assert process.returncode is not None and not schema.exists()


async def test_structured_cli_result_does_not_wait_for_stuck_shutdown(cli):
    schema = {
        "type": "object",
        "properties": {"score": {"type": "integer"}},
        "required": ["score"],
        "additionalProperties": False,
    }
    calls = cli(
        output({"score": 82}) + "\nimport sys, time; sys.stdout.flush(); time.sleep(30)",
        expected_schema=schema,
    )
    prompt = request()
    async with asyncio.timeout(4):
        result = await CodexCLIProvider().generate(
            ModelRequest(prompt.model, prompt.messages, [], response_schema=schema)
        )
    assert json.loads(result.decision.answer) == {"score": 82}
    assert calls[0][2].returncode is not None and not calls[0][1].exists()


@pytest.mark.parametrize("stalls", [False, True])
async def test_codex_employee_uses_one_total_budget(tmp_path, cli, stalls):
    from qtrade_agent.employees.models import Profile

    calls = cli(
        f"import time; time.sleep({30 if stalls else 0.33})\n" + output({"结论": "完成"}),
        expected_schema={
            "type": "object",
            "properties": {"结论": {"type": "string", "description": "判断"}},
            "required": ["结论"],
            "additionalProperties": False,
        },
    )
    provider = CodexCLIProvider(single_attempt=True)
    async with AgentRuntime.open(
        tmp_path,
        {},
        settings=Settings(timeout_seconds=0.25, max_attempts=3),
        employee_models={"codex": (ModelSpec(), provider)},
    ) as rt:
        spec = Profile(
            name="示例",
            department="测试",
            portrait=1,
            model="codex",
            skills=[],
            duties="核实",
            boundaries="只读",
            inputs=[{"name": "内容", "value": "样例"}],
            outputs=[{"name": "结论", "value": "判断"}],
        )
        employee = rt.employees.create(spec)
        result = await rt.employees.execute(employee.id, {"内容": "样例"}, revision=1)
        assert len(calls) == 1 and calls[0][2].returncode is not None
        assert result.model == "codex"
        if stalls:
            assert result.status == "failed" and "0.75" in result.error
            step = (await rt.steps.list(result.run_id))[0]
            attempts = await rt.attempts.list(step.id)
            assert len(attempts) == 1 and attempts[0].status == "timed_out"
        else:
            assert result.result == {"结论": "完成"}


def test_employee_model_discovery_prefers_codex_and_honors_opt_out(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1]))
    from examples import employee_models as demo

    for name in ("CODEX", "OLLAMA", "CHAT"):
        monkeypatch.delenv(f"QTRADE_EMPLOYEE_{name}_MODEL", raising=False)
    monkeypatch.setenv("QTRADE_EMPLOYEE_JEV_MODEL", "")
    monkeypatch.setattr(demo.shutil, "which", lambda name: "/local/" + name)
    models = demo.employee_models()
    assert list(models) == ["codex", "ollama"]
    assert models["codex"][1].single_attempt
    monkeypatch.setenv("QTRADE_EMPLOYEE_CODEX_MODEL", "")
    assert list(demo.employee_models()) == ["ollama"]
    monkeypatch.setenv("QTRADE_EMPLOYEE_OLLAMA_MODEL", "")
    assert not demo.employee_models()
