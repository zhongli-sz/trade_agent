import json
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

from qtrade_agent import (
    AgentRuntime,
    AgentSpec,
    JevProvider,
    JevQuestion,
    ModelError,
    ModelSpec,
    RunStatus,
    TokenUsage,
    build_agent,
)
from qtrade_agent.employees.models import InvalidEmployee, Profile
from qtrade_agent.models.jev import MODEL

ROOT = Path(__file__).resolve().parents[1]
ROLE = AgentSpec.load(ROOT / "agents/triage/agent.yaml")
PROFILE = Profile.model_validate_json((ROOT / "console/src/studio/jev.json").read_text())


def provider(rows, calls):
    def respond(request):
        assert str(request.url) == "http://127.0.0.1:18661/probabilities"
        assert "authorization" not in request.headers
        calls.append(json.loads(request.content))
        return httpx.Response(200, json={"model": MODEL, "probabilities": rows, "input_tokens": 77})

    return JevProvider(transport=httpx.MockTransport(respond))


async def test_jev_batch():
    calls = []
    answers, usage = await provider([[0.8, 0.2], [0.9, 0.1], [0.2, 0.3, 0.5]], calls).decide(
        {"消息": "查一下订单"},
        [
            JevQuestion(instructions="团队", options=["客服", "技术"]),
            JevQuestion(instructions="明确要求退款", kind="noul"),
            JevQuestion(instructions="紧急程度", kind="score", options=["低", "中", "高"]),
        ],
    )
    assert len(calls) == 1
    assert calls[0]["questions"][1]["options"] == ["no", "yes"]
    assert [a.value for a in answers] == ["客服", 0.1, 1.3]
    assert answers[0].probabilities == {"客服": 0.8, "技术": 0.2}
    assert usage == TokenUsage(input_tokens=77, output_tokens=0)


@pytest.mark.parametrize("rows", [[], [[1]], [[-0.5, 1.5]], [[0.1, 0.2]], [[1, 0], [1, 0]]])
async def test_jev_rejects_invalid_probabilities(rows):
    with pytest.raises(ModelError, match="概率"):
        await provider(rows, []).decide("test", [JevQuestion(instructions="test", kind="noul")])


def test_jev_binding():
    assert isinstance(build_agent(ROLE).provider, JevProvider)
    with pytest.raises(ValueError, match="Unknown model"):
        build_agent(ROLE, providers={})
    with pytest.raises(ValueError, match="single turn"):
        build_agent(ROLE.model_copy(update={"tools": ("write",)}))
    with pytest.raises(ValidationError):
        ModelSpec(choices=["A", "B"])
    with pytest.raises(ValidationError):
        JevQuestion(instructions="test", options=["A", "A"])


@pytest.mark.parametrize("confident", [True, False])
async def test_jev_role_no_fallback(tmp_path, confident):
    calls = []
    local = provider([[0.01, 0.95, 0.04] if confident else [0.4, 0.5, 0.1]], calls)
    agent = build_agent(ROLE, providers={"jev": local})
    async with AgentRuntime.open(tmp_path, {"triage": agent}) as rt:
        task = await rt.tasks.create("triage", "登录失败")
        run = await rt.runs.wait((await rt.runs.start(task.id)).id)
        assert len(calls) == 1
        assert calls[0]["questions"][0]["options"] == list(ROLE.model.choices)
        if confident:
            assert run.output == "技术支持"
            assert run.usage == TokenUsage(input_tokens=77, output_tokens=0)
        else:
            assert run.status == RunStatus.FAILED
            assert "人工复核" in run.error


async def test_jev_employee_rules_and_batch(tmp_path):
    calls = []
    models = {"jev": (ModelSpec(provider="jev", name=MODEL), provider([[0.96, 0.02, 0.02]], calls))}
    async with AgentRuntime.open(tmp_path, {}, employee_models=models) as rt:
        profile = Profile.model_validate(
            {
                **PROFILE.model_dump(),
                "inputs": [*PROFILE.inputs, {"name": "编号", "value": "1"}],
                "outputs": [*PROFILE.outputs, {"name": "编号", "value": "{{编号}}"}],
                "duties": PROFILE.duties + "\n约束：编号 > 10 → 处理团队 = 销售咨询",
            }
        )
        e = rt.employees.create(profile)
        for key, label in [("11", "销售咨询"), ("1", "账单与退款")]:
            result = await rt.employees.execute(
                e.id, {"客户消息": "扣费错误", "编号": key}, revision=e.revision
            )
            assert result.result == {"处理团队": label, "编号": key}
        assert len(calls) == 1
        assert len(calls[0]["questions"]) == 1
        assert "交付要求" not in calls[0]["state"]
        invalid = PROFILE.model_copy(update={"outputs": PROFILE.inputs})
        e = rt.employees.create(invalid)
        with pytest.raises(InvalidEmployee, match="选项"):
            rt.employees.publish(e.id, e.revision)


async def test_jev_transport_error():
    def fail(request):
        raise httpx.ConnectError("private details")

    with pytest.raises(ModelError, match="Docker") as err:
        await JevProvider(transport=httpx.MockTransport(fail)).decide(
            "test", [JevQuestion(instructions="test", kind="noul")]
        )
    assert "private details" not in str(err.value)
