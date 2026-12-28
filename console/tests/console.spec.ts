import { test, expect } from "@playwright/test";

test("overview, delegation, approval, stream, trace and usage", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto("/#overview");
  await expect(page.getByText("运行趋势")).toBeVisible();
  await page.getByLabel("统计周期").selectOption("7d");
  await expect(page.locator(".pie")).toBeVisible();
  await page.getByRole("button", { name: "新建任务", exact: true }).click();
  await page.getByLabel("执行 Agent").selectOption("Supervisor");
  await page.getByPlaceholder("输入要交给 Agent 的任务…").fill("委派检查");
  await page.getByText("创建并运行").click();
  await page.getByText("实时事件").click();
  await expect(
    page.getByText("delegation.started", { exact: true }),
  ).toBeVisible();
  await expect(page.getByText(/审批有效期至/)).toBeVisible();
  await page.getByText("批准执行").click();
  await expect(page.locator(".answer")).toContainText("样本检查已完成");
  await expect(
    page.getByText("delegation.completed", { exact: true }),
  ).toBeVisible();
  await page.getByText("执行树").click();
  await expect(page.locator(".tree .tree")).toContainText("RiskGuard");
  await page.locator(".tree summary").first().click();
  await expect(
    page.getByText("Attempt 1", { exact: false }).first(),
  ).toBeVisible();
  await page.locator(".tabs").getByText("用量与成本").click();
  await expect(page.getByText("模型明细")).toBeVisible();
  await page.getByText("重新运行").click();
  await expect(page.getByText("拒绝")).toBeVisible();
  await page.getByText("拒绝").click();
  await expect(page.locator(".answer")).toContainText("复核未通过");
  expect(errors).toEqual([]);
});

test("chat session and resource management", async ({ page }) => {
  await page.goto("/#chat");
  await page.getByLabel("消息", { exact: true }).fill("检查样本");
  await page.getByRole("button", { name: "发送", exact: true }).click();
  await expect(page.getByText(/当前为离线演示/)).toBeVisible();
  await page.getByRole("button", { name: "归档会话" }).click();
  await expect(page.getByText("会话已归档", { exact: false })).toBeVisible();
  await page.getByRole("button", { name: "恢复会话" }).click();
  await page.locator("nav").getByText("记忆管理").click();
  await page.getByText("写入记忆").click();
  await page.getByLabel("记忆键").fill("测试偏好");
  await page.getByRole("textbox", { name: "内容", exact: true }).fill("中文");
  await page.getByText("保存记忆").click();
  await expect(page.getByText("测试偏好")).toBeVisible();
  await page
    .locator(".separated")
    .filter({ hasText: "测试偏好" })
    .getByLabel("编辑记忆")
    .click();
  await page.getByRole("textbox", { name: "内容", exact: true }).fill("双语");
  await page.getByText("保存记忆").click();
  await expect(page.getByText("双语")).toBeVisible();
  await page.locator("nav").getByText("产物管理").click();
  const download = page.waitForEvent("download");
  await page.getByText("下载", { exact: true }).click();
  expect((await download).suggestedFilename()).toBe("市场观察.md");
  await page.getByText("写入工作空间", { exact: true }).click();
  await page.getByText("确认", { exact: true }).click();
  await page.locator("nav").getByText("工作空间", { exact: true }).click();
  await expect(page.getByText("市场观察.md")).toBeVisible();
  await page.getByText("切换到此空间").click();
  await expect(page.getByText("暂无数据")).toBeVisible();
});

test("responsive navigation, search and role availability", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/#overview");
  await expect(page.getByText("最近任务")).toBeVisible();
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(390);
  await page.getByLabel("展开菜单").click();
  await page.locator("nav").getByText("任务中心").click();
  await page.getByPlaceholder("搜索任务或 ID").fill("复核");
  await expect(page.locator("tbody tr").first()).toContainText("复核");
  await page.getByRole("button", { name: "搜索", exact: true }).click();
  await page.getByPlaceholder("输入任务内容、ID 或 Agent 名称").fill("Analyst");
  await page.getByRole("button", { name: "Analyst", exact: true }).click();
  await page.getByText("暂停入口").click();
  await page.getByText("确认", { exact: true }).click();
  await expect(page.getByText("恢复入口")).toBeVisible();
});

test("inspect regressions, retest a baseline and publish a dataset", async ({
  page,
}) => {
  await page.goto("/#evaluations");
  await expect(page.getByText("评测未通过")).toBeVisible();
  await page.getByText("新增回归 1").click();
  await expect(page.locator("tbody tr")).toHaveCount(1);
  await page.getByText("signature", { exact: true }).click();
  await expect(page.locator(".answer")).toContainText("Analyst 已收到任务");
  await expect(page.getByText("基线回答 · Researcher")).toBeVisible();
  await page.getByText("查看执行树").click();
  await expect(page.getByText("重新运行")).toHaveCount(0);
  await page.getByText("返回评测").click();
  await page.getByText("设为基线重测").click();
  await page.getByLabel("被测 Agent").selectOption("Researcher");
  await page.getByText("开始评测").click();
  await expect(page.getByText("评测通过", { exact: true })).toBeVisible();
  await expect(page.getByText("修复 1")).toBeVisible();
  const download = page.waitForEvent("download");
  await page.getByText("导出报告").click();
  expect((await download).suggestedFilename()).toMatch(/^report-.*\.json$/);
  await page.getByText("新建评测集", { exact: true }).click();
  const editor = page.getByLabel("评测集 JSON");
  await editor.fill('{"name":"空集","cases":[]}');
  await page.getByText("保存评测集").click();
  await expect(page.locator("[role=dialog] .negative")).toContainText("cases");
  await editor.fill(
    JSON.stringify({
      name: "新集",
      cases: [{ id: "sample", input: "均值", expect: { contains: ["13"] } }],
    }),
  );
  await page.getByText("保存评测集").click();
  await page
    .locator(".pad")
    .filter({ hasText: "新集" })
    .getByText("评测", { exact: true })
    .click();
  await page.getByLabel("被测 Agent").selectOption("Researcher");
  await page.getByText("开始评测").click();
  await expect(page.getByText("评测通过", { exact: true })).toBeVisible();
  await expect(page.locator("tbody tr")).toContainText("sample");
  await page.getByText("评测历史").click();
  await expect(page.locator("tbody tr").first()).toContainText("新集");
});

test("network retry reuses the committed task and run", async ({ page }) => {
  const attempts = new Map<string, string[]>();
  await page.route(/\/v1\/tasks(?:\/[^/]+\/runs)?$/, async (route) => {
    const request = route.request();
    if (request.method() !== "POST") return route.continue();
    const path = new URL(request.url()).pathname;
    const keys = attempts.get(path) ?? [];
    keys.push(request.headers()["idempotency-key"]);
    attempts.set(path, keys);
    const result = await route.fetch();
    expect(result.ok()).toBeTruthy();
    if (keys.length === 1) return route.abort("failed");
    return route.fulfill({ response: result });
  });
  await page.goto("/#chat");
  await page.getByLabel("消息", { exact: true }).fill("模拟响应丢失");
  await page.getByRole("button", { name: "发送", exact: true }).click();
  await expect(page.getByText(/当前为离线演示/)).toBeVisible();
  expect(attempts.size).toBe(2);
  for (const keys of attempts.values()) {
    expect(keys[0]).toBeTruthy();
    expect(keys).toEqual([keys[0], keys[0]]);
  }
});

test("run budget, recorded inputs, isolated replay and regression draft", async ({
  page,
}) => {
  await page.goto("/#overview");
  async function submit(limit: string) {
    await page.getByRole("button", { name: "新建任务", exact: true }).click();
    await page.getByLabel("执行 Agent").selectOption("Researcher");
    await page
      .getByPlaceholder("输入要交给 Agent 的任务…")
      .fill("核对离线数据");
    await page.getByText("任务树总预算（可选）").click();
    await page.getByLabel("Token 上限").fill(limit);
    await page.getByText("创建并运行").click();
  }
  await submit("8000");
  await expect(page.locator(".answer")).toContainText("离线演示");
  await page.getByText("调试与回放").click();
  await expect(page.getByText(/572 \/ 8,000/)).toBeVisible();
  await page.getByRole("button", { name: "步骤 1 · 尝试 1" }).click();
  await expect(page.locator("pre")).toContainText("核对离线数据");
  await page.getByText("开始回放").click();
  await expect(page.getByText(/回放完成/)).toBeVisible();
  await page.getByRole("link", { name: "运行概览" }).click();
  await submit("0");
  await expect(page.locator(".answer")).toContainText("token budget");
  await page.getByText("调试与回放").click();
  await page.getByLabel("期望包含的文本").fill("均值为 13");
  await page.getByText("生成用例草稿").click();
  await expect(page.getByLabel("用例 JSON")).toHaveValue(/source_run_id/);
  await page.getByLabel("评测集名称").fill("预算故障回归");
  await page.getByText("确认并发布评测集").click();
  await page.getByRole("button", { name: "评测集", exact: true }).click();
  await expect(page.getByText("预算故障回归").first()).toBeVisible();
});
