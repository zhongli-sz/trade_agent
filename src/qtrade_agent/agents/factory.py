from collections.abc import Mapping
from dataclasses import dataclass, field

from qtrade_agent.agents.spec import AgentSpec
from qtrade_agent.engine.contracts import Decision, Tool
from qtrade_agent.governance.policy import Permissions
from qtrade_agent.models.base import ModelProvider
from qtrade_agent.models.codex_cli import CodexCLIProvider
from qtrade_agent.models.jev import JevProvider, JevQuestion
from qtrade_agent.orchestration.contracts import delegation_tool
from qtrade_agent.skills.registry import Skill, SkillRegistry, skill_tools
from qtrade_agent.tools.registry import ToolRegistry, definitions


@dataclass(frozen=True)
class ModelAgent:
    spec: AgentSpec
    provider: ModelProvider
    tools: Mapping[str, Tool]
    skill_registry: SkillRegistry = field(default_factory=SkillRegistry, repr=False)
    skills: Mapping[str, Skill] = field(init=False)

    def __post_init__(self):
        skills = self.skill_registry.bind(self.spec.skills, self.spec.tools)
        registry = ToolRegistry(self.tools)
        names = self.spec.tools
        if self.spec.subagents:
            registry.register("delegate", delegation_tool(self.spec.subagents))
            names += ("delegate",)
        if skills:
            builtins = skill_tools(skills)
            registry.register_many(builtins)
            names += tuple(builtins)
        object.__setattr__(self, "skills", skills)
        object.__setattr__(self, "tools", registry.bind(names))

    @property
    def subagents(self) -> tuple[str, ...]:
        return self.spec.subagents

    @property
    def permissions(self) -> Permissions:
        return self.spec.permissions

    def definitions(self) -> list[dict]:
        return definitions(self.tools)

    def snapshot(self) -> dict:
        # Keep existing v0.2 snapshots comparable for roles without skills.
        spec = self.spec.model_dump(mode="json")
        if not self.spec.acceptance:
            spec.pop("acceptance")
        if not self.skills:
            spec.pop("skills")
        if not self.subagents:
            spec.pop("subagents")
        if self.permissions == Permissions():
            spec.pop("permissions")
        if not self.spec.context.memory_items:
            spec["context"].pop("memory_items")
        result = {
            "spec": spec,
            "definitions": self.definitions(),
            "policy": {
                name: {
                    "write": tool.write,
                    **({"versioned": True} if tool.resource_version else {}),
                    "approval": tool.gated,
                }
                for name, tool in self.tools.items()
            },
        }
        if self.skills:
            result["skills"] = {name: dict(skill.digests) for name, skill in self.skills.items()}
        sources = {name: tool.source for name, tool in self.tools.items() if tool.source != "local"}
        if sources:
            result["sources"] = sources
        return result

    def validate(
        self, decision: Decision, *, round_no: int, active: set[str] | None = None
    ) -> Decision:
        ids = set()
        checked = []
        for i, action in enumerate(decision.actions):
            tool = self.tools.get(action.tool)
            if tool is None:
                raise PermissionError("Model requested a tool outside the agent allowlist")
            call_id = action.call_id or f"call_{round_no}_{i}"
            if call_id in ids:
                raise ValueError("Duplicate model tool call ID")
            ids.add(call_id)
            arguments = tool.validate(action.tool, action.arguments)
            if tool.source == "skill":
                name = arguments["name"]
                if name not in self.skills:
                    raise PermissionError("Skill outside role allowlist")
                if action.tool == "read_skill_resource" and (
                    name not in (active or set())
                    or arguments["path"] not in self.skills[name].metadata.resources
                ):
                    raise PermissionError("Resource requires an active skill and a declared path")
            checked.append(action.model_copy(update={"call_id": call_id, "arguments": arguments}))
        return Decision(actions=checked, answer=decision.answer)


def build_agent(
    spec: AgentSpec,
    *,
    providers: Mapping[str, ModelProvider] | None = None,
    tools: Mapping[str, Tool] | None = None,
    skills: SkillRegistry | None = None,
) -> ModelAgent:
    # An explicitly supplied registry remains an allowlist, even when empty.
    if providers is None:
        if spec.model.provider == "jev":
            if spec.tools or spec.subagents or spec.skills or spec.context.history_turns:
                raise ValueError("Tiny-Jev requires a single turn without tools or delegation")
            JevQuestion(instructions=spec.instructions, options=spec.model.choices)
        providers = {"codex": CodexCLIProvider(), "jev": JevProvider()}
    if spec.model.provider not in providers:
        raise ValueError(f"Unknown model provider: {spec.model.provider}")
    return ModelAgent(spec, providers[spec.model.provider], tools or {}, skills or SkillRegistry())
