import { test, expect } from "@playwright/test";

test("copy, edit and confirm deletion of a published employee from the card", async ({
  page,
}) => {
  await page.goto("/#people");
  const more = (name: string) =>
    page.getByRole("button", { name: "更多操作 · " + name, exact: true });
  const item = (name: string) => page.getByRole("menuitem", { name });
  await more("财务报销专员").click();
  await item("复制").click();
  await expect(page.getByLabel("员工名称")).toHaveValue("财务报销专员副本");
  await page.getByText("发布 v1").click();
  await page.getByText("确认发布").click();
  await expect(page.getByText("测试调用", { exact: true })).toBeDisabled();
  await page.getByLabel("业务系统名称").fill("内部 OA & 测试");
  await page.getByText("添加系统").click();
  const dialog = page.getByRole("dialog");
  await dialog.getByText("已保存密钥").click();
  const home = page.getByRole("navigation").getByText("数字员工");
  await home.click();
  await more("财务报销专员副本").click();
  await item("编辑").click();
  await page.getByLabel("员工名称").fill("待清理的员工");
  await expect(page.getByText("已保存 · r2")).toBeVisible();
  await home.click();
  await page.setViewportSize({ width: 390, height: 844 });
  const target = more("待清理的员工");
  await target.click();
  await item("删除").click();
  await expect(dialog).toContainText("待清理的员工");
  await expect(dialog).toContainText("财务报销专员副本");
  await expect(dialog).toContainText("内部 OA & 测试");
  await expect(dialog).toContainText("历史运行记录会保留");
  await dialog.getByText("取消").click();
  await expect(target).toBeVisible();
  await target.click();
  await item("删除").click();
  await dialog.getByRole("button", { name: "确认删除" }).click();
  await expect(target).toHaveCount(0);
  await page.reload();
  await expect(more("财务报销专员")).toBeVisible();
  await expect(target).toHaveCount(0);
});

test("control the expense inputs and review the HR example on mobile", async ({
  page,
}) => {
  await page.goto("/");
  await page.getByLabel("按部门筛选").selectOption("财务部");
  await expect(page.locator("article")).toHaveCount(1);
  await page.getByRole("button", { name: "试运行" }).click();
  await expect(page.getByRole("status")).toContainText("高出 100.00 元");
  await page.getByLabel("报销金额", { exact: true }).fill("1160");
  await page.getByLabel("已交凭证").fill("发票、行程单");
  await page.getByText("运行样例").click();
  await expect(page.getByRole("status")).toContainText("凭证齐全");
  await expect(page.getByRole("status")).toContainText("与报销金额一致");
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole("navigation").getByText("数字员工").click();
  await page.getByPlaceholder("搜索名称、职责或能力").fill("简历");
  await page.getByRole("button", { name: "试运行" }).click();
  await expect(page.getByRole("status")).toContainText("使用 Redis");
  await page
    .getByRole("textbox", { name: "简历摘要", exact: true })
    .fill("使用 Python, SQL 和 Redis");
  await page.getByText("运行样例").click();
  await expect(page.getByRole("status")).toContainText("Python、SQL、Redis");
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(390);
});
test("create, configure, persist, publish and bind an employee through the runtime", async ({
  page,
}) => {
  const calls: string[] = [];
  page.on("request", (req) => {
    if (req.url().includes("/v1/")) calls.push(req.url());
  });
  await page.goto("/");
  await page.getByText("创建数字员工").click();
  await page.getByText("从空白开始").click();
  await page.getByText("发布 v1").click();
  await expect(page.getByRole("alert")).toContainText("岗位定义");
  await page.getByLabel("员工名称").fill("供应商问询专员");
  await page.getByLabel("所属部门").fill("运营部");
  await page.getByLabel("岗位职责").fill("识别供应商咨询并列出关键词");
  await page.getByLabel("职责边界").fill("不创建工单");
  await page.getByText("配置能力").click();
  await page.getByRole("button", { name: /关键词提取/ }).click();
  await page.getByText("输入与交付", { exact: true }).click();
  await page.getByLabel("输入内容 2").fill("提醒开具发票");
  await page.getByLabel("输入内容 3").fill("订单、发票");
  await page.getByLabel("交付内容 1").fill("咨询分类为{{关键词提取}}");
  await page.getByText("运行样例").click();
  await expect(page.getByRole("status")).toContainText("咨询分类为发票");
  await expect(page.getByText(/已保存 · r/)).toBeVisible();
  await page.reload();
  await expect(page.getByLabel("员工名称")).toHaveValue("供应商问询专员");
  await page.getByText("发布 v1").click();
  await page.getByText("确认发布").click();
  await expect(page.getByText("测试调用", { exact: true })).toBeDisabled();
  await page.getByLabel("业务系统名称").fill("内部 OA");
  await page.getByText("添加系统").click();
  const grant = page.getByRole("dialog");
  const key = await grant.locator("pre").innerText();
  await grant.getByText("已保存密钥").click();
  const path = await page.locator(".s-endpoint").innerText();
  const invoke = () =>
    page.request.post(path.replace("POST ", ""), {
      headers: { Authorization: "Bearer " + key },
      data: { 请求内容: "供应商咨询", 正文: "开具发票", 关键词: "发票" },
    });
  const response = await invoke();
  expect(response.status()).toBe(200);
  expect((await response.json()).result.处理摘要).toEqual("咨询分类为发票");
  await page.getByText("测试调用", { exact: true }).click();
  await expect(page.locator("pre")).toContainText("咨询分类为发票");
  await page.getByText("编辑岗位").click();
  await page.getByLabel("员工名称").fill("更名测试");
  await page.getByText("接入 v1").click();
  await expect(
    page.locator("h2").filter({ hasText: "供应商问询专员" }),
  ).toBeVisible();
  await expect(page.getByText(/当前有未发布/)).toBeVisible();
  await page.getByLabel("请求正文").fill("{}");
  await page.getByText("测试调用", { exact: true }).click();
  await expect(page.getByRole("alert")).toContainText("请求内容");
  expect(calls.some((c) => c.endsWith("/debug"))).toBe(true);
  await page.getByText("撤销接入", { exact: true }).click();
  await page.getByRole("dialog").getByText("确认", { exact: true }).click();
  await expect(page.getByText("测试调用", { exact: true })).toBeDisabled();
  expect((await invoke()).status()).toBe(403);
});
test("create from template, discard a draft and visit the original console", async ({
  page,
}) => {
  await page.goto("/#people");
  await expect(page.getByText("新建岗位")).toBeVisible();
  const count = await page.locator("article").count();
  await page.getByText("新建岗位").click();
  await page.getByRole("dialog").getByText("招聘专员").click();
  await page.getByText("删除草稿").click();
  await page.getByRole("dialog").getByText("确认删除", { exact: true }).click();
  await expect(page.locator("article")).toHaveCount(count);
  await page.getByText("能力库", { exact: true }).click();
  await expect(page.getByText("金额核对")).toHaveCount(0);
  await expect(
    page.getByRole("heading", { name: "sample.lookup" }),
  ).toBeVisible();
  await expect(page.getByText("sample-comparison")).toBeVisible();
  await expect(page.getByText("添加到数字员工").first()).toBeDisabled();
  await page.getByRole("button", { name: /Skills/ }).click();
  await expect(page.locator("article")).toHaveCount(1);
  await page.getByPlaceholder("搜索工具、Skill 或服务").fill("missing");
  await expect(page.getByText("没有匹配的能力")).toBeVisible();
  await page.getByText("开发控制台").click();
  await expect(page.getByText("运行趋势")).toBeVisible();
  await page.getByText("数字员工", { exact: true }).click();
  await expect(page.getByText("创建数字员工")).toBeVisible();
});

test("one recruiter screens a resume, drafts a JD and prepares an interview", async ({
  page,
}) => {
  await page.route("**/v1/digital-employees/catalog", async (route) => {
    const response = await route.fetch();
    const data = await response.json();
    await route.fulfill({
      response,
      json: { ...data, models: { ...data.models, ollama: "本地模型" } },
    });
  });
  await page.goto("/");
  await page.getByText("创建数字员工").click();
  await page.getByRole("dialog").getByText("招聘专员").click();
  await expect(page.getByLabel("工作要求")).toHaveValue(
    /招聘需求.*简历.*面试提纲/,
  );
  await page.getByText("简历筛选 · 评分规则").click();
  await expect(page.getByLabel("评分规则")).toHaveValue(/70%/);
  await expect(page.getByText("岗位能力", { exact: true })).toHaveCount(0);
  await page.getByLabel("上传文件 · 简历正文").setInputFiles({
    name: "sample.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("测试简历，4 年相关经验"),
  });
  await expect(
    page.getByRole("textbox", { name: "简历正文", exact: true }),
  ).toHaveValue("测试简历，4 年相关经验");
  await page.getByText("重置样例").click();
  await expect(
    page.getByRole("textbox", { name: "简历正文", exact: true }),
  ).toHaveValue(/SQL/);
  await page.getByRole("button", { name: "招聘需求整理", exact: true }).click();
  await expect(
    page.getByRole("textbox", { name: "用人部门需求", exact: true }),
  ).toBeVisible();
  await expect(page.getByLabel("上传文件 · 简历正文")).toHaveCount(0);
  await page.route("**/v1/digital-employees/*/debug", async (route) => {
    const { input } = route.request().postDataJSON();
    expect(input.事项).toBe("招聘需求整理");
    expect(input.简历正文).toBeUndefined();
    await route.fulfill({
      json: {
        run_id: "demo-test",
        result: {
          reference: input.需求编号,
          jd: "岗位描述示例",
          questions: "何时到岗？",
        },
      },
    });
  });
  await page.getByText("运行 Prompt", { exact: true }).click();
  await expect(page.getByRole("status")).toContainText("岗位描述草稿");
  await expect(page.getByRole("status")).not.toContainText("软匹配度");
  await page.getByRole("button", { name: "面试提纲", exact: true }).click();
  await expect(page.getByLabel("面试重点")).toBeVisible();
  await expect(page.getByRole("status")).toHaveCount(0);
  await page.getByRole("button", { name: "简历筛选", exact: true }).click();
  await expect(page.getByLabel("上传文件 · 简历正文")).toHaveCount(1);
  await page.getByText("高级 · 输入与交付").click();
  await page.getByText("添加事项", { exact: true }).click();
  await page.locator("summary").filter({ hasText: "新事项" }).click();
  await page.getByLabel("事项名称").last().fill("面试反馈整理");
  await expect(page.getByText(/已保存 · r/)).toBeVisible();
  await page.reload();
  await page.getByRole("button", { name: "面试反馈整理" }).click();
  await expect(page.getByLabel("请求内容", { exact: true })).toBeVisible();
  await page.getByText("删除草稿").click();
  await page.getByRole("dialog").getByText("确认删除", { exact: true }).click();
});

test("one finance employee selects tasks and references the shared handbook", async ({
  page,
}) => {
  await page.route("**/v1/digital-employees/catalog", async (route) => {
    const response = await route.fetch();
    const data = await response.json();
    await route.fulfill({
      response,
      json: { ...data, models: { ...data.models, ollama: "本地模型" } },
    });
  });
  const knowledgeRequests: string[] = [];
  page.on("request", (req) => {
    if (req.url().includes("/digital-employees/knowledge"))
      knowledgeRequests.push(new URL(req.url()).search);
  });
  await page.goto("/");
  await page.getByText("创建数字员工").click();
  await page.getByRole("dialog").getByText("财务专员").click();
  const prompt = page.getByLabel("工作要求");
  await expect(prompt).toHaveValue(/员工手册/);
  await expect(prompt).not.toHaveValue(/500/);
  await expect(page.getByRole("checkbox", { name: "员工手册" })).toBeChecked();
  expect(knowledgeRequests).toEqual(["?summary=true"]);
  await page.route("**/digital-employees/*/debug", (route) =>
    route.fulfill({
      json: {
        run_id: "test",
        citations: [
          {
            id: "employee-handbook",
            version: 1,
            title: "员工手册",
            section: "差旅住宿报销",
          },
        ],
        knowledge_chars: 558,
        knowledge_mode: "okf",
        result: { decision: "RETURN", reason: "超出 100 元" },
      },
    }),
  );
  await page.getByText("运行 Prompt", { exact: true }).click();
  await expect(
    page.getByText(/OKF · 本次检索到 1 个片段，正文共 558 个字符/),
  ).toBeVisible();
  await page.getByLabel("上传发票 · 申报金额").setInputFiles(
    ["0.10", "0.20"].map((amount) => ({
      name: amount + ".txt",
      mimeType: "text/plain",
      buffer: Buffer.from("价税合计：" + amount),
    })),
  );
  await expect(page.getByLabel("申报金额", { exact: true })).toHaveValue(
    "600.00",
  );
  await page.getByText("填入合计").click();
  await expect(page.getByLabel("申报金额", { exact: true })).toHaveValue(
    "0.30",
  );
  await page.getByRole("button", { name: "工资核算", exact: true }).click();
  await expect(page.getByLabel("基本工资", { exact: true })).toHaveValue(
    "12000",
  );
  await expect(page.getByLabel("出差城市", { exact: true })).toHaveCount(0);
  await page.getByRole("button", { name: "办公用品报销", exact: true }).click();
  await expect(page.getByLabel("发票金额明细", { exact: true })).toBeVisible();
  await expect(page.getByText("岗位能力", { exact: true })).toHaveCount(0);
  await expect(page.getByLabel("单位限额")).toHaveCount(0);
  const saved = page.waitForResponse(
    (r) => r.url().endsWith("/draft") && r.request().method() === "PUT",
  );
  await prompt.fill((await prompt.inputValue()) + "请列明出处。");
  expect((await saved).ok()).toBe(true);
  await page.reload();
  await expect(prompt).toHaveValue(/请列明出处/);
  await page.getByText("删除草稿").click();
  await page.getByRole("dialog").getByText("确认删除", { exact: true }).click();
});

test("the catalog default wins over option order and model changes belong to one draft", async ({
  page,
}) => {
  await page.route("**/v1/digital-employees/catalog", async (route) => {
    const response = await route.fetch();
    const data = await response.json();
    await route.fulfill({
      response,
      json: {
        ...data,
        default_model: "codex",
        models: { ...data.models, ollama: "Ollama", codex: "Codex CLI" },
      },
    });
  });
  await page.goto("/#people");
  await page.getByText("创建数字员工").click();
  await page.getByRole("dialog").getByText("从空白开始").click();
  const selector = page.getByLabel("执行模型");
  await expect(selector).toHaveValue("codex");
  const saved = page.waitForResponse(
    (r) => r.url().endsWith("/draft") && r.request().method() === "PUT",
  );
  await selector.selectOption("ollama");
  expect((await saved).ok()).toBe(true);
  await page.reload();
  await expect(selector).toHaveValue("ollama");
  await page.getByText("删除草稿").click();
  await page.getByRole("dialog").getByText("确认删除", { exact: true }).click();
  await page.getByText("创建数字员工").click();
  await page.getByRole("dialog").getByText("招聘专员").click();
  await expect(selector).toHaveValue("codex");
  await page.getByText("删除草稿").click();
  await page.getByRole("dialog").getByText("确认删除", { exact: true }).click();
});

test("attach a registered Skill to a Prompt employee and manage its dependencies", async ({
  page,
}) => {
  await page.route("**/v1/digital-employees/catalog", async (route) => {
    const response = await route.fetch();
    const data = await response.json();
    await route.fulfill({
      response,
      json: { ...data, models: { ...data.models, ollama: "本地模型" } },
    });
  });
  await page.goto("/");
  await page.getByText("创建数字员工").click();
  await page.getByText("从空白开始").click();
  await page.getByLabel("员工名称").fill("样本评估员");
  await expect(page.getByText("已保存 · r2")).toBeVisible();
  await page.getByRole("navigation").getByText("能力库").click();
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(
    page.locator("article").filter({ hasText: "写入工具" }).getByRole("button"),
  ).toHaveCount(0);
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(390);
  await page
    .locator("article")
    .filter({ hasText: "sample-comparison" })
    .getByText("添加到数字员工")
    .click();
  await page
    .getByLabel("选择数字员工")
    .selectOption({ label: "样本评估员 · 未设置部门" });
  await page.getByText("添加到草稿").click();
  await expect(page.getByText(/由 Skill 启用/)).toBeVisible();
  await page.reload();
  const skill = page.getByRole("button", { name: /sample-comparison/ });
  await expect(skill).toHaveAttribute("aria-pressed", "true");
  await skill.click();
  await expect(page.getByText("已保存 · r4")).toBeVisible();
  await page.getByText(/MCP 工具与 Skills · 已选 0/).click();
  await page.getByRole("button", { name: /^sample\.lookup/ }).click();
  await expect(page.getByText("已保存 · r5")).toBeVisible();
  await page.reload();
  await expect(
    page.getByRole("button", { name: /^sample\.lookup/ }),
  ).toHaveAttribute("aria-pressed", "true");
  await page.getByText("删除草稿").click();
  await page.getByRole("dialog").getByText("确认删除", { exact: true }).click();
});

test("new handbook editions preserve the historical document", async ({
  page,
}) => {
  await page.goto("/#knowledge");
  await page.getByRole("button", { name: "新增文档" }).click();
  await page.getByLabel("文档标题").fill("售后指南");
  await page.getByLabel("文档正文").fill("## 售后服务\n\n请在 3 天内回复。");
  await page.getByRole("button", { name: "发布 v1" }).click();
  await page.getByRole("button", { name: "编辑文档" }).click();
  await page.getByLabel("文档正文").fill("## 售后服务\n\n请在 2 天内回复。");
  await page.getByRole("button", { name: "发布 v2" }).click();
  await expect(page.locator(".kb-reader")).toContainText("2 天");
  await page.getByLabel("文档版本").selectOption("1");
  await expect(page.locator(".kb-reader")).toContainText("3 天");
});

test("import a long handbook and navigate to the final chapters", async ({
  page,
}) => {
  await page.goto("/#knowledge");
  await page.getByRole("button", { name: "新增文档" }).click();
  await page
    .locator('.kb-paper input[type="file"]')
    .setInputFiles("../examples/employee_handbook.md");
  const body = page.getByLabel("文档正文");
  await expect(body).toHaveValue(/离职结算与证明补开/);
  expect((await body.inputValue()).length).toBeGreaterThan(16000);
  await page.getByLabel("文档标题").fill("大文件导入测试");
  await page.getByRole("button", { name: "发布 v1" }).click();
  await expect(
    page.getByRole("heading", { name: "大文件导入测试" }),
  ).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  await page
    .getByLabel("跳转到章节")
    .selectOption({ label: "离职结算与证明补开" });
  await expect(
    page.getByRole("heading", { name: "离职结算与证明补开" }),
  ).toBeInViewport();
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(390);
});

test("OKF handbook aliases, export and routing by edition", async ({
  page,
}) => {
  await page.goto("/#knowledge");
  await page.getByRole("button", { name: "新增文档" }).click();
  await page.getByLabel("文档标题").fill("员工假期规则");
  await page.getByLabel("读取方式").selectOption("okf");
  await page.getByLabel("文档正文").fill("## 调休申请\n先提交申请。");
  await page.getByLabel("章节别名").fill("调休申请 = 申请调休 | 补休手续");
  await page.getByRole("button", { name: "发布 v1" }).click();
  const exporting = page.waitForEvent("download");
  await page.getByRole("button", { name: "导出 OKF" }).click();
  expect((await exporting).suggestedFilename()).toBe("员工假期规则-v1.okf.zip");
  await page.getByRole("button", { name: "编辑文档" }).click();
  await expect(page.getByLabel("章节别名")).toHaveValue(/补休手续/);
  await page.getByLabel("读取方式").selectOption("rag");
  await page.getByRole("button", { name: "发布 v2" }).click();
  await expect(page.locator(".kb-paper")).toContainText("RAG · 章节检索");
  await expect(page.getByRole("button", { name: "导出 OKF" })).toHaveCount(0);
  await page.getByLabel("文档版本").selectOption("1");
  await expect(page.getByRole("button", { name: "导出 OKF" })).toBeVisible();
  await page.getByLabel("搜索文档").fill("先提交申请");
  await expect(page.locator(".kb-index button")).toHaveCount(1);
});

test("review invoice totals before submitting, then import a resume into the rules template", async ({
  page,
}) => {
  await page.goto("/#people/expense-review/trial");
  await expect(page.getByRole("status")).toContainText("高出 100.00 元");
  const file = (name: string, text: string) => ({
    name,
    mimeType: "text/plain",
    buffer: Buffer.from(text),
  });
  const upload = page.getByLabel("上传发票 · 发票金额明细");
  const details = page.getByLabel("发票金额明细", { exact: true });
  await upload.setInputFiles([
    file(
      "电子发票.txt",
      "金额：1000.00 税额：130.00 价税合计（小写）￥1,130.00",
    ),
    file("凭证.txt", "税额：10.00"),
  ]);
  await expect(page.getByLabel("含税金额 · 电子发票.txt")).toHaveValue(
    "1130.00",
  );
  await expect(page.getByText("运行样例")).toBeDisabled();
  await expect(page.getByText("填入明细")).toBeDisabled();
  await page.getByLabel("含税金额 · 凭证.txt").fill("130");
  await expect(page.getByText("合计 1260.00 元")).toBeVisible();
  await page.getByText("填入明细").click();
  await expect(details).toHaveValue("1130.00, 130");
  await page.getByText("运行样例").click();
  await expect(page.getByRole("status")).toContainText("与报销金额一致");
  await upload.setInputFiles([
    file("a.txt", "价税合计 1.01"),
    file("bad.pdf", "bad"),
  ]);
  await expect(page.getByRole("alert")).toContainText("bad.pdf");
  await expect(details).toHaveValue("1130.00, 130");
  await page.goto("/#people/resume-review/trial");
  await page
    .getByLabel("上传文件 · 简历摘要")
    .setInputFiles(file("简历.txt", "有 Redis 开发经验"));
  await expect(
    page.getByRole("textbox", { name: "简历摘要", exact: true }),
  ).toHaveValue("有 Redis 开发经验");
  await page.getByText("运行样例").click();
  await expect(page.getByRole("status")).toContainText("Redis");
});

test("test a release with business data and files in one request", async ({
  page,
  context,
}) => {
  const posts: string[] = [];
  page.on("request", (req) => {
    if (req.method() === "POST") posts.push(new URL(req.url()).pathname);
  });
  await page.goto("/#connections/expense-review");
  const body = page.getByLabel("请求正文");
  const run = page.getByRole("button", { name: "测试调用", exact: true });
  const invoice = (name: string, amount: string) => ({
    name,
    mimeType: "text/plain",
    buffer: Buffer.from("价税合计（小写）￥" + amount),
  });
  await page
    .getByLabel("上传发票", { exact: true })
    .setInputFiles([invoice("一.txt", "800.00"), invoice("二.txt", "360.00")]);
  await expect(body).not.toHaveValue(/发票金额明细/);
  expect(JSON.parse(await body.inputValue()).报销金额).toBe("1260");
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await page.getByRole("button", { name: "复制 cURL" }).click();
  await expect(page.getByText("已复制", { exact: true })).toBeVisible();
  const curl = await page.evaluate(() => navigator.clipboard.readText());
  expect(curl).toContain("--form-string 'input=");
  expect(curl).toContain('files=@"./二.txt"');
  expect(curl).toContain("/invoke");
  expect(posts).toEqual([]);
  await run.click();
  await expect(page.locator("pre")).toContainText("发票合计 1160.00 元");
  await expect(page.locator("pre")).toContainText("高出 100.00 元");
  expect(posts).toEqual(["/v1/digital-employees/expense-review/test"]);
  await page.getByLabel("移除 一.txt").click();
  await expect(page.locator("pre")).toHaveCount(0);
  await page.getByText("重置样例").click();
  await expect(body).toHaveValue(/发票金额明细/);
  await expect(page.getByText("二.txt", { exact: true })).toHaveCount(0);

  await page.goto("/#connections/resume-review");
  await page.getByLabel("上传文件 · 简历摘要").setInputFiles({
    name: "resume.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("Python、SQL 和 Redis"),
  });
  await expect(body).not.toHaveValue(/简历摘要/);
  await run.click();
  await expect(page.locator("pre")).toContainText("Python、SQL、Redis");
  expect(posts).toEqual([
    "/v1/digital-employees/expense-review/test",
    "/v1/digital-employees/resume-review/test",
  ]);
});
