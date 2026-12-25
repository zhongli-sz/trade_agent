---
name: sample-comparison
description: 比较两个模拟样本，给出差值和数据来源。
version: "1.0"
requires:
  tools: [demo__sample_lookup, difference]
resources: [references/method.md]
---

1. 使用 read_skill_resource 读取 references/method.md 中的计算口径。
2. 并行调用 demo__sample_lookup 获取 A 和 B 的模拟值。
3. 用本地工具 difference 计算差值。
4. 报告两个原始值、差值和数据来源，注明数据为模拟样本。
