import json
from pathlib import Path

import httpx
import pytest

from qtrade_agent import Action, AgentRuntime, Decision, Governance, ModelResponse, ModelSpec
from qtrade_agent.employees.models import InvalidEmployee, Profile
from qtrade_agent.service import create_app

ROOT = Path(__file__).parents[1]
URL = "/v1/digital-employees"
DRAFT = {
    "name": "分析员",
    "department": "研究部",
    "duties": "比较样本",
    "boundaries": "只读",
    "model": "test",
    "portrait": 1,
    "skills": [],
    "inputs": [{"name": "问题", "value": "比较 A 和 B"}],
    "outputs": [{"name": "回答", "value": "给出差值"}],
}


class Analyst:
    async def generate(self, request):
        results = [json.loads(m["content"]) for m in request.messages if m["role"] == "tool"]
        tools = {t["function"]["name"] for t in request.tools}
        if "difference" not in tools:
            assert tools == {"demo__sample_lookup"}
            if results:
                return ModelResponse(
                    decision=Decision(answer=json.dumps({"回答": str(results[0]["value"])}))
                )
            return ModelResponse(
                decision=Decision(
                    actions=[Action(tool="demo__sample_lookup", arguments={"symbol": "A"})]
                )
            )
        assert "已激活技能 sample-comparison" in request.messages[0]["content"]
        assert tools == {"demo__sample_lookup", "difference", "read_skill_resource"}
        if not results:
            actions = [
                Action(
                    tool="read_skill_resource",
                    arguments={"name": "sample-comparison", "path": "references/method.md"},
                )
            ]
        elif len(results) == 1:
            actions = [
                Action(tool="demo__sample_lookup", arguments={"symbol": x}) for x in ("A", "B")
            ]
        elif len(results) == 3:
            actions = [
                Action(
                    tool="difference",
                    arguments={"a": results[1]["value"], "b": results[2]["value"]},
                )
            ]
        else:
            return ModelResponse(decision=Decision(answer=json.dumps({"回答": str(results[3])})))
        return ModelResponse(decision=Decision(actions=actions))


MODELS = {"test": (ModelSpec(provider="test", name="offline"), Analyst())}


async def test_employee_library_mcp_and_skill(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT))
    from examples.capabilities import sample_capabilities

    app = create_app(
        tmp_path,
        {},
        api_key="operator",
        employee_models=MODELS,
        employee_capabilities=sample_capabilities,
    )
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={"Authorization": "Bearer operator"},
        ) as c,
    ):
        catalog = (await c.get(URL + "/catalog")).json()
        assert set(catalog["mcp_tools"]) == {"demo__sample_lookup", "demo__save"}
        assert catalog["mcp_tools"]["demo__save"]["reason"]
        assert catalog["mcp_tools"]["demo__sample_lookup"]["required"] == ["symbol"]
        assert catalog["skills"]["sample-comparison"]["requires"] == [
            "demo__sample_lookup",
            "difference",
        ]
        assert "金额核对" in catalog["rule_tools"] and "金额核对" not in catalog["skills"]
        emp = (await c.post(URL, json={**DRAFT, "agent_skills": ["sample-comparison"]})).json()
        path = URL + "/" + emp["id"]
        assert (await c.post(path + "/publish", json={"revision": 1})).is_success
        await c.post(path + "/systems", json={"system": "QA"})
        await c.put(
            path + "/draft",
            json={"revision": 1, "draft": {**DRAFT, "mcp_tools": ["demo__sample_lookup"]}},
        )
        debug = (await c.post(path + "/debug", json={"revision": 2, "input": {"问题": "A"}})).json()
        assert debug["result"] == {"回答": "12"}, debug
        test = (
            await c.post(
                path + "/test", json={"version": 1, "system": "QA", "input": {"问题": "比较"}}
            )
        ).json()
        assert test["result"] == {"回答": "6"}, test
        trace = (await c.get("/v1/runs/" + test["run_id"] + "/trace")).json()
        assert sum(step["name"] == "demo__sample_lookup" for step in trace["steps"]) == 2
        assert any(step["name"] == "load_skill" for step in trace["steps"])
        for invalid in (
            {"mcp_tools": ["demo__save"]},
            {"mcp_tools": ["difference"]},
            {"agent_skills": ["unknown"]},
            {"mcp_tools": ["demo__sample_lookup"], "model": "rules"},
        ):
            emp = (await c.post(URL, json={**DRAFT, **invalid})).json()
            assert (
                await c.post(URL + "/" + emp["id"] + "/publish", json={"revision": 1})
            ).status_code == 422


async def test_employee_skill_cannot_grant_denied_dependency(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT))
    from examples.capabilities import sample_capabilities

    async with (
        sample_capabilities() as (tools, skills),
        AgentRuntime.open(
            tmp_path,
            {},
            employee_models=MODELS,
            employee_tools=tools,
            employee_skills=skills,
            governance=Governance(deny_tools=("demo__sample_lookup",)),
        ) as rt,
    ):
        assert rt.employees.library.methods["sample-comparison"]["reason"]
        emp = rt.employees.create(Profile(**DRAFT, agent_skills=("sample-comparison",)))
        with pytest.raises(InvalidEmployee):
            rt.employees.publish(emp.id, emp.revision)


async def test_published_skill_cannot_change_silently_after_restart(tmp_path):
    from qtrade_agent import SkillRegistry

    root = tmp_path / "skills"
    directory = root / "review"
    directory.mkdir(parents=True)
    source = directory / "SKILL.md"
    source.write_text("---\nname: review\ndescription: Review\n---\nRead carefully.")
    async with AgentRuntime.open(
        tmp_path, {}, employee_models=MODELS, employee_skills=SkillRegistry.discover(root)
    ) as rt:
        emp = rt.employees.create(Profile(**DRAFT, agent_skills=("review",)))
        rt.employees.publish(emp.id, 1)
    role = f"employee.{emp.id}.v1"
    async with AgentRuntime.open(
        tmp_path, {}, employee_models=MODELS, employee_skills=SkillRegistry.discover(root)
    ) as rt:
        assert rt.employees.bind(role) == 1
    source.write_text(source.read_text() + " Double check.")
    async with AgentRuntime.open(
        tmp_path, {}, employee_models=MODELS, employee_skills=SkillRegistry.discover(root)
    ) as rt:
        with pytest.raises(InvalidEmployee, match="能力配置发生变化"):
            rt.employees.bind(role)
