"""Capabilities explicitly shared with employees, separate from private role permissions."""

from qtrade_agent.agents.factory import ModelAgent
from qtrade_agent.employees.knowledge import SEARCH
from qtrade_agent.employees.models import InvalidEmployee, Profile
from qtrade_agent.governance.policy import Governance
from qtrade_agent.skills.registry import SkillRegistry
from qtrade_agent.tools.registry import ToolRegistry


class EmployeeLibrary:
    def __init__(self, agents, policy: Governance, tools: ToolRegistry, skills: SkillRegistry):
        self.tools = ToolRegistry(tools)
        self.skills = skills
        self.blocked = set(policy.deny_tools) | set(policy.require_approval)
        self.mcp = {}
        self.methods = {}
        for name, tool in tools.items():
            if tool.source.startswith("mcp:"):
                self._add_tool(name, tool, self._restriction(name))
        for meta in skills.catalog():
            deps = list(meta.requires.tools)
            internal = ["load_skill"] + (["read_skill_resource"] if meta.resources else [])
            unavailable = [name for name in deps if self._restriction(name)]
            unavailable.extend(name for name in internal if name in self.blocked)
            reason = "依赖不可用：" + "、".join(unavailable) if unavailable else ""
            self._add_skill(meta, reason)
        # A tool or skill bound only to another role is visible but never implicitly granted.
        for agent in agents.values():
            for name, tool in agent.tools.items():
                if tool.source.startswith("mcp:") and name not in self.mcp:
                    self._add_tool(name, tool, "仅授权给原角色")
            if isinstance(agent, ModelAgent):
                for name, skill in agent.skills.items():
                    if name not in self.methods:
                        self._add_skill(skill.metadata, "仅授权给原角色")

    def _restriction(self, name):
        tool = self.tools.get(name)
        if tool is None or name in {
            "load_skill",
            "read_skill_resource",
            "delegate",
            SEARCH,
        }:
            return "未授权"
        if name in self.blocked:
            return "受运行策略限制"
        if tool.gated:
            return "写入工具" if tool.write else "需要审批"
        if not tool.description.strip() or not (tool.schema_json or tool.args_schema):
            return "缺少工具定义"
        return ""

    def _add_tool(self, name, tool, reason):
        parts = tool.source.split(":", 3)
        if len(parts) == 4:
            _, server, version, remote = parts
        else:
            server, version, remote = parts[1], "", name
        schema = tool.parameters() if tool.schema_json or tool.args_schema else {}
        self.mcp[name] = {
            "server": server,
            "version": version,
            "name": remote,
            "description": tool.description,
            "parameters": list(schema.get("properties", {})),
            "required": schema.get("required", []),
            "reason": reason,
        }

    def _add_skill(self, meta, reason):
        self.methods[meta.name] = {
            "description": meta.description,
            "version": meta.version,
            "requires": meta.requires.tools,
            "resources": len(meta.resources),
            "reason": reason,
        }

    def bind(self, profile: Profile):
        names = dict.fromkeys(profile.mcp_tools)
        for selected, entries in (
            (profile.mcp_tools, self.mcp),
            (profile.agent_skills, self.methods),
        ):
            for name in selected:
                if name not in entries or entries[name]["reason"]:
                    raise InvalidEmployee(f"能力不可用或未授权：{name}")
        for name in profile.agent_skills:
            names.update(dict.fromkeys(self.methods[name]["requires"]))
        return self.tools.bind(tuple(names))
