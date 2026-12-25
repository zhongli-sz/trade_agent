import asyncio
import json
from contextlib import asynccontextmanager
from decimal import Decimal

import httpx
import pytest

from qtrade_agent import (
    Action,
    Agent,
    AgentRuntime,
    AgentSpec,
    Decision,
    ModelPrice,
    ModelResponse,
    TokenUsage,
    Tool,
    build_agent,
)
from qtrade_agent.service import create_app

AUTH = {"Authorization": "Bearer local-test"}


@asynccontextmanager
async def service(directory, agents, **kwargs):
    app = create_app(directory, agents, api_key="local-test", **kwargs)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test/v1/", headers=AUTH
        ) as client,
    ):
        yield client


async def echo(question, obs):
    return Decision(answer=question)


async def start(client, name="lead"):
    response = await client.post(
        "tasks", json={"agent": name, "input": "private prompt", "session_id": "s"}
    )
    assert response.status_code == 201, response.text
    task = response.json()
    result = await client.post(f"tasks/{task['id']}/runs")
    assert result.status_code == 202, result.text
    return f"runs/{result.json()['id']}"


async def until(client, path, status):
    async with asyncio.timeout(4):
        while True:
            run = (await client.get(path)).json()
            if run["status"] == status:
                return run
            assert run["status"] not in {"failed", "succeeded", "cancelled"}, run
            await asyncio.sleep(0.01)


async def test_http_lifecycle_auth_and_restart(tmp_path):
    agents = {"lead": Agent(echo, {})}
    with pytest.raises(ValueError):
        create_app(tmp_path, agents, api_key="")
    async with service(tmp_path, agents) as client:
        assert (
            await client.get("agents", headers={"Authorization": "Bearer wrong"})
        ).status_code == 401
        assert (await client.get("agents/unknown")).status_code == 404
        assert (await client.get("runs/missing/stream")).status_code == 404
        assert (await client.get("runs?limit=501")).status_code == 422
        assert (await client.get("agents/lead")).json()["can_start"]
        schema = (await client.get("http://test/openapi.json")).json()
        assert schema["paths"]["/v1/runs/{run_id}/stream"]["get"]["security"]
        assert (await client.post("tasks", json={"input": " ", "agent": "lead"})).status_code == 422
        path = await start(client)
        done = await until(client, path, "succeeded")
        assert done["output"] == "private prompt"
        assert "config_snapshot" not in done and "memory_snapshot" not in done
        task = f"tasks/{done['task_id']}"
        assert (await client.post(task + "/runs")).status_code == 409
        assert (await client.post(path + "/recover")).status_code == 409
        assert (await client.get("tasks?session_id=s")).json()[0]["id"] == done["task_id"]
        assert (await client.get("tasks?offset=1")).json() == []
        assert (await client.get("runs?status=failed")).json() == []
    async with service(tmp_path, agents) as client:
        response = await client.post(task + "/rerun")
        assert response.json()["source_run_id"] == done["id"]
        await until(client, "runs/" + response.json()["id"], "succeeded")
        runs = (await client.get("runs", params={"task_id": done["task_id"]})).json()
        assert [r["run_no"] for r in runs] == [2, 1]
        metrics = (await client.get("metrics")).json()
        assert metrics["runs"]["succeeded"] == metrics["attempts"]["succeeded"] == 2
        assert metrics["mean_duration_ms"] >= 0
        scrape = await client.get("http://test/metrics")
        assert 'qtrade_runs{status="succeeded"} 2' in scrape.text
        assert done["id"] not in scrape.text
        assert (
            await client.get("http://test/metrics", headers={"Authorization": "bad"})
        ).status_code == 401


async def test_sse_live_replay_and_cursor(tmp_path):
    release = asyncio.Event()

    async def run(question, obs):
        await asyncio.wait_for(release.wait(), 3)
        return Decision(answer="done")

    async with service(tmp_path, {"lead": Agent(run, {})}) as client:
        path = await start(client)
        stream = asyncio.create_task(client.get(path + "/stream"))
        await asyncio.sleep(0.025)
        assert not stream.done()
        release.set()
        response = await asyncio.wait_for(stream, 4)
        assert response.headers["content-type"].startswith("text/event-stream")
        events = (await client.get(path + "/events")).json()
        assert len(events) > 5
        assert [
            json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")
        ] == events
        cursor = events[2]["sequence"]
        replay = await client.get(path + "/stream?after=1", headers={"Last-Event-ID": str(cursor)})
        assert [int(line[4:]) for line in replay.text.splitlines() if line.startswith("id: ")] == [
            e["sequence"] for e in events[3:]
        ]
        assert (await client.get(path + f"/events?after={cursor}&limit=2")).json() == events[3:5]
        assert (
            await client.get(path + "/stream", headers={"Last-Event-ID": "-1"})
        ).status_code == 422
        assert (await client.get(path + f"/stream?after={events[-1]['sequence']}")).text == ""


async def tool_plan(question, obs):
    return Decision(answer="ok") if obs else Decision(actions=[Action(tool="check")])


async def delegate(question, obs):
    if not obs:
        return Decision(actions=[Action.delegate("worker", "check")])
    return Decision(answer=obs[0]["result"]["status"])


async def test_approval_and_tree_automatic_join(tmp_path):
    calls = []

    async def check(args, op):
        calls.append(op)
        return "private tool output"

    agents = {
        "lead": Agent(delegate, {}, subagents=("worker",)),
        "worker": Agent(tool_plan, {"check": Tool(check, requires_approval=True)}),
    }
    async with service(tmp_path, agents) as client:
        assert (
            await client.post("tasks", json={"agent": "worker", "input": "direct"})
        ).status_code == 403
        root = await start(client)
        waiting = await until(client, root, "waiting")
        assert waiting["waiting_reason"] == "subagent"
        (leaf,) = (await client.get(root + "/pending")).json()
        assert (await client.get("pending")).json() == [leaf]
        assert not calls
    async with service(tmp_path, agents) as client:
        url = f"runs/{leaf['id']}/resume"
        body = {"approved": True, "interrupt_id": leaf["waiting_payload"]["interrupt_id"]}
        assert (await client.post(url, json={**body, "approved": 1})).status_code == 422
        assert (await client.post(url, json={**body, "interrupt_id": "stale"})).status_code == 409
        assert (await client.post(url, json=body)).status_code == 202
        assert (await client.post(url, json=body)).status_code == 202
        done = await until(client, root, "succeeded")
        assert done["output"] == "succeeded"
        assert calls == [None]
        assert (await client.get("pending")).json() == []
        trace = (await client.get(root + "/trace")).json()
        assert "private" not in str(trace)
        (child,) = trace["children"]
        assert child["agent"] == "worker" and child["id"] == leaf["id"]
        step = next(s for s in trace["steps"] if s["id"] == child["parent_step_id"])
        assert step["type"] == "subagent"
        assert [a["reason"] for a in step["attempts"]] == ["initial", "resume"]
        assert all(a["duration_ms"] >= 0 for a in step["attempts"])
        events = (await client.get(root + "/events?tree=true")).json()
        assert {e["run_id"] for e in events} == {leaf["id"], done["id"]}
        assert len((await client.get(root + "/messages")).json()) == 2
        assert (await client.post(url, json={**body, "approved": False})).status_code == 409


async def test_reconcile_and_cancel(tmp_path):
    calls = []

    async def write(args, op):
        calls.append(op)
        raise TimeoutError

    agents = {"lead": Agent(tool_plan, {"check": Tool(write, write=True)})}
    async with service(tmp_path, agents) as client:
        path = await start(client)
        run = await until(client, path, "waiting")
        await client.post(
            path + "/resume",
            json={"approved": True, "interrupt_id": run["waiting_payload"]["interrupt_id"]},
        )
        pending = await until(client, path, "waiting")
        assert pending["waiting_reason"] == "reconciliation"
        assert (await client.post(path + "/cancel")).status_code == 409
        result = await client.post(
            path + "/reconcile", json={"operation_id": calls[0], "output": {"receipt": "ok"}}
        )
        assert result.status_code == 202
        await until(client, path, "succeeded")
        second = await start(client)
        await until(client, second, "waiting")
        assert (await client.post(second + "/cancel")).json()["status"] == "cancelled"
        assert len(calls) == 1


def model(name, decision, usage, subagents=()):
    class Provider:
        async def generate(self, request):
            second = any(m["role"] == "tool" for m in request.messages)
            return ModelResponse(
                decision=Decision(answer="complete") if second else decision, usage=usage
            )

    spec = AgentSpec(
        name=name,
        version="1",
        instructions="PRIVATE_SYSTEM",
        subagents=subagents,
        model={"provider": "test", "name": name},
    )
    return build_agent(spec, providers={"test": Provider()})


async def test_cost_by_snapshot_and_subtree(tmp_path):
    counts = TokenUsage(input_tokens=100, output_tokens=50)
    agents = {
        "lead": model(
            "lead", Decision(actions=[Action.delegate("worker", "q")]), counts, ("worker",)
        ),
        "worker": model("worker", Decision(answer="ok"), counts),
    }
    price = ModelPrice(input_per_million="1.5", output_per_million="3")
    async with service(tmp_path, agents, prices={("test", "worker"): price}) as client:
        root = await start(client)
        await until(client, root, "succeeded")
        assert "PRIVATE_SYSTEM" not in (await client.get("agents")).text
        report = (await client.get(root + "/usage")).json()
        assert (
            report["calls"] == 3
            and report["input_tokens"] == 300
            and report["output_tokens"] == 150
        )
        assert report["estimated_cost_usd"] is None
        overview = (await client.get("overview?workspace_id=default")).json()
        assert overview["current"][-1]["cost"] is None
        assert overview["current"][-1]["tokens"] == 450
        assert overview["current"][-1]["total"] == 2
        assert Decimal(report["known_cost_usd"]) == Decimal("0.0003")
        assert (await client.get("usage?workspace_id=other")).json()["calls"] == 0
        trace = (await client.get(root + "/trace")).json()
        child = trace["children"][0]
        child_usage = (await client.get(f"runs/{child['id']}/usage")).json()
        assert Decimal(child_usage["estimated_cost_usd"]) == Decimal("0.0003")
    async with AgentRuntime.open(tmp_path, {}, prices={("test", n): price for n in agents}) as rt:
        assert rt.observability.usage().estimated_cost_usd == Decimal("0.0009")


async def test_missing_usage_and_rejected_model_action(tmp_path):
    price = ModelPrice(input_per_million=2, output_per_million=4)
    agents = {
        "lead": model("lead", Decision(answer="ok"), None),
        "bad": model(
            "bad",
            Decision(actions=[Action(tool="not_registered")]),
            TokenUsage(input_tokens=10, output_tokens=5),
        ),
    }
    async with service(tmp_path, agents, prices={("test", n): price for n in agents}) as client:
        await until(client, await start(client), "succeeded")
        await until(client, await start(client, "bad"), "failed")
        report = (await client.get("usage")).json()
        assert report["calls"] == 2 and report["missing_usage"] == 1
        assert report["estimated_cost_usd"] is None
        assert Decimal(report["known_cost_usd"]) == Decimal("0.00004")


async def test_entrypoint_pause_survives_restart(tmp_path):
    agents = {"lead": Agent(delegate, {}, subagents=("worker",)), "worker": Agent(echo, {})}
    async with service(tmp_path, agents) as client:
        root = await start(client)
        done = await until(client, root, "succeeded")
        assert (
            await client.put("agents/worker/availability", json={"enabled": True})
        ).status_code == 403
        paused = (await client.put("agents/lead/availability", json={"enabled": False})).json()
        assert paused["entrypoint"] and not paused["can_start"]
        assert (await client.post("tasks", json={"agent": "lead", "input": "q"})).status_code == 409
    async with service(tmp_path, agents) as client:
        assert (await client.post(f"tasks/{done['task_id']}/rerun")).status_code == 409
        assert (await client.put("agents/lead/availability", json={"enabled": True})).json()[
            "can_start"
        ]
        await until(client, await start(client), "succeeded")


async def test_console_resources_and_isolation(tmp_path):
    static = tmp_path / "static"
    static.mkdir()
    (static / "index.html").write_text("QTrade Console")
    async with service(tmp_path, {"lead": Agent(echo, {})}, console_dir=static) as c:
        assert (await c.get("http://test/console/")).text == "QTrade Console"
        other = (await c.post("workspaces", json={"name": "second"})).json()["id"]
        path = f"workspaces/{other}"
        assert (await c.patch(path, json={"name": "renamed"})).json()["name"] == "renamed"
        assert (
            await c.post(path + "/files", json={"path": "../escape", "content": "x"})
        ).status_code == 422
        entry = {"path": "folder/report.md", "content": "data"}
        assert (await c.post(path + "/files", json=entry)).status_code == 204
        assert (await c.post(path + "/files", json=entry)).status_code == 409
        assert (await c.get(path + "/files")).json() == [entry["path"]]
        assert (await c.get(path + "/download", params={"path": entry["path"]})).text == "data"
        assert (await c.get("workspaces/default/files")).json() == []
        session = (await c.post("sessions", json={"workspace_id": other, "name": "review"})).json()
        sid = session["id"]
        note = {
            "agent": "lead",
            "key": "preference",
            "value": "zh",
            "workspace_id": other,
            "session_id": sid,
        }
        saved = (await c.put("memory", json=note)).json()
        assert (await c.put("memory", json={**note, "workspace_id": "default"})).status_code == 403
        assert (await c.get(f"memory?agent=lead&workspace_id={other}&session_id={sid}")).json() == [
            saved
        ]
        assert (await c.delete(f"memory/{saved['id']}?workspace_id=default")).status_code == 403
        assert (await c.delete(f"memory/{saved['id']}?workspace_id={other}")).status_code == 204
        assert (await c.post(f"sessions/{sid}/archive")).json()["archived"]
        assert not (await c.post(f"sessions/{sid}/restore")).json()["archived"]
        assert (await c.patch(f"sessions/{sid}", json={"name": "Updated"})).json()[
            "title"
        ] == "Updated"


async def test_console_artifact_and_reports(tmp_path):
    from qtrade_agent import ArtifactDraft

    async def report(args, key):
        return ArtifactDraft("分析.txt", "content")

    async with service(tmp_path, {"lead": Agent(tool_plan, {"check": Tool(report)})}) as c:
        root = await start(c)
        run = await until(c, root, "succeeded")
        (artifact,) = (await c.get("artifacts?workspace_id=default")).json()
        path = "artifacts/" + artifact["id"]
        assert (await c.get(path + "/download?workspace_id=other")).status_code == 403
        content = await c.get(path + "/download?workspace_id=default")
        assert content.text == "content" and "attachment" in content.headers["content-disposition"]
        assert (
            await c.post(path + "/checkout?workspace_id=default", json={"path": "report.txt"})
        ).status_code == 204
        (item,) = (await c.get("activity?workspace_id=default&session_id=s&query=PRIVATE")).json()
        assert item["run"]["id"] == run["id"]
        assert (await c.get("activity?workspace_id=default&session_id=other")).json() == []
        messages = (await c.get("sessions/s/messages")).json()
        assert [m["role"] for m in messages] == ["user", "assistant"]
        overview = (await c.get("overview?workspace_id=default&period=7d")).json()
        assert len(overview["current"]) == 7 and overview["current"][-1]["succeeded"] == 1
        assert overview["agents"] == {"lead": 1}
        assert (await c.get("overview?workspace_id=other")).json()["agents"] == {}
        latest = (await c.get("events?workspace_id=default&limit=2")).json()
        assert latest[0]["sequence"] > latest[1]["sequence"]
        assert (await c.get("events?workspace_id=other")).json() == []


async def test_evaluation_endpoints(tmp_path):
    agents = {"lead": Agent(echo, {}), "child": Agent(echo, {})}
    spec = {"name": "echo", "cases": [{"id": "a", "input": "ok", "expect": {"exact": "ok"}}]}
    async with service(tmp_path, agents, entrypoints={"lead"}) as c:
        assert (
            await c.get("datasets", headers={"Authorization": "Bearer wrong"})
        ).status_code == 401
        assert (
            await c.post("datasets", json={**spec, "cases": spec["cases"] * 2})
        ).status_code == 422
        data = (await c.post("datasets", json=spec)).json()
        assert (await c.get("datasets")).json() == [data]
        assert (await c.get("datasets/" + data["id"])).json() == data
        payload = {"dataset_id": data["id"], "agent": "lead"}
        assert (await c.post("evaluations", json={**payload, "agent": "child"})).status_code == 403
        assert (
            await c.post("evaluations", json={**payload, "min_pass_rate": 1.01})
        ).status_code == 422
        resp = await c.post("evaluations", json=payload)
        assert resp.status_code == 202
        path = "evaluations/" + resp.json()["id"]
        async with asyncio.timeout(5):
            while (report := (await c.get(path)).json())["evaluation"]["status"] == "running":
                await asyncio.sleep(0.01)
        assert report["summary"]["gate_passed"] is True
        assert (await c.post(path + "/cancel")).status_code == 409
        assert (await c.get("evaluations?offset=1")).json() == []
        history = (await c.get("evaluations")).json()
        assert history[0]["summary"] == report["summary"]
        assert "results" not in history[0]["evaluation"]
        assert (await c.get(path + "?baseline_id=missing")).status_code == 404
