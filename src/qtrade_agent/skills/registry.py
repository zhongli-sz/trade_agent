"""Local skill catalog. Only trusted role-selected instructions enter the system prompt."""

from collections.abc import Mapping
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from types import MappingProxyType

import yaml
from pydantic import BaseModel, ConfigDict, Field

from qtrade_agent.agents.spec import _RoleLoader
from qtrade_agent.tools.registry import Tool


class Requirements(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    tools: tuple[str, ...] = ()


class SkillMetadata(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)
    name: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    description: str = Field(min_length=1)
    version: str = Field(default="1", min_length=1)
    requires: Requirements = Field(default_factory=Requirements)
    resources: tuple[str, ...] = ()


def _read(root: Path, name: str) -> bytes:
    source = (root / name).resolve(strict=True)
    if Path(name).is_absolute() or not source.is_relative_to(root) or not source.is_file():
        raise ValueError("Skill file outside skill directory")
    with source.open("rb") as stream:
        data = stream.read(256 * 1024 + 1)
    if len(data) > 256 * 1024:
        raise ValueError("Skill file exceeds 256 KiB")
    return data


def _parts(data: bytes) -> tuple[str, str]:
    lines = data.decode("utf-8").splitlines()
    if not lines or lines[0] != "---" or "---" not in lines[1:]:
        raise ValueError("SKILL.md requires YAML front matter")
    end = lines.index("---", 1)
    body = "\n".join(lines[end + 1 :]).strip()
    if not body:
        raise ValueError("Empty skill instructions")
    return "\n".join(lines[1:end]), body


@dataclass(frozen=True)
class Skill:
    root: Path
    metadata: SkillMetadata
    digests: Mapping[str, str]

    @classmethod
    def load(cls, directory: Path):
        root = directory.resolve(strict=True)
        raw = _read(root, "SKILL.md")
        header, _ = _parts(raw)
        meta = SkillMetadata.model_validate(yaml.load(header, Loader=_RoleLoader))
        digests = {"SKILL.md": sha256(raw).hexdigest()}
        for name in meta.resources:
            path = Path(name)
            if (
                not name.startswith("references/")
                or ".." in path.parts
                or path.suffix not in {".md", ".txt", ".json", ".csv"}
                or name in digests
            ):
                raise ValueError(f"Invalid skill resource: {name}")
            digests[name] = sha256(_read(root, name)).hexdigest()
        return cls(root, meta, MappingProxyType(digests))

    def _verified(self, name: str) -> bytes:
        data = _read(self.root, name)
        if sha256(data).hexdigest() != self.digests[name]:
            raise ValueError("Skill changed since discovery")
        return data

    def instructions(self) -> str:
        return _parts(self._verified("SKILL.md"))[1]

    def resource(self, name: str) -> str:
        if name not in self.metadata.resources:
            raise PermissionError("Undeclared skill resource")
        return self._verified(name).decode("utf-8")


class SkillRegistry:
    def __init__(self):
        self._skills: dict[str, Skill] = {}

    @classmethod
    def discover(cls, directory: str | Path):
        root = Path(directory).resolve(strict=True)
        if not root.is_dir():
            raise NotADirectoryError(root)
        registry = cls()
        for path in sorted(root.glob("*/SKILL.md")):
            if not path.parent.resolve().is_relative_to(root):
                raise ValueError("Skill directory outside registry root")
            registry.register(Skill.load(path.parent))
        return registry

    def register(self, skill: Skill):
        name = skill.metadata.name
        if name in self._skills:
            raise ValueError(f"Duplicate skill: {name}")
        self._skills[name] = skill

    def catalog(self) -> list[SkillMetadata]:
        return [s.metadata for s in self._skills.values()]

    def bind(self, names: tuple[str, ...], tools: tuple[str, ...]) -> Mapping[str, Skill]:
        selected = {}
        for name in names:
            if name not in self._skills:
                raise ValueError(f"Missing skill: {name}")
            skill = self._skills[name]
            missing = set(skill.metadata.requires.tools).difference(tools)
            if missing:
                raise ValueError(
                    f"Skill {name} requires tools outside role allowlist: {sorted(missing)}"
                )
            selected[name] = skill
        return MappingProxyType(selected)


class LoadSkill(BaseModel):
    name: str


class ReadResource(LoadSkill):
    path: str


def skill_tools(skills: Mapping[str, Skill]) -> dict[str, Tool]:
    async def load(args, operation_id):
        skill = skills[args["name"]]
        return {
            "name": skill.metadata.name,
            "instructions": skill.instructions(),
            "resources": list(skill.metadata.resources),
        }

    async def read(args, operation_id):
        return skills[args["name"]].resource(args["path"])

    tools = {
        "load_skill": Tool(
            load,
            description="按目录中的名称激活技能，下一轮可用。",
            args_schema=LoadSkill,
            source="skill",
        )
    }
    if any(s.metadata.resources for s in skills.values()):
        tools["read_skill_resource"] = Tool(
            read,
            description="按技能名和已声明的相对路径读取已激活技能的参考文件。",
            args_schema=ReadResource,
            source="skill",
        )
    return tools
