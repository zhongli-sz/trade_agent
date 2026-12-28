import json
import os
from pathlib import Path

import httpx
import pytest
from pydantic import BaseModel, ValidationError

from qtrade_agent import (
    Action,
    AgentRuntime,
    AgentSpec,
    ContextOverflow,
    Decision,
    LifecycleError,
    ModelResponse,
    OpenAICompatibleProvider,
    RunStatus,
    Settings,
    TokenUsage,
    Tool,
    build_agent,
    build_context,
)


class Args(BaseModel):
    number: int


class Script:
    def __init__(self, *decisions):
        self.requests = []
        self.decisions = iter(decisions)

    async def generate(self, request):
        self.requests.append(request)
        return ModelResponse(decision=next(self.decisions))


def spec(*, context=None, instructions="role", tools=("read",)):
    return AgentSpec(
        name="agent",
        version="1",
        instructions=instructions,
        model={"provider": "test", "name": "test-model", "max_output_tokens": 128},
        tools=tools,
        context=context or {},
    )


async def read(args, key):
    return args["number"] + 1


def make(provider, config=None, *, handler=read, approval=False):
    return build_agent(
        config or spec(),
        providers={"test": provider},
        tools={
            "read": Tool(
                handler, requires_approval=approval, description="add one", args_schema=Args
            ),
            "unlisted": Tool(read),
        },
    )


async def run(rt, text="question", session=None, agent="agent"):
    task = await rt.tasks.create(agent, text, session_id=session)
    started = await rt.runs.start(task.id)
    return await rt.runs.wait(started.id)


def test_role_loading_and_binding(tmp_path):
    example = Path(__file__).parents[1] / "agents/researcher/agent.yaml"
    role = AgentSpec.load(example)
    assert "数据研究员" in role.instructions
    assert role.tools == ("lookup_sample",)
    assert role.model.provider == "codex"
    with pytest.raises(ValueError, match="Unknown model"):
        build_agent(role, providers={})
    with pytest.raises(ValueError, match="Missing registered"):
        build_agent(role)
    with pytest.raises(ValidationError):
        spec(tools=("read", "read"))
    with pytest.raises(ValidationError):
        spec(context={"max_tokens": 128})
    root = tmp_path / "agent"
    root.mkdir()
    (tmp_path / "private.md").write_text("private")
    illegal_names = ["../private.md"]
    try:
        (root / "link.md").symlink_to(tmp_path / "private.md")
    except OSError as exc:
        if not (os.name == "nt" and getattr(exc, "winerror", None) == 1314):
            raise
    else:
        illegal_names.append("link.md")
    duplicate = root / "duplicate.yaml"
    duplicate.write_text("tools: []\ntools: [read]\n")
    with pytest.raises(ValueError, match="Duplicate key"):
        AgentSpec.load(duplicate)
    for name in illegal_names:
        path = root / "agent.yaml"
        path.write_text(f"instructions: {name}")
        with pytest.raises(ValueError, match="inside"):
            AgentSpec.load(path)


def test_openai_compatible_config_and_auto_binding(tmp_path, monkeypatch):
    root = tmp_path / "openai_role"
    root.mkdir()
    (root / "instructions.md").write_text("你是一个助手。", encoding="utf-8")
    config = root / "agent.yaml"
    config.write_text(
        "name: api-agent\n"
        'version: "1.0"\n'
        "instructions: instructions.md\n"
        "model:\n"
        "  provider: openai\n"
        "  name: gpt-4.1-mini\n"
        "  base_url: https://example.com/v1\n"
        "  api_key_env: CUSTOM_LLM_KEY\n"
        "  temperature: 0.3\n"
        "  max_output_tokens: 512\n",
        encoding="utf-8",
    )
    role = AgentSpec.load(config)
    assert role.model.provider == "openai"
    assert role.model.base_url == "https://example.com/v1"
    assert role.model.api_key_env == "CUSTOM_LLM_KEY"

    monkeypatch.delenv("CUSTOM_LLM_KEY", raising=False)
    with pytest.raises(ValueError, match="CUSTOM_LLM_KEY"):
        build_agent(role)
    with pytest.raises(ValueError, match="Unknown model provider"):
        build_agent(role, providers={})

    secret = "sk-secret-do-not-leak"
    monkeypatch.setenv("CUSTOM_LLM_KEY", secret)
    agent = build_agent(role)
    assert isinstance(agent.provider, OpenAICompatibleProvider)
    assert agent.provider._url == "https://example.com/v1/chat/completions"
    snapshot = agent.snapshot()
    assert snapshot["spec"]["model"]["base_url"] == "https://example.com/v1"
    assert snapshot["spec"]["model"]["api_key_env"] == "CUSTOM_LLM_KEY"
    assert secret not in json.dumps(snapshot)

    # Fallback to default env vars when api_key_env / base_url are omitted
    monkeypatch.delenv("QTRADE_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", secret)
    monkeypatch.delenv("QTRADE_BASE_URL", raising=False)
    minimal = AgentSpec(
        name="minimal",
        version="1",
        instructions="review",
        model={"provider": "openai_compatible", "name": "deepseek-chat"},
    )
    minimal_agent = build_agent(minimal)
    assert isinstance(minimal_agent.provider, OpenAICompatibleProvider)
    assert minimal_agent.provider._url == "https://api.openai.com/v1/chat/completions"

    with pytest.raises(ValidationError):
        AgentSpec(
            name="bad",
            version="1",
            instructions="review",
            model={"provider": "openai", "name": "m", "base_url": "ftp://invalid"},
        )
    with pytest.raises(ValidationError):
        AgentSpec(
            name="bad",
            version="1",
            instructions="review",
            model={"provider": "openai", "name": "m", "api_key_env": "bad key"},
        )


async def test_http_provider_parallel_round_trip_and_usage(tmp_path):
    payloads = []
    key = "private-test-value"

    def respond(request):
        assert request.headers["authorization"] == f"Bearer {key}"
        assert request.url.path == "/v1/chat/completions"
        payloads.append(json.loads(request.content))
        if len(payloads) == 1:
            return httpx.Response(429, text=key)
        if len(payloads) == 2:
            message = {
                "tool_calls": [
                    {
                        "id": f"item_{i}",
                        "type": "function",
                        "function": {"name": "read", "arguments": json.dumps({"number": i})},
                    }
                    for i in (1, 2)
                ]
            }
        else:
            message = {"content": "done"}
        reason = "tool_calls" if "tool_calls" in message else "stop"
        return httpx.Response(
            200,
            json={
                "choices": [{"message": message, "finish_reason": reason}],
                "usage": {"prompt_tokens": 20, "completion_tokens": 5},
            },
        )

    provider = OpenAICompatibleProvider(api_key=key, transport=httpx.MockTransport(respond))
    async with AgentRuntime.open(
        tmp_path, {"agent": make(provider)}, settings=Settings(retry_delay=0)
    ) as rt:
        result = await run(rt)
        assert result.output == "done", result.error
        assert result.usage == TokenUsage(input_tokens=40, output_tokens=10)
        assert len(payloads) == 3 and payloads[0] == payloads[1]
        request = payloads[0]
        assert request["max_completion_tokens"] == 128
        assert len(request["tools"]) == 1
        assert request["tools"][0]["function"]["parameters"]["additionalProperties"] is False
        messages = payloads[-1]["messages"]
        assert [m["role"] for m in messages] == ["system", "user", "assistant", "tool", "tool"]
        assert messages[0]["content"] == "role"
        by_id = {m["tool_call_id"]: json.loads(m["content"]) for m in messages[-2:]}
        assert by_id == {"item_1": 2, "item_2": 3}
        assert {item["id"] for item in messages[2]["tool_calls"]} == set(by_id)
        first = (await rt.steps.list(result.id))[0]
        failed, ok = await rt.attempts.list(first.id)
        assert failed.usage is None and ok.usage == TokenUsage(input_tokens=20, output_tokens=5)
        events = rt.events.history(result.id)
        assert sum(e.event_type == "context.built" for e in events) == 3
        assert sum(e.event_type == "model.completed" for e in events) == 2
        assert key not in str(events) + result.model_dump_json() + str(failed)


@pytest.mark.parametrize(
    "action",
    [
        Action(tool="unlisted"),
        Action(tool="read", arguments={"number": "1"}),
        Action(tool="read", arguments={"number": 1, "extra": 1}),
    ],
)
async def test_reject_entire_batch_before_any_tool(tmp_path, action):
    async def forbidden(args, key):
        pytest.fail("action executed before validating all actions")

    provider = Script(Decision(actions=[Action(tool="read", arguments={"number": 1}), action]))
    async with AgentRuntime.open(tmp_path, {"agent": make(provider, handler=forbidden)}) as rt:
        result = await run(rt)
        assert result.status == RunStatus.FAILED
        assert len(await rt.steps.list(result.id)) == 1


@pytest.mark.parametrize(
    "code,body",
    [
        (401, {"error": "key"}),
        (200, {"choices": [{"message": {"content": "incomplete"}, "finish_reason": "length"}]}),
        (
            200,
            {
                "choices": [
                    {
                        "message": {
                            "tool_calls": [
                                {
                                    "type": "function",
                                    "id": "a",
                                    "function": {"name": "read", "arguments": "bad-json"},
                                }
                            ]
                        },
                        "finish_reason": "tool_calls",
                    }
                ]
            },
        ),
    ],
)
async def test_bad_http_response_is_sanitized_and_not_retried(tmp_path, code, body):
    provider = OpenAICompatibleProvider(
        api_key="secret", transport=httpx.MockTransport(lambda req: httpx.Response(code, json=body))
    )
    async with AgentRuntime.open(tmp_path, {"agent": make(provider)}) as rt:
        result = await run(rt)
        assert result.status == RunStatus.FAILED
        assert "ModelError" in result.error and "bad-json" not in result.error
        assert len([e for e in rt.events.history() if e.event_type == "attempt.started"]) == 1


async def test_history_scope_and_resume_frozen_across_restart(tmp_path):
    config = spec(context={"history_turns": 2})
    tool_call = Decision(actions=[Action(tool="read", arguments={"number": 1})])
    service = Script(
        Decision(answer="prior"),
        Decision(answer="other session"),
        Decision(answer="other role"),
        tool_call,
        Decision(answer="later"),
    )
    agent = make(service, config, approval=True)
    async with AgentRuntime.open(tmp_path, {"agent": agent, "second": agent}) as rt:
        first = await run(rt, "earlier", "shared")
        await run(rt, "private", "private")
        await run(rt, "second", "shared", agent="second")
        paused = await run(rt, "current", "shared")
        assert paused.history_run_ids == (first.id,)
        await run(rt, "new", "shared")
    gate = paused.waiting_payload["interrupt_id"]
    changed = make(
        service, spec(instructions="different", context={"history_turns": 2}), approval=True
    )
    async with AgentRuntime.open(tmp_path, {"agent": changed}) as rt:
        with pytest.raises(LifecycleError, match="saved agent"):
            await rt.runs.resume(paused.id, interrupt_id=gate, approved=True)
    resumed = Script(Decision(answer="finished"))
    async with AgentRuntime.open(tmp_path, {"agent": make(resumed, config, approval=True)}) as rt:
        await rt.runs.resume(paused.id, interrupt_id=gate, approved=True)
        assert (await rt.runs.wait(paused.id)).output == "finished"
        messages = resumed.requests[0].messages
        assert [m["content"] for m in messages[:4]] == ["role", "earlier", "prior", "current"]
        assert [m["role"] for m in messages[4:]] == ["assistant", "tool"]


def test_budget_atomic_history_and_tool_groups():
    agent = make(Script(), spec(context={"history_turns": 3, "tool_rounds": 2, "max_tokens": 1600}))
    obs = [
        {
            "round": n,
            "call_id": f"c_{n}_{i}",
            "tool": "read",
            "arguments": {"number": i},
            "result": ("a" * 2000 if n == 1 else i),
        }
        for n in (1, 2)
        for i in (1, 2)
    ]
    prompt = build_context(agent, "current", [("a", "b" * 2000), ("recent", "answer")], obs)
    assert prompt.estimated_tokens + 128 <= 1600
    assert prompt.dropped_turns == prompt.dropped_rounds == 1
    assert [m["role"] for m in prompt.request.messages] == [
        "system",
        "user",
        "assistant",
        "user",
        "assistant",
        "tool",
        "tool",
    ]
    with pytest.raises(ContextOverflow, match="Latest"):
        build_context(agent, "current", [], obs[:2])


async def test_oversize_fails_without_sending_request(tmp_path):
    provider = Script()
    async with AgentRuntime.open(tmp_path, {"agent": make(provider)}) as rt:
        result = await run(rt, "大" * 20000)
        assert result.status == RunStatus.FAILED and "ContextOverflow" in result.error
        assert not provider.requests


async def test_history_opt_in_latest_answer_and_rerun(tmp_path):
    service = Script(*[Decision(answer=str(i)) for i in range(5)])
    config = spec(context={"history_turns": 1}, tools=())
    async with AgentRuntime.open(tmp_path, {"agent": make(service, config)}) as rt:
        prior = await run(rt, "first", "s")
        rerun = await rt.tasks.rerun(prior.task_id)
        assert (await rt.runs.wait(rerun.id)).history_run_ids == ()
        current = await run(rt, "second", "s")
        assert current.history_run_ids == (rerun.id,)
        without_session = await run(rt, "third")
        assert without_session.history_run_ids == ()
    async with AgentRuntime.open(tmp_path, {"agent": make(service, spec(tools=()))}) as rt:
        disabled = await run(rt, "fourth", "s")
        assert disabled.history_run_ids == () and disabled.output == "4"
        assert service.requests[-1].tools == []


async def test_model_write_requires_review(tmp_path):
    receipts = []

    async def write(args, key):
        receipts.append(key)
        return "ok"

    provider = Script(
        Decision(actions=[Action(tool="save", arguments={"number": 1})]), Decision(answer="done")
    )
    agent = build_agent(
        spec(tools=("save",)),
        providers={"test": provider},
        tools={"save": Tool(write, write=True, description="save", args_schema=Args)},
    )
    async with AgentRuntime.open(tmp_path, {"agent": agent}) as rt:
        waiting = await run(rt)
        assert waiting.status == RunStatus.WAITING and not receipts
        await rt.runs.resume(
            waiting.id, interrupt_id=waiting.waiting_payload["interrupt_id"], approved=True
        )
        assert (await rt.runs.wait(waiting.id)).output == "done"
        assert len(receipts) == 1 and receipts[0]
        assert provider.requests[-1].messages[-1]["tool_call_id"] == "call_1_0"
