import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest

from qtrade_agent import AgentRuntime, Decision, ModelResponse, ModelSpec, TokenUsage
from qtrade_agent.employees.models import InvalidEmployee, Profile
from qtrade_agent.service import create_app

SAMPLES = json.loads((Path(__file__).parents[1] / "console/src/studio/templates.json").read_text())
ROOT = "digital-employees"


def auth(token):
    return {"Authorization": "Bearer " + token}


@asynccontextmanager
async def service(directory, models=None):
    app = create_app(directory, {}, api_key="operator", employee_models=models)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test/v1/",
            headers=auth("operator"),
        ) as client,
    ):
        yield client


def data(profile):
    return {f["name"]: f["value"] for f in profile["inputs"]}


@pytest.mark.parametrize("template", SAMPLES, ids=lambda t: t["id"])
async def test_debug_uses_real_tools_and_trace(tmp_path, template):
    async with service(tmp_path) as client:
        spec = template["draft"]
        employee = (await client.post(ROOT, json=spec)).json()
        path = ROOT + "/" + employee["id"]
        debug = (
            await client.post(path + "/debug", json={"revision": 1, "input": data(spec)})
        ).json()
        assert debug["status"] == "succeeded" and not debug["version"]
        assert set(debug["result"]) == {f["name"] for f in spec["outputs"]}
        trace = (await client.get("runs/" + debug["run_id"] + "/trace")).json()
        assert trace["agent"].endswith(".draft-1")
        assert trace["steps"][0]["type"] == "local_decision"
        calls = (await client.get(path + "/calls")).json()
        assert calls[0]["run_id"] == debug["run_id"] and calls[0]["source"] is None
        assert len(trace["steps"]) == 2 + len(spec["skills"])
        assert all(step["attempts"][0]["status"] == "succeeded" for step in trace["steps"])
        assert (
            await client.post("tasks", json={"agent": trace["agent"], "input": "test"})
        ).status_code == 404
        assert (await client.post(path + "/systems", json={"system": "OA"})).status_code == 409
        assert (await client.delete(path + "?revision=1")).status_code == 204
        assert (await client.get(path)).status_code == 404
        assert (await client.get(path + "/calls")).json() == calls


async def test_delete_published_employee_checks_confirmation_and_preserves_history(tmp_path):
    spec = SAMPLES[0]["draft"]
    async with service(tmp_path) as c:
        key = (await c.post(ROOT, json=spec)).json()["id"]
        path = ROOT + "/" + key
        await c.post(path + "/publish", json={"revision": 1})
        systems = ["OA", "费控 & 审核"]
        tokens = [
            (await c.post(path + "/systems", json={"system": name})).json()["token"]
            for name in systems
        ]
        await c.put(path + "/draft", json={"revision": 1, "draft": {**spec, "name": "修改中"}})
        confirmed = {"revision": 2, "version": 1, "system": systems}
        for stale in ({"revision": 1}, {"version": 2}, {"system": ["OA"]}):
            assert (await c.delete(path, params={**confirmed, **stale})).status_code == 409
        delivery = (await c.post(path + "/invoke", json=data(spec), headers=auth(tokens[0]))).json()
        calls = (await c.get(path + "/calls")).json()
        trace_path = "runs/" + delivery["run_id"] + "/trace"
        trace = (await c.get(trace_path)).json()
        assert trace["steps"] and calls[0]["run_id"] == delivery["run_id"]
        assert (await c.delete(path, params=confirmed)).status_code == 204
        assert (await c.get(ROOT)).json() == []
        assert (await c.get(path)).status_code == 404
        for token in tokens:
            response = await c.post(path + "/invoke", json=data(spec), headers=auth(token))
            assert response.status_code == 403
    async with service(tmp_path) as c:
        assert (await c.get(path)).status_code == 404
        assert (await c.get(path + "/calls")).json() == calls
        assert (await c.get(trace_path)).json() == trace
        assert (await c.get(ROOT + "/unknown/calls")).status_code == 404


async def test_invocation_scope_persistence_and_rotation(tmp_path):
    spec = SAMPLES[0]["draft"]
    body = data(spec)
    async with service(tmp_path) as c:
        path = ROOT + "/" + (await c.post(ROOT, json=spec)).json()["id"]
        other = ROOT + "/" + (await c.post(ROOT, json=spec)).json()["id"]
        for url in (path, other):
            assert (await c.post(url + "/publish", json={"revision": 1})).json()["release"][
                "version"
            ] == 1
        assert (await c.delete(path + "?revision=1")).status_code == 409
        grant = (await c.post(path + "/systems", json={"system": "财务系统"})).json()
        key = grant["token"]
        assert key not in (await c.get(path)).text
        assert (await c.get(ROOT, headers=auth(key))).status_code == 401
        assert (await c.post(path + "/invoke", json=body)).status_code == 403
        assert (await c.post(other + "/invoke", headers=auth(key), json=body)).status_code == 403
        assert (
            await c.post(path + "/invoke", json={**body, "source": "foo"}, headers=auth(key))
        ).status_code == 422
        assert (await c.post(path + "/invoke", json=body, headers=auth(key))).json()[
            "source"
        ] == "财务系统"
        revised = {**spec, "outputs": [{"name": "新字段", "value": "{{报销金额}}"}]}
        change = {"draft": revised, "revision": 1}
        assert (await c.put(path + "/draft", json=change)).json()["revision"] == 2
        assert (await c.put(path + "/draft", json=change)).status_code == 409
        assert (await c.post(path + "/publish", json={"revision": 1})).status_code == 409
        test = (await c.post(path + "/debug", json={"revision": 2, "input": body})).json()
        assert test["result"] == {"新字段": "1260"}
    async with service(tmp_path) as c:
        old = (await c.post(path + "/invoke", json=body, headers=auth(key))).json()
        assert old["version"] == 1 and "高出 100.00" in old["result"]["金额核对"]
        for _ in range(2):
            assert (await c.post(path + "/publish", json={"revision": 2})).json()["release"][
                "version"
            ] == 2
        assert (await c.post(path + "/invoke", json=body, headers=auth(key))).json()[
            "result"
        ] == test["result"]
        system = {"system": "财务系统"}
        new = (await c.post(path + "/systems/rotate", json=system)).json()["token"]
        assert (await c.post(path + "/invoke", json=body, headers=auth(key))).status_code == 403
        assert (await c.post(path + "/invoke", json=body, headers=auth(new))).status_code == 200
        assert (await c.post(path + "/systems/revoke", json=system)).status_code == 200
        assert (await c.post(path + "/invoke", json=body, headers=auth(new))).status_code == 403
        events = (await c.get("events?workspace_id=default&limit=500")).text
        assert "employee.invoked" in events and key not in events and new not in events


async def test_custom_model_inflight_release_pinning_and_bad_output(tmp_path):
    started = asyncio.Event()
    resume = asyncio.Event()
    seen = []

    class Provider:
        async def generate(self, request):
            seen.append(request)
            if len(seen) == 1:
                started.set()
                await resume.wait()
                answer = '{"回复":"旧版"}'
            elif len(seen) == 2:
                answer = '{"回复":"新版"}'
            else:
                answer = '{"错误字段":"private provider data"}'
            return ModelResponse(
                decision=Decision(answer=answer), usage=TokenUsage(input_tokens=4, output_tokens=3)
            )

    models = {"custom": (ModelSpec(provider="local", name="test"), Provider())}
    async with service(tmp_path, models) as c:
        spec = {
            **SAMPLES[0]["draft"],
            "model": "custom",
            "duties": "核对原始报销单",
            "outputs": [{"name": "回复", "value": "总结核对结果"}],
        }
        path = ROOT + "/" + (await c.post(ROOT, json=spec)).json()["id"]
        await c.post(path + "/publish", json={"revision": 1})
        key = (await c.post(path + "/systems", json={"system": "OA"})).json()["token"]

        def invoke():
            return c.post(path + "/invoke", headers=auth(key), json=data(spec))

        active = asyncio.create_task(invoke())
        await asyncio.wait_for(started.wait(), 5)
        try:
            r = await c.put(
                path + "/draft", json={"draft": {**spec, "duties": "检查最新报销单"}, "revision": 1}
            )
            assert r.status_code == 200
            await c.post(path + "/publish", json={"revision": 2})
            current = (await invoke()).json()
            assert current["version"] == 2 and current["result"]["回复"] == "新版"
        finally:
            resume.set()
        previous = (await active).json()
        usage = (await c.get("runs/" + previous["run_id"] + "/usage")).json()
        assert usage["calls"] == 1 and usage["input_tokens"] == 4 and usage["missing_usage"] == 0
        assert previous["version"] == 1 and previous["result"]["回复"] == "旧版"
        assert spec["duties"] in seen[0].messages[0]["content"]
        assert spec["boundaries"] in seen[0].messages[0]["content"]
        assert "高出 100.00" in seen[0].messages[1]["content"]
        assert "检查最新" in seen[1].messages[0]["content"]
        # The actual post-template provider input is operator-only, not in the invocation.
        base = "runs/" + previous["run_id"]
        trace = (await c.get(base + "/trace")).json()
        (attempt,) = trace["steps"][-1]["attempts"]
        assert attempt["has_recording"]
        url = base + "/attempts/" + attempt["id"] + "/input"
        assert (await c.get(url, headers=auth(key))).status_code == 401
        saved = await c.get(url)
        assert saved.headers["cache-control"] == "no-store"
        assert saved.json()["request"]["messages"] == seen[0].messages
        assert saved.json()["request"]["response_schema"] == seen[0].response_schema
        assert saved.json()["request"]["tools"] == seen[0].tools
        broken = await invoke()
        assert broken.status_code == 502 and "private" not in broken.text
        assert broken.json()["status"] == "failed" and broken.json()["result"] is None


@pytest.mark.parametrize(
    "patch",
    [
        {"name": ""},
        {"model": "unknown"},
        {"skills": ["shell"]},
        {"skills": ["金额核对", "金额核对"]},
        {"inputs": []},
        {"outputs": [{"name": "a", "value": "{{失效字段}}"}]},
    ],
)
async def test_invalid_draft_can_be_saved_but_never_published(tmp_path, patch):
    async with service(tmp_path) as c:
        employee = (await c.post(ROOT, json={**SAMPLES[0]["draft"], **patch})).json()
        path = ROOT + "/" + employee["id"]
        assert (await c.post(path + "/publish", json={"revision": 1})).status_code == 422
        assert (await c.get(path)).json()["release"] is None


async def test_templating_without_model_and_no_input_expansion(tmp_path):
    async with AgentRuntime.open(tmp_path, {}) as rt:
        p = Profile.model_validate(
            {
                **SAMPLES[1]["draft"],
                "skills": [],
                "outputs": [{"name": "原文", "value": "{{简历摘要}}"}],
            }
        )
        emp = rt.employees.create(p)
        result = await rt.employees.execute(
            emp.id, {**data(SAMPLES[1]["draft"]), "简历摘要": "{{候选人编号}}"}, revision=1
        )
        assert result.result == {"原文": "{{候选人编号}}"}


@pytest.mark.parametrize(
    ("total", "nights", "expected"),
    [
        ("480", "1", "APPROVE"),
        ("500", "1", "APPROVE"),
        ("500.01", "1", "RETURN"),
        ("600", "1", "RETURN"),
        ("1000", "2", "APPROVE"),
        ("1000.01", "2", "RETURN"),
    ],
)
async def test_limit_approval(tmp_path, total, nights, expected):
    spec = json.loads((Path(__file__).parents[1] / "examples/expense_approver.json").read_text())
    async with service(tmp_path) as client:
        e = (await client.post(ROOT, json=spec)).json()
        path = f"{ROOT}/{e['id']}"
        await client.post(path + "/publish", json={"revision": 1})
        token = (await client.post(path + "/systems", json={"system": "finance"})).json()["token"]
        payload = {**data(spec), "申报金额": total, "计费数量": nights}
        review = (await client.post(path + "/invoke", json=payload, headers=auth(token))).json()
        assert review["result"]["decision"] == expected
        assert review["result"]["reference"] == "TR-1001"
        if total == "600":
            assert "超出标准 100.00 元" in review["result"]["reason"]


@pytest.mark.parametrize(
    ("resume", "years", "advice"),
    [
        ("使用 python、SQL 开发 Redis 缓存服务", "3", "RECOMMEND"),
        ("使用 Python、SQL、Redis", "2", "REVIEW"),
        ("使用 Python、MySQL、Redis", "4", "REVIEW"),
        ("Python 和 SQL，未使用过 Redis", "4", "REVIEW"),
    ],
)
async def test_hr_screening(tmp_path, resume, years, advice):
    spec = json.loads((Path(__file__).parents[1] / "examples/resume_screener.json").read_text())
    async with service(tmp_path) as client:
        url = ROOT + "/" + (await client.post(ROOT, json=spec)).json()["id"]
        await client.post(url + "/publish", json={"revision": 1})
        token = (await client.post(url + "/systems", json={"system": "HR"})).json()["token"]
        result = (
            await client.post(
                url + "/invoke",
                json={**data(spec), "简历摘要": resume, "相关经验年数": years},
                headers=auth(token),
            )
        ).json()["result"]
        assert result["reference"] == "CV-101" and result["advice"] == advice
        assert years + " 年" in result["evidence"] and result["question"]


def findings(points=70, status="pass"):
    return json.dumps(
        {
            "hard": [{"name": "相关经验", "status": status, "reason": "经验对照"}],
            "soft": {"综合匹配": {"points": points, "reason": "项目实践"}},
            "question": "介绍一个项目。",
        }
    )


@pytest.mark.parametrize(
    ("points", "status", "expected"),
    [
        (69, "pass", "BELOW_BAR"),
        (70, "pass", "RECOMMEND"),
        (100, "fail", "BELOW_BAR"),
        (96, "unknown", "REVIEW"),
    ],
)
async def test_resume_prompt_scoring(tmp_path, points, status, expected):
    class Fake:
        async def generate(self, request):
            assert "软匹配低于 70%" in request.messages[0]["content"]
            assert set(json.loads(request.messages[1]["content"])) == {
                "岗位JD",
                "简历正文",
                "soft 返回结构",
            }
            assert not request.tools and request.response_schema
            return ModelResponse(decision=Decision(answer=findings(points, status)))

    spec = next(
        row["draft"]
        for row in json.loads(
            (Path(__file__).parents[1] / "console/src/studio/prompts.json").read_text()
        )
        if row["id"] == "resume-review"
    )
    spec.update(model="demo", criteria="经验必须满足。软匹配低于 70% 不推荐")
    spec["inputs"][-1]["value"] = "项目经历见正文"
    async with service(
        tmp_path, {"demo": (ModelSpec(provider="test", name="fake"), Fake())}
    ) as client:
        path = ROOT + "/" + (await client.post(ROOT, json=spec)).json()["id"]
        assert (await client.post(path + "/publish", json={"revision": 1})).status_code == 200
        token = (await client.post(path + "/systems", json={"system": "HR"})).json()["token"]
        result = (await client.post(path + "/invoke", json=data(spec), headers=auth(token))).json()[
            "result"
        ]
        assert result["advice"] == expected and result["score"] == str(points)
        assert result["threshold"] == "70" and result["reference"] == "CV-101"


def test_resume_rubric():
    from qtrade_agent.employees.scoring import rubric, score, threshold

    prompt = "• 技术，40 分\n• 项目，60 分\n软匹配低于 76% 不推荐"
    assert rubric(prompt) == {"技术": 40, "项目": 60}
    result = json.loads(findings())
    result["soft"] = {
        "技术": {"points": 35, "reason": "示例"},
        "项目": {"points": 40, "reason": "示例"},
    }
    assert score(json.dumps(result), "A", prompt)["advice"] == "BELOW_BAR"
    assert score(json.dumps(result), "A", prompt.replace("76", "75"))["advice"] == "RECOMMEND"
    result["soft"]["技术"]["points"] = 41
    with pytest.raises(ValueError):
        score(json.dumps(result), "A", prompt)
    for invalid in [
        prompt.replace("40", "42"),
        prompt.replace("76", "105"),
        "年龄限制。" + prompt,
        "无门槛",
    ]:
        with pytest.raises(ValueError):
            threshold(invalid)


async def test_resume_extract(tmp_path):
    from io import BytesIO

    from docx import Document
    from pypdf import PdfWriter

    doc = Document()
    doc.add_paragraph("项目经历")
    doc.add_table(1, 1).cell(0, 0).text = "Python"
    buf = BytesIO()
    doc.save(buf)
    pdf = PdfWriter()
    pdf.add_blank_page(width=72, height=72)
    blank = BytesIO()
    pdf.write(blank)
    async with service(tmp_path) as client:
        url = ROOT + "/resume-text?ext="
        assert (await client.post(url + "docx", content=buf.getvalue())).json()[
            "text"
        ] == "项目经历\nPython"
        assert (await client.post(url + "txt", content="文本")).json()["text"] == "文本"
        assert (await client.post(url + "pdf", content=blank.getvalue())).status_code == 422
        assert (await client.post(url + "pdf", content=b"bad")).status_code == 422
        assert (await client.post(url + "txt", content=b"A" * 4194305)).status_code == 413


def test_resume_year_consistency():
    from qtrade_agent.employees.scoring import score

    jd = "后端开发工程师\n硬性条件：必须具备至少 3 年相关工作经验。\n软匹配项：熟悉 Python、Redis。"
    prompt = "软匹配低于 70% 不推荐"
    items = json.loads(findings(65, "fail"))
    items["hard"].append({"name": "熟悉 Redis", "reason": "没有 Redis", "status": "fail"})
    weak = score(json.dumps(items), "EX", prompt, jd, "4 年后端开发经验。")
    assert weak["evidence"] == "软匹配低于 70%" and "未满足" not in weak["hard"]
    short = score(findings(100), "EX", prompt, jd, "2 年后端开发经验。")
    assert short["advice"] == "BELOW_BAR" and "未满足" in short["hard"]


def test_proportional_credit_is_opt_in():
    from qtrade_agent.employees.scoring import score

    raw = findings(0).replace(json.dumps("综合匹配"), json.dumps("技术技能"))
    jd = "熟悉 Python、SQL、Redis。"
    prompt = "技术技能，100 分\n软匹配低于 70% 不推荐"
    assert score(raw, "CV", prompt, jd, "Python")["score"] == "0"
    assert score(raw, "CV", prompt + "\n每缺一项按比例扣分", jd, "Python")["score"] == "33"


PROMPTS = {
    item["id"]: item["draft"]
    for item in json.loads(
        (Path(__file__).parents[1] / "console/src/studio/prompts.json").read_text()
    )
}


LEGACY_FINANCE = {
    i["id"]: i["draft"]
    for i in json.loads((Path(__file__).parent / "fixtures/legacy_finance.json").read_text())
}


@pytest.mark.parametrize("key", PROMPTS)
def test_prompt_templates(key):
    p = Profile.model_validate(PROMPTS[key])
    p.check()
    assert p.model != "rules" and not p.skills
    p.check_input(data(PROMPTS[key]))


async def test_recruiter_routes_each_job_under_one_release(tmp_path):
    spec = PROMPTS["resume-review"]
    assert spec["name"] == "招聘专员" and spec["topic"] == "简历筛选"
    needs, interview = spec["assignments"]

    class Provider:
        async def generate(self, request):
            system = request.messages[0]["content"]
            material = json.loads(request.messages[1]["content"])
            assert spec["duties"] in system and spec["boundaries"] in system
            if "soft 返回结构" in material:
                assert spec["criteria"] in system
                result = json.loads(findings())
                result["soft"] = {
                    key: {"points": 0, "reason": "待核实"} for key in material["soft 返回结构"]
                }
            else:
                assert "软匹配" not in system
                assert "简历正文" not in material["输入"]
                result = {
                    "招聘需求整理": {"jd": "后端工程师", "questions": "何时到岗？"},
                    "面试提纲": {"outline": "缓存设计", "focus": "一致性"},
                }[material["事项"]]
                assert set(request.response_schema["required"]) == result.keys()
            return ModelResponse(decision=Decision(answer=json.dumps(result)))

    async with service(tmp_path, {"codex": (ModelSpec(), Provider())}) as client:
        path = ROOT + "/" + (await client.post(ROOT, json=spec)).json()["id"]
        (await client.post(path + "/publish", json={"revision": 1})).raise_for_status()
        token = (await client.post(path + "/systems", json={"system": "招聘系统"})).json()["token"]

        async def invoke(body):
            return await client.post(path + "/invoke", json=body, headers=auth(token))

        for body in [data(spec), {"事项": "简历筛选", **data(spec)}]:
            report = (await invoke(body)).raise_for_status().json()["result"]
            assert report["threshold"] == "70" and report["reference"] == "CV-101"
        for job in (needs, interview):
            body = {"事项": job["name"], **data(job)}
            reply = (await invoke(body)).raise_for_status().json()
            assert reply["version"] == 1
            assert reply["result"]["reference"] == job["inputs"][0]["value"]
            assert set(reply["result"]) == {f["name"] for f in job["outputs"]}
            assert (await invoke({**body, "简历正文": "多余字段"})).status_code == 422
            assert (await invoke(data(job))).status_code == 422
        assert (await invoke({"事项": "录用", **data(spec)})).status_code == 422


def test_recruiter_validates_job_outputs_and_preserves_old_scorecards():
    spec = PROMPTS["resume-review"]
    profile = Profile.model_validate(spec)
    job = spec["assignments"][0]
    for outputs in [None, [], [{"name": "reference", "value": "{{投递编号}}"}]]:
        with pytest.raises(InvalidEmployee):
            Profile.model_validate({**spec, "assignments": [{**job, "outputs": outputs}]}).check()
    legacy = profile.model_copy(
        update={"duties": profile.criteria, "criteria": None, "topic": "", "assignments": ()}
    )
    legacy.check()
    legacy.check_input(data(spec))
    assert "criteria" not in legacy.model_dump()


async def test_prompt_only_release_changes_decision_without_caller_rate(tmp_path):
    class Provider:
        async def generate(self, request):
            material = json.loads(request.messages[1]["content"])
            assert material["已确定结果"]["reference"] == "TR-1001"
            answer = (
                {"reason": "核对完毕"} if "reason" in request.response_schema["required"] else {}
            )
            if "decision" in request.response_schema["required"]:
                answer["decision"] = "APPROVE"
            return ModelResponse(
                decision=Decision(answer=json.dumps(answer)),
                usage=TokenUsage(input_tokens=1, output_tokens=1),
            )

    async with service(
        tmp_path, {"codex": (ModelSpec(provider="local", name="test"), Provider())}
    ) as client:
        spec = LEGACY_FINANCE["travel-review"]
        path = ROOT + "/" + (await client.post(ROOT, json=spec)).json()["id"]
        (await client.post(path + "/publish", json={"revision": 1})).raise_for_status()
        token = (await client.post(path + "/systems", json={"system": "外部调用"})).json()["token"]
        body = data(spec)

        async def invoke(**extra):
            return await client.post(path + "/invoke", headers=auth(token), json={**body, **extra})

        assert (await invoke(单位限额="900")).status_code == 422
        assert (await invoke(城市等级="未知")).status_code == 502
        assert (await invoke(申报金额="500.01")).json()["result"]["decision"] == "RETURN"
        assert (await invoke(申报金额="1000", 计费数量="2")).json()["result"][
            "decision"
        ] == "APPROVE"
        old = (await invoke()).json()
        assert old["facts"] == {"每晚标准": "500", "本次限额": "500", "申报差额": "100.00"}
        assert old["result"]["decision"] == "RETURN"
        draft = {**spec, "duties": spec["duties"].replace("一线城市=500", "一线城市=650")}
        (await client.put(path + "/draft", json={"revision": 1, "draft": draft})).raise_for_status()
        trial = (await client.post(path + "/debug", json={"revision": 2, "input": body})).json()
        assert trial["result"]["decision"] == "APPROVE"
        assert (await invoke()).json()["result"] == old["result"]
        (await client.post(path + "/publish", json={"revision": 2})).raise_for_status()
        new = (await invoke()).json()
        assert new["version"] == 2 and new["result"] == trial["result"]
        assert new["facts"]["每晚标准"] == "650"


def test_cross_role_calculation_and_constraint_validation():
    from qtrade_agent.employees.prompt import compile_prompt, evaluate

    prompt = """按批次安排库存补货。
取值：安全量（仓库）= A=20；B=30
计算：库存 = 求和（批次数量）
约束：库存 < 安全量 则 动作 = 补货
约束：库存 < 安全量 则 摘要 = 剩余 {{库存}} 件"""
    fields = {"仓库", "批次数量"}
    outputs = {"动作": ("补货", "暂缓"), "摘要": ()}
    rules, _ = compile_prompt(prompt, fields, outputs)
    values = {"仓库": "A", "批次数量": "2, 3、5"}
    assert evaluate(rules, values) == (
        {"安全量": "20", "库存": "10"},
        {"动作": "补货", "摘要": "剩余 10 件"},
    )
    for bad in ("NaN", "2,,3", "1e5", "1.2+2"):
        with pytest.raises(ValueError):
            evaluate(rules, {**values, "批次数量": bad})
    for bad in (
        "取值：标准（仓库）= A=3；A=4",
        "计算：合计 = 未知 × 3",
        "约束：库存 > 0 则 动作 = 作废",
        "约束：库存 > 0 则 摘要 = {{未知}}",
    ):
        with pytest.raises(ValueError):
            compile_prompt(prompt + "\n" + bad, fields, outputs)
    conflicting, _ = compile_prompt(prompt + "\n约束：库存 > 0 则 动作 = 暂缓", fields, outputs)
    with pytest.raises(ValueError):
        evaluate(conflicting, values)
    spec = LEGACY_FINANCE["expense-review"]
    facts, fixed = evaluate(Profile.model_validate(spec).instructions()[0], data(spec))
    assert facts == {"发票合计": "1160", "报销差额": "100"}
    assert "高出 100" in fixed["金额核对"]


def test_scorecard_for_supplier_uses_prompt_and_document_counts():
    from qtrade_agent.employees.scoring import score

    result = json.loads(findings(90))
    result["hard"][0].update(name="验收记录", reason="已提供")
    prompt = "软匹配低于 75% 不推荐"
    baseline = "硬性条件：至少 2 份验收记录。"
    for count, expected in [(1, "BELOW_BAR"), (2, "RECOMMEND")]:
        report = score(json.dumps(result), "P-101", prompt, baseline, f"{count} 份验收记录。")
        assert report["advice"] == expected


async def test_document_editions_scoped_retrieval_and_shared_role(tmp_path):
    book = (Path(__file__).parents[1] / "examples/employee_handbook.md").read_text()
    profile = PROMPTS["finance"]
    docs = ROOT + "/knowledge"
    seen = []

    class Provider:
        async def generate(self, request):
            mat = json.loads(request.messages[1]["content"])
            passages = mat["制度依据"]
            assert len(passages) == 1
            assert "绝密" not in json.dumps(passages, ensure_ascii=False)
            assert passages[0]["section"] == mat["事项"]
            seen.append(mat)
            return ModelResponse(
                decision=Decision(
                    answer=json.dumps(
                        {
                            key: "APPROVE" if key == "decision" else "已核对"
                            for key in request.response_schema["required"]
                        }
                    )
                )
            )

    models = {"codex": (ModelSpec(), Provider())}
    async with service(tmp_path, models) as client:
        path = ROOT + "/" + (await client.post(ROOT, json=profile)).json()["id"]
        assert (await client.post(path + "/publish", json={"revision": 1})).status_code == 422
        (
            await client.post(docs, json={"title": "未授权", "body": "## 差旅住宿报销\n绝密"})
        ).raise_for_status()
        doc = {"title": "员工手册", "body": book}
        (await client.post(docs + "?key=employee-handbook", json=doc)).raise_for_status()
        (await client.post(path + "/publish", json={"revision": 1})).raise_for_status()
        token = (await client.post(path + "/systems", json={"system": "财务"})).json()["token"]
        assert (await client.get(docs, headers=auth(token))).status_code == 401
        original = data(profile)

        async def invoke(body):
            return await client.post(path + "/invoke", headers=auth(token), json=body)

        first = (await invoke(original)).raise_for_status().json()
        assert first["facts"]["申报差额"] == "100.00" and first["result"]["decision"] == "RETURN"
        assert first["citations"] == [
            {
                "id": "employee-handbook",
                "version": 1,
                "title": "员工手册",
                "section": "差旅住宿报销",
            }
        ]
        snippet = seen[0]["制度依据"][0]["text"]
        assert "基本工资" not in snippet and "部门经理" not in snippet
        assert "| 普通员工 | 一线城市 | 500 |" in snippet
        assert "金额等于限额可以报销" in snippet
        assert "knowledge_chars" not in first
        assert "500" not in profile["duties"]
        assert "制度依据" not in json.dumps(first, ensure_ascii=False)
        assert any(
            s["name"] == "knowledge_search"
            for s in (await client.get("runs/" + first["run_id"] + "/trace")).json()["steps"]
        )
        assert (await invoke({**original, "事项": "不存在"})).status_code == 422
        assert (await invoke({**original, "事项": "工资核算"})).status_code == 422
        assert (await invoke({**original, "每晚标准": "900"})).status_code == 422
        assert (await invoke({**original, "城市等级": "未知"})).status_code == 502
        assert len(seen) == 1
        for job in profile["assignments"]:
            result = (await invoke({"事项": job["name"], **data(job)})).raise_for_status().json()
            assert result["version"] == 1 and result["citations"][0]["section"] == job["name"]
            if job["name"] == "工资核算":
                assert result["facts"]["实发工资"] == "12000"
                assert "每晚标准" not in seen[-1]["制度依据"][0]["text"]
        url = docs + "/employee-handbook"
        revised = {**doc, "mode": "okf", "version": 1, "body": book.replace("| 500 |", "| 650 |")}
        assert (await client.put(url, json=revised)).raise_for_status().json()["version"] == 2
        assert (await client.put(url, json=revised)).status_code == 409
    async with service(tmp_path, models) as client:
        second = (await invoke(original)).raise_for_status().json()
        assert second["version"] == first["version"] and second["citations"][0]["version"] == 2
        assert second["facts"]["每晚标准"] == "650" and second["result"]["decision"] == "APPROVE"
        debug = (
            (await client.post(path + "/debug", json={"revision": 1, "input": original}))
            .raise_for_status()
            .json()
        )
        assert debug["knowledge_chars"] == len(seen[-1]["制度依据"][0]["text"])
        assert debug["knowledge_mode"] == "okf" and debug["knowledge_path"].endswith(".md")
        assert debug["citations"][0]["version"] == 2
        assert (await client.get(url)).json()[1]["body"] == book.strip()
        (
            await client.put(url, json={**doc, "version": 2, "body": "## 其他\n没有对应制度"})
        ).raise_for_status()
        count = len(seen)
        assert (await invoke(original)).status_code == 502 and len(seen) == count


def test_knowledge_search_plain_text_and_ambiguous_policy():
    from qtrade_agent.domain.models import now
    from qtrade_agent.employees.knowledge import Edition, retrieve

    doc = Edition(
        id="x",
        version=1,
        title="产品服务",
        body="## 配送\n物流发货时效为两天\n## 保修\n保修期限为一年",
        published_at=now(),
    )
    assert [r["section"] for r in retrieve([doc], "", {"问题": "保修期限是多久"})] == ["保修"]
    with pytest.raises(ValueError, match="多个"):
        retrieve([doc, doc], "配送", {})
    with pytest.raises(ValueError, match="未检索到"):
        retrieve([doc], "", {"问题": "报销标准"})


async def test_large_handbook_import_and_lookup(tmp_path):
    from qtrade_agent.employees.knowledge import MAX_BODY_CHARS, Edition, retrieve, sections

    raw = (Path(__file__).parents[1] / "examples/employee_handbook.md").read_bytes()
    async with service(tmp_path) as client:
        url = ROOT + "/knowledge-text?ext=md"
        response = (await client.post(url, content=raw)).raise_for_status()
        body = response.json()["text"]
        assert len(body) > 16000 and body == raw.decode().strip()
        assert (await client.post(ROOT + "/document-text?ext=md", content=raw)).status_code == 422
        assert (await client.post(ROOT + "/resume-text?ext=md", content=raw)).status_code == 422
        limit = "甲" * MAX_BODY_CHARS
        assert (await client.post(url, content=limit)).raise_for_status().json()["text"] == limit
        assert (await client.post(url, content=limit + "乙")).status_code == 422
        assert (await client.post(url, content=b"A" * 4194305)).status_code == 413
        doc = await client.post(ROOT + "/knowledge", json={"title": "员工手册", "body": body})
        book = Edition.model_validate(doc.raise_for_status().json())
    chapters = list(sections(book.body))
    assert len(chapters) == len({c.name for c in chapters}) >= 60
    for chapter in chapters:
        (hit,) = retrieve([book], chapter.name, {})
        assert hit["text"] == chapter.text and hit["section"] == chapter.name
    cases = {
        "招聘的简历中两个项目时间重叠怎么算？": "简历筛选",
        "年休假剩余184个日历日如何折算？": "带薪年休假",
        "学习补助单门课程最多补助多少？": "学习补助与外部培训",
        "夜间返程保障几点开始？": "夜间返程保障",
        "因公外出交通费没有行程单": "市内交通报销",
        "供应商要变更收款账户怎么办？": "供应商准入与收款账户变更",
        "客户故障 P1 多久更新一次？": "客户故障分级与进度通报",
        "离职证明遗失怎么补开？": "离职结算与证明补开",
    }
    for question, section in cases.items():
        hits = retrieve([book], "", {"问题": question})
        assert 1 <= len(hits) <= 3 and hits[0]["section"] == section
    with pytest.raises(ValueError, match="未检索到"):
        retrieve([book], "宠物寄养补贴", {})


async def test_section_index_is_scoped_atomic_and_rebuilt_for_existing_books(tmp_path, monkeypatch):
    from qtrade_agent.employees.knowledge import Publication

    key = "employee-handbook"
    profile = Profile.model_validate(PROMPTS["finance"])
    request = data(PROMPTS["finance"])
    async with AgentRuntime.open(tmp_path, {}) as rt:
        kb = rt.employees.knowledge
        kb.publish(Publication(title="A", body="## 差旅住宿报销\n只给 A"), key)
        kb.publish(Publication(title="B", body="## 差旅住宿报销\n只给 B"), "b")
        # Simulate a workspace last opened before indexing existed.
        with rt.repo.transaction():
            rt.repo.db.execute("DROP TABLE knowledge_sections")

    async with AgentRuntime.open(tmp_path, {}) as rt:
        kb = rt.employees.knowledge

        def no_full_document(*args):
            pytest.fail("should use the section index")

        monkeypatch.setattr(kb, "latest", no_full_document)
        assert kb.lookup(profile, request)["passages"][0]["text"] == "只给 A"
        both = profile.model_copy(update={"knowledge": (key, "b")})
        with pytest.raises(ValueError, match="多个"):
            kb.lookup(both, request)
        kb.publish(Publication(title="新版", body="## 差旅住宿报销说明\n只给新版"), key, 1)
        assert kb.lookup(profile, request)["passages"][0]["version"] == 2
        assert kb.lookup(both, request)["passages"][0]["text"] == "只给 B"
        with pytest.raises(InvalidEmployee):
            kb.publish(Publication(title="空", body="## 空标题"), key, 2)
        assert kb.version(key) == 2
        assert kb.lookup(profile, request)["passages"][0]["text"] == "只给新版"

    async with service(tmp_path) as client:
        url = ROOT + "/knowledge"
        summaries = (await client.get(url + "?summary=true")).raise_for_status().json()
        assert any(
            {"id": key, "version": 2, "title": "新版", "mode": "rag"}.items() <= row.items()
            for row in summaries
        )
        assert all("body" not in row for row in summaries)
        assert (await client.get(url)).json()[0]["body"]


async def test_search_budget_prefers_matching_text_and_refreshes_cached_terms(tmp_path):
    from qtrade_agent.employees.knowledge import SEARCH_CHARS, Publication

    profile = Profile.model_validate(PROMPTS["finance"]).model_copy(
        update={"topic": "", "assignments": ()}
    )
    key = profile.knowledge[0]
    question = {"问题": "返程补助上限"}
    async with AgentRuntime.open(tmp_path, {}) as rt:
        kb = rt.employees.knowledge
        text = "\n".join(
            f"## 办公区{i}\n" + "其他事项" * 950 + f"返程补助上限为 {i} 元。" for i in range(1, 5)
        )
        kb.publish(Publication(title="手册", body=text), key)
        hits = kb.lookup(profile, question)["passages"]
        assert len(hits) == 3 and sum(len(h["text"]) for h in hits) <= SEARCH_CHARS
        assert all("返程补助上限" in h["text"] for h in hits)
        assert kb.lookup(profile, question)["passages"] == hits
        kb.publish(Publication(title="手册", body="## 返程补助上限\n新版\n## 补助\n无关"), key, 1)
        (hit,) = kb.lookup(profile, question)["passages"]
        assert hit["version"] == 2 and hit["text"] == "新版"


async def test_okf_handbook_questions_and_bundle(tmp_path, monkeypatch):
    import re
    from io import BytesIO
    from zipfile import ZipFile

    from qtrade_agent.employees.knowledge import Publication
    from qtrade_agent.employees.okf import read_concept

    repo = Path(__file__).parents[1]
    book = (repo / "examples/employee_handbook.md").read_text()
    aliases = json.loads((repo / "examples/employee_handbook_aliases.json").read_text())
    questions = re.findall(
        r"^\| (\d\d) \| (.*?) \| (.*?) \|",
        (repo / "docs/handbook-tests.md").read_text(),
        re.MULTILINE,
    )
    assert len(questions) == 16
    finance = Profile.model_validate(PROMPTS["finance"])
    free = finance.model_copy(update={"topic": "", "assignments": ()})
    key = finance.knowledge[0]
    async with AgentRuntime.open(tmp_path, {}) as rt:
        kb = rt.employees.knowledge
        kb.publish(Publication(title="员工手册", body=book, mode="okf", aliases=aliases), key)
        monkeypatch.setattr(kb, "latest", lambda *args: pytest.fail("loaded entire edition"))
        monkeypatch.setattr(kb, "_candidates", lambda *args: pytest.fail("RAG on OKF hit"))
        for _, question, expected in questions[:-1]:
            result = kb.lookup(free, {"问题": question})
            assert result["mode"] == "okf"
            (passage,) = result["passages"]
            assert passage["section"] == expected
            assert passage["text"] in book and len(passage["text"]) <= 4000
        hotel = kb.lookup(finance, data(PROMPTS["finance"]))
        assert hotel["facts"]["每晚标准"] == "500"
        assert len(hotel["passages"][0]["text"]) == 558
        for job in PROMPTS["finance"]["assignments"]:
            assert (
                kb.lookup(finance, {"事项": job["name"], **data(job)})["passages"][0]["section"]
                == job["name"]
            )
        monkeypatch.undo()
        with pytest.raises(ValueError, match="未检索到"):
            kb.lookup(free, {"问题": questions[-1][1]})
        with pytest.raises(ValueError, match="多个"):
            kb.lookup(free, {"问题": "补卡和年休假怎么申请"})
        kb.publish(Publication(title="换版", body="## 新条目\n新内容", mode="rag"), key, 1)
        assert kb.lookup(free, {"问题": "新条目"})["mode"] == "rag"
        with pytest.raises(ValueError, match="未检索到"):
            kb.lookup(free, {"问题": "忘记打卡"})
    async with service(tmp_path) as client:
        url = ROOT + "/knowledge/" + key + "/okf?version="
        assert (await client.get(url + "1", headers=auth("wrong"))).status_code == 401
        assert (await client.get(url + "2")).status_code == 422
        archive = (await client.get(url + "1")).raise_for_status()
        with ZipFile(BytesIO(archive.content)) as files:
            index = files.read("index.md").decode()
            assert "okf_version: '0.3'" in index
            assert len(files.namelist()) == 78
            assert all(f"({name})" in index for name in files.namelist() if name != "index.md")
            meta, body = read_concept(files.read(hotel["path"]).decode())
            assert meta["title"] == "差旅住宿报销" and "住宿报销" in meta["tags"]
            assert body in book and "部门经理" in body


async def test_rag_scoped_to_linked_corpus_and_okf_priority(tmp_path):
    from qtrade_agent.employees.knowledge import Publication

    ids = [f"d{i}" for i in range(64)]
    free = Profile.model_validate(
        {**PROMPTS["finance"], "topic": "", "assignments": [], "knowledge": ids + ["rules"]}
    )
    async with AgentRuntime.open(tmp_path, {}) as rt:
        kb = rt.employees.knowledge
        for key in ids:
            kb.publish(
                Publication(title=key, body="## 操作指南\n资料归档\n## 住宿报销\n仅供参考"), key
            )
        kb.publish(Publication(title="未关联", body="## 零件退换流程\n不应出现"), "secret")
        kb.publish(Publication(title="指南", body="## 零件退换流程\n凭单办理"), ids[-1], 1)
        kb.publish(
            Publication(
                title="手册",
                body="## 费用标准\n按制度",
                mode="okf",
                aliases={"费用标准": ["住宿报销"]},
            ),
            "rules",
        )
        assert kb.lookup(free, {"问题": "住宿报销"})["mode"] == "okf"
        result = kb.lookup(free, {"问题": "零件退换流程"})
        assert result["mode"] == "rag"
        assert [p["id"] for p in result["passages"]] == [ids[-1]]
        assert len(kb.lookup(free, {"问题": "资料归档"})["passages"]) == 3
        assert [d["id"] for d in kb.summaries("凭单")] == [ids[-1]]
        for body in (
            "## 费用标准\nA\n## 费用标准\nB",
            "## 费用标准\n" + "长" * 4001,
            "## 改名\n遗漏别名",
            "## 住宿报销\n冲突\n## 费用标准\n旧",
        ):
            with pytest.raises(InvalidEmployee):
                kb.publish(Publication(title="手册", body=body), "rules", 1)
            assert kb.lookup(free, {"问题": "住宿报销"})["passages"][0]["text"] == "按制度"
        kb.publish(Publication(title="手册", body="## 费用标准\n新版"), "rules", 1)
        assert kb.lookup(free, {"问题": "住宿报销"})["passages"][0]["text"] == "新版"
        kb.publish(Publication(title="冲突", body="## 住宿报销\n冲突", mode="okf"), ids[0], 1)
        with pytest.raises(ValueError, match="多个"):
            kb.lookup(free, {"问题": "住宿报销"})


@pytest.mark.parametrize(
    ("index", "field", "text", "expected"),
    [
        (0, "发票金额明细", "税额 30.00\n价税合计（小写）￥1,260.00", "1260.00"),
        (1, "简历摘要", "使用 Python、SQL 和 Redis", "使用 Python、SQL 和 Redis"),
    ],
)
async def test_system_attachment_is_scoped_to_published_field(
    tmp_path, index, field, text, expected
):
    spec = SAMPLES[index]["draft"]
    async with service(tmp_path) as client:
        key = (await client.post(ROOT, json=spec)).json()["id"]
        path = ROOT + "/" + key
        (await client.post(path + "/publish", json={"revision": 1})).raise_for_status()
        token = (await client.post(path + "/systems", json={"system": "OA"})).json()["token"]
        url = path + "/document-text"
        params = {"ext": "TXT", "field": field}
        assert (await client.post(url, params=params, content=text)).status_code == 403
        assert (
            await client.post(url, params=params, headers={"Authorization": ""})
        ).status_code == 401
        for patch in ({"topic": "未知事项"}, {"field": spec["inputs"][0]["name"]}):
            result = await client.post(
                url, params={**params, **patch}, headers=auth(token), content=text
            )
            assert result.status_code == 422
        parsed = await client.post(url, params=params, headers=auth(token), content=text)
        assert parsed.headers["cache-control"] == "no-store"
        result = parsed.json()
        assert result["text"] == text
        value = result["amount"] if index == 0 else result["text"]
        assert value == expected
        assert (await client.get(path + "/calls")).json() == []
        delivery = await client.post(
            path + "/invoke", headers=auth(token), json={**data(spec), field: value}
        )
        assert delivery.json()["status"] == "succeeded"
        await client.post(path + "/systems/revoke", json={"system": "OA"})
        result = await client.post(url, params=params, headers=auth(token), content=text)
        assert result.status_code == 403


async def test_employee_keys_survive_release_and_restart_and_isolate_clients(tmp_path):
    spec = SAMPLES[0]["draft"]
    fields = data(spec)
    headers = {"Idempotency-Key": "sample-123"}
    async with service(tmp_path) as c:
        path = ROOT + "/" + (await c.post(ROOT, json=spec)).json()["id"]
        await c.post(path + "/publish", json={"revision": 1})
        clients = [
            {
                **headers,
                **auth((await c.post(path + "/systems", json={"system": system})).json()["token"]),
            }
            for system in ("A", "B")
        ]
        first, duplicate = await asyncio.gather(
            *(c.post(path + "/invoke", headers=clients[0], json=fields) for _ in range(2))
        )
        original = first.raise_for_status().json()
        assert duplicate.raise_for_status().json() == original
        assert len((await c.get(path + "/calls")).json()) == 1
        assert (await c.post(path + "/invoke", headers=clients[0], json={})).status_code == 409
        other = (await c.post(path + "/invoke", headers=clients[1], json=fields)).json()
        assert original["run_id"] != other["run_id"]
        for endpoint, extra in [
            ("/test", {"version": 1, "system": "A"}),
            ("/debug", {"revision": 1}),
        ]:
            body = {"input": fields, **extra}
            a, b = [
                (await c.post(path + endpoint, headers=headers, json=body))
                .raise_for_status()
                .json()
                for _ in range(2)
            ]
            assert a == b and a["run_id"] != original["run_id"]
        await c.put(path + "/draft", json={"revision": 1, "draft": {**spec, "name": "新岗位"}})
        await c.post(path + "/publish", json={"revision": 2})
    async with service(tmp_path) as c:
        replay = await c.post(
            path + "/invoke", headers=clients[0], json=dict(reversed(list(fields.items())))
        )
        assert replay.raise_for_status().json() == original
        assert len((await c.get(path + "/calls")).json()) == 4
        await c.post(path + "/systems/revoke", json={"system": "A"})
        assert (await c.post(path + "/invoke", headers=clients[0], json=fields)).status_code == 403


async def test_employee_rejects_empty_delivery_and_reuses_failed_run(tmp_path, monkeypatch):
    async def incomplete(self, request):
        return ModelResponse(decision=Decision(answer="{}"))

    monkeypatch.setattr("qtrade_agent.employees.agent.EmployeeProvider.generate", incomplete)
    spec = SAMPLES[0]["draft"]
    async with service(tmp_path) as c:
        path = ROOT + "/" + (await c.post(ROOT, json=spec)).json()["id"]
        await c.post(path + "/publish", json={"revision": 1})
        client = (await c.post(path + "/systems", json={"system": "A"})).json()
        headers = {**auth(client["token"]), "Idempotency-Key": "bad-delivery"}
        a, b = [await c.post(path + "/invoke", headers=headers, json=data(spec)) for _ in range(2)]
        assert a.status_code == b.status_code == 502
        assert a.json() == b.json()
        assert a.json()["result"] is None and a.json()["error"] == "Employee execution failed"
        run = (await c.get("runs/" + a.json()["run_id"])).json()
        assert run["status"] == "failed"
        assert "field:" + spec["outputs"][0]["name"] in run["acceptance_failures"]
