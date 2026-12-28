import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field, model_validator

from qtrade_agent.employees.capabilities import CATALOG
from qtrade_agent.employees.prompt import compile_prompt
from qtrade_agent.employees.scoring import threshold

VARIABLE = re.compile(r"{{([^{}]+)}}")
Label = Annotated[str, Field(max_length=100)]
Text = Annotated[str, Field(max_length=16384)]
Payload = dict[Label, Text]


class InvalidEmployee(ValueError):
    """A validation message safe for the operator and calling application."""


class Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Slot(Frozen):
    name: Label
    value: Text
    display: Label = Field(default="", exclude_if=lambda value: not value)
    widget: Literal["text", "multiline", "document", "invoice", "invoice_total", "id"] = Field(
        default="text", exclude_if=lambda value: value == "text"
    )
    on_violation: Label = Field(default="", exclude_if=lambda x: not x)
    choices: tuple[Label, ...] = Field(
        default=(), max_length=32, exclude_if=lambda value: not value
    )


class Assignment(Frozen):
    name: Label
    inputs: tuple[Slot, ...] = Field(max_length=50)
    outputs: tuple[Slot, ...] | None = Field(
        default=None, max_length=50, exclude_if=lambda x: x is None
    )


class Profile(Frozen):
    mcp_tools: tuple[Label, ...] = Field(default=(), max_length=32, exclude_if=lambda x: not x)
    agent_skills: tuple[Label, ...] = Field(default=(), max_length=32, exclude_if=lambda x: not x)
    knowledge: tuple[Label, ...] = Field(default=(), max_length=256, exclude_if=lambda x: not x)
    topic: Label = Field(default="", exclude_if=lambda x: not x)
    assignments: tuple[Assignment, ...] = Field(
        default=(), max_length=20, exclude_if=lambda x: not x
    )

    name: Label
    department: Label
    portrait: int = Field(ge=0, le=5, strict=True)
    duties: Text
    boundaries: Text
    skills: tuple[Label, ...] = Field(max_length=32)
    inputs: tuple[Slot, ...] = Field(max_length=50)
    outputs: tuple[Slot, ...] = Field(max_length=50)
    model: Label = "rules"
    kind: Literal["standard", "scorecard"] = Field(
        default="standard", exclude_if=lambda x: x == "standard"
    )

    criteria: Text | None = Field(default=None, exclude_if=lambda x: x is None)

    @model_validator(mode="before")
    @classmethod
    def read_legacy_snapshot(cls, value):
        # Map a previously published wire format without modifying its stored snapshot.
        if (
            isinstance(value, dict)
            and value.get("kind") == "resume"
            and isinstance(value.get("inputs"), (list, tuple))
            and all(isinstance(f, dict) and isinstance(f.get("name"), str) for f in value["inputs"])
        ):
            widgets = {"投递编号": "id", "岗位JD": "multiline", "简历正文": "document"}
            return {
                **value,
                "kind": "scorecard",
                "inputs": [
                    {**field, "widget": widgets.get(field["name"], "text")}
                    for field in value["inputs"]
                ],
            }
        return value

    def instructions(self):
        return compile_prompt(
            self.duties,
            {f.name.strip() for f in self.inputs},
            {
                f.name.strip(): f.choices
                for f in self.outputs
                if not VARIABLE.fullmatch(f.value.strip())
            },
        )

    def for_input(self, data: Payload) -> "Profile":
        return self.for_topic(data.get("事项", self.topic)) if self.topic else self

    def for_topic(self, topic: str) -> "Profile":
        """Resolve the input and delivery contract without changing the shared role."""
        if topic == self.topic:
            return self
        for job in self.assignments:
            if job.name == topic:
                return self.model_copy(
                    update={
                        "topic": topic,
                        "assignments": (),
                        "inputs": job.inputs,
                        "outputs": self.outputs if job.outputs is None else job.outputs,
                        "kind": "standard",
                        "criteria": None,
                    }
                )
        raise InvalidEmployee("未知事项，请选择岗位支持的事项")

    def attachment_fields(self) -> dict[str, str]:
        """Resolve upload targets for this topic, including pre-widget templates."""
        fields = {slot.name.strip(): slot.widget for slot in self.inputs}
        targets = {
            name: kind
            for name, kind in fields.items()
            if kind in ("document", "invoice", "invoice_total")
        }
        if self.department == "财务部" and not any(
            k.startswith("invoice") for k in targets.values()
        ):
            if fields.get("发票金额明细") == "text":
                targets["发票金额明细"] = "invoice"
            elif fields.get("申报金额") == "text" and (
                self.topic.endswith("报销") or "限额判定" in self.skills or "计费数量" in fields
            ):
                targets["申报金额"] = "invoice_total"
        if self.department == "人力资源部" and fields.get("简历摘要") == "text":
            targets["简历摘要"] = "document"
        return targets

    def check(self):
        if self.mcp_tools or self.agent_skills:
            if self.model == "rules" or self.skills:
                raise InvalidEmployee("请先转为 Prompt 岗位，再添加 MCP 工具和 Skills")
            if any(len(set(items)) != len(items) for items in (self.mcp_tools, self.agent_skills)):
                raise InvalidEmployee("MCP 工具和 Skills 不能重复添加")
        if len(set(self.knowledge)) != len(self.knowledge) or (
            self.knowledge and self.model == "rules"
        ):
            raise InvalidEmployee("请为知识库选择执行模型并移除重复文档")
        if self.assignments or self.topic:
            names = [self.topic, *[a.name for a in self.assignments]]
            if (
                self.model == "rules"
                or self.skills
                or not all(n.strip() for n in names)
                or len(set(names)) != len(names)
            ):
                raise InvalidEmployee("请为各事项填写不同的名称，并选择 Prompt 岗位")
            if any(
                f.name.strip() == "事项"
                for fields in [self.inputs, *[a.inputs for a in self.assignments]]
                for f in fields
            ):
                raise InvalidEmployee("事项为保留字段")
            if self.kind == "scorecard" and self.assignments and self.criteria is None:
                raise InvalidEmployee("请将评分规则与岗位工作要求分开填写")
            for a in self.assignments:
                if self.kind == "scorecard" and a.outputs is None:
                    raise InvalidEmployee("请为评分以外的事项单独设置交付字段")
                self.for_topic(a.name).check()

        if not all(x.strip() for x in (self.name, self.department, self.duties, self.boundaries)):
            raise InvalidEmployee("请在岗位定义中填写名称、部门、职责和职责边界")
        for label, rows in (("输入", self.inputs), ("交付", self.outputs)):
            if not rows or any(
                not f.name.strip() or not f.value.strip() or any(c in f.name for c in "{}")
                for f in rows
            ):
                raise InvalidEmployee(f"请补全{label}字段和内容，字段名不能含有花括号")
            if len({f.name.strip() for f in rows}) != len(rows):
                raise InvalidEmployee(f"{label}字段名不能重复")
        names = {f.name.strip() for f in self.inputs}
        if self.kind == "scorecard":
            if (
                self.model == "rules"
                or self.skills
                or sum(f.widget == "id" for f in self.inputs) != 1
            ):
                raise InvalidEmployee("评分报告需要一个编号字段及执行模型")
            if {f.name for f in self.outputs} != {
                "reference",
                "advice",
                "evidence",
                "hard",
                "soft",
                "score",
                "threshold",
                "question",
            }:
                raise InvalidEmployee("评分报告的交付字段不完整")
            try:
                threshold(self.criteria if self.criteria is not None else self.duties)
            except ValueError as exc:
                raise InvalidEmployee(str(exc)) from exc
        elif self.criteria is not None:
            raise InvalidEmployee("评分规则仅适用于评分报告")
        elif self.model != "rules":
            try:
                _, names = self.instructions()
            except ValueError as exc:
                raise InvalidEmployee(str(exc)) from exc
        for f in self.outputs:
            if f.on_violation and (
                f.on_violation not in f.choices or VARIABLE.fullmatch(f.value.strip())
            ):
                raise InvalidEmployee("超限值必须是可选的交付结果")
            if any(not choice.strip() for choice in f.choices) or len(set(f.choices)) != len(
                f.choices
            ):
                raise InvalidEmployee("交付选项不能重复或为空")
        if len(set(self.skills)) != len(self.skills) or names.intersection(self.skills):
            raise InvalidEmployee("字段名与能力名称不能重复")
        for skill in self.skills:
            if skill not in CATALOG:
                raise InvalidEmployee("未注册的岗位能力")
            if missing := set(CATALOG[skill].requires) - names:
                raise InvalidEmployee(f"{skill}缺少输入字段：" + "、".join(sorted(missing)))
        for item in self.outputs:
            for key in VARIABLE.findall(item.value):
                if key.strip() not in names and key.strip() not in self.skills:
                    raise InvalidEmployee("交付模板引用了未定义的变量：" + key)
            rest = VARIABLE.sub("", item.value)
            if "{{" in rest or "}}" in rest:
                raise InvalidEmployee("交付模板变量格式有误")
        if sum(len(f.value) for f in self.outputs) > 32768:
            raise InvalidEmployee("交付模板总长度超出限制")

    def check_input(self, data: Payload):
        fields = self.inputs
        if self.topic:
            fields = self.for_input(data).inputs
            data = {k: v for k, v in data.items() if k != "事项"}
        for f in fields:
            if not data.get(f.name.strip(), "").strip():
                raise InvalidEmployee("请为「" + f.name.strip() + "」填写文本")
        if len(data) != len(fields):
            raise InvalidEmployee("请求包含岗位定义之外的字段")
        if sum(len(value) for value in data.values()) > 32768:
            raise InvalidEmployee("请求内容总长度超出限制")


class Release(Frozen):
    version: int
    profile: Profile
    systems: tuple[str, ...]

    @computed_field
    @property
    def attachment_fields(self) -> dict[str, dict[str, str]]:
        return {
            topic: self.profile.for_topic(topic).attachment_fields()
            for topic in (self.profile.topic, *(a.name for a in self.profile.assignments))
        }


class Employee(Frozen):
    id: str
    revision: int
    draft: Profile
    release: Release | None = None


class Citation(Frozen):
    id: str
    title: str
    version: int
    section: str


class Delivery(Frozen):
    knowledge_mode: Literal["okf", "rag"] | None = Field(default=None, exclude_if=lambda x: not x)
    knowledge_path: str | None = Field(default=None, exclude_if=lambda x: not x)
    knowledge_chars: int = Field(default=0, exclude_if=lambda x: not x)
    citations: tuple[Citation, ...] = Field(default=(), exclude_if=lambda x: not x)
    model: str
    employee_id: str
    version: int | None
    revision: int
    source: str
    task_id: str
    run_id: str
    status: str
    result: dict[str, str] | None
    facts: dict[str, str] = Field(default_factory=dict, exclude_if=lambda x: not x)
    error: str | None
