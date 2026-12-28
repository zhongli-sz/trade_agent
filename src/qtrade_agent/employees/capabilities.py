"""Bounded read-only operations. Only this trusted catalog can be selected in Studio."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class Capability:
    key: str
    description: str
    requires: tuple[str, ...]
    compute: Callable[..., str]


def parts(value: str):
    return [part.strip() for part in re.split(r"[、，,;；\n]", value) if part.strip()]


def amounts(value: str):
    items = parts(value)
    if not items or any(not re.fullmatch(r"[0-9]{1,10}(?:\.[0-9]{1,2})?", item) for item in items):
        raise ValueError("金额须为非负数字，多笔用逗号分隔，最多保留两位小数")
    return [Decimal(item) for item in items]


def expense(requested, invoices):
    total = sum(amounts(invoices))
    values = amounts(requested)
    if len(values) != 1:
        raise ValueError("请填写一笔报销金额")
    diff = values[0] - total
    result = (
        "与报销金额一致"
        if not diff
        else f"报销金额{'高出' if diff > 0 else '低于'} {abs(diff):.2f} 元"
    )
    return f"发票合计 {total:.2f} 元，{result}"


def keywords(text, terms, *, missing=False):
    body = text.casefold()
    return [word for word in parts(terms) if (word.casefold() in body) != missing]


def questions(terms, text):
    return (
        " ".join(f"能否介绍一次使用 {w} 的项目经历？" for w in keywords(text, terms, missing=True))
        or "请举例说明相关技能在项目中的应用。"
    )


def quotes(value):
    prices = amounts(value)
    return f"{min(prices):.2f} 元 至 {max(prices):.2f} 元"


def receipts(required, supplied):
    have = set(parts(supplied))
    return "、".join(v for v in parts(required) if v not in have) or "凭证齐全"


def limit_check(amount: str, units: str, rate: str) -> tuple[str, str]:
    """Apply the caller's unit standard without embedding its workflow or rate table."""
    requested, prices = amounts(amount), amounts(rate)
    if len(requested) != 1 or len(prices) != 1 or not re.fullmatch(r"[1-9][0-9]{0,5}", units):
        raise ValueError("需要单笔申报金额、单项标准和正整数计费数量")
    if requested[0] <= 0 or prices[0] <= 0:
        raise ValueError("申报金额和单位限额必须为正")
    ceiling = int(units) * prices[0]
    excess = requested[0] - ceiling
    reason = f"申报 {requested[0]:.2f} 元，限额 {prices[0]:.2f} × {units} = {ceiling:.2f} 元。"
    if excess > 0:
        return "RETURN", reason + f"超出标准 {excess:.2f} 元，请调整后重新提交。"
    return "APPROVE", reason + "未超出标准。"


LIMIT_FIELDS = ("申报金额", "计费数量", "单位限额")


CATALOG = {
    "金额核对": Capability(
        "check_amount", "逐笔加总发票，与申请金额对比", ("报销金额", "发票金额明细"), expense
    ),
    "凭证检查": Capability(
        "check_receipts", "检查凭证清单并列出缺失项", ("所需凭证", "已交凭证"), receipts
    ),
    "技能匹配": Capability(
        "match_skills",
        "标注简历中出现的岗位技能词",
        ("岗位技能", "简历摘要"),
        lambda terms, text: "、".join(keywords(text, terms)) or "未找到直接匹配的技能词",
    ),
    "面试要点": Capability(
        "interview_topics", "将简历未提及的技能转为面试问题", ("岗位技能", "简历摘要"), questions
    ),
    "条款检查": Capability(
        "check_clauses",
        "找出正文中未出现的条款名称",
        ("正文", "关键词"),
        lambda text, terms: (
            "、".join(keywords(text, terms, missing=True)) or "均已提及，内容仍需人工复核"
        ),
    ),
    "关键词提取": Capability(
        "extract_keywords",
        "从正文中提取指定的关键词",
        ("正文", "关键词"),
        lambda text, terms: "、".join(keywords(text, terms)) or "未找到匹配词",
    ),
    "回复草稿": Capability(
        "draft_reply",
        "按咨询主题生成客服回复示例",
        ("正文",),
        lambda text: (
            "您好，请提供订单编号，我们会为您核实最新的物流进度。"
            if "物流" in text
            else "您好，感谢您的反馈，我们将核实具体情况后与您联系。"
        ),
    ),
    "报价比较": Capability("compare_quotes", "展示含税报价的最高与最低值", ("含税报价",), quotes),
    "差额计算": Capability(
        "price_spread",
        "计算最大报价差额",
        ("含税报价",),
        lambda value: f"{max(amounts(value)) - min(amounts(value)):.2f} 元",
    ),
    "限额判定": Capability(
        "check_limit",
        "按单位限额和数量判断，返回 APPROVE 或 RETURN",
        LIMIT_FIELDS,
        lambda *args: limit_check(*args)[0],
    ),
    "限额说明": Capability(
        "explain_limit",
        "说明限额计算依据、超额金额与处理建议",
        LIMIT_FIELDS,
        lambda *args: limit_check(*args)[1],
    ),
}


def skill_mentions(skills: list[str], text: str) -> tuple[list[str], list[str]]:
    matched, missing = [], []
    for skill in skills:
        # Do not count JavaScript as Java or MySQL as SQL.
        pattern = r"(?<![a-z0-9_])" + re.escape(skill) + r"(?![a-z0-9_])"
        found = any(
            not re.search(
                r"(?:不熟悉|不会|未使用过?|不了解|没有|无|不懂|未掌握|no)\s*$",
                text[: m.start()],
                re.IGNORECASE,
            )
            and not re.match(r"\s*(?:不熟悉|未使用过?|零经验|不会)", text[m.end() :])
            for m in re.finditer(pattern, text, re.IGNORECASE)
        )
        (matched if found else missing).append(skill)
    return matched, missing


def screen_resume(terms: str, text: str, minimum: str, years: str) -> tuple[str, str, str]:
    """Surface explicit skill mentions and self-reported experience for human review."""
    skills = list(dict.fromkeys(parts(terms)))
    if not skills or not all(re.fullmatch(r"[0-9]{1,2}", n) for n in (minimum, years)):
        raise ValueError("请提供岗位技能及整数工作年限")
    matched, missing = skill_mentions(skills, text)
    enough = int(years) >= int(minimum)
    advice = "RECOMMEND" if enough and not missing else "REVIEW"
    evidence = (
        f"技能提及 {len(matched)}/{len(skills)} 项（{'、'.join(matched) or '暂无'}）。"
        f"相关经验 {years} 年，岗位要求至少 {minimum} 年。"
    )
    if missing:
        evidence += "待核实技能：" + "、".join(missing) + "。"
    topic = "请介绍使用" + "、".join(missing or matched[:2]) + "的项目、个人贡献及效果。"
    if not enough:
        topic += "请核实相关项目的起止时间和实际参与范围。"
    return advice, evidence, topic


SCREEN_FIELDS = ("岗位技能", "简历摘要", "最低年限", "相关经验年数")
CATALOG.update(
    {
        "简历推荐": Capability(
            "screen_resume",
            "按岗位技能和相关经验返回 RECOMMEND 或 REVIEW，供人工复核",
            SCREEN_FIELDS,
            lambda *args: screen_resume(*args)[0],
        ),
        "筛选依据": Capability(
            "screen_evidence",
            "列出简历提及的技能、待核实项与工作年限",
            SCREEN_FIELDS,
            lambda *args: screen_resume(*args)[1],
        ),
        "面试建议": Capability(
            "screen_questions",
            "针对项目经历或待核实项建议面试问题",
            SCREEN_FIELDS,
            lambda *args: screen_resume(*args)[2],
        ),
    }
)
