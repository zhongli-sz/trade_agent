"""Mutable registration during setup, immutable tool selection for each agent."""

import json
import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType

from jsonschema import Draft202012Validator
from pydantic import BaseModel, JsonValue, ValidationError
from referencing import Registry

from qtrade_agent.artifacts.manager import ArtifactDraft

Handler = Callable[[dict[str, JsonValue], str | None], Awaitable[JsonValue | ArtifactDraft]]


@dataclass(frozen=True)
class Tool:
    handler: Handler
    write: bool = False
    requires_approval: bool = False
    description: str = ""
    args_schema: type[BaseModel] | None = None
    source: str = "local"
    # Store the JSON schema as immutable data for remote tools.
    schema_json: str | None = None
    resource_version: Callable[[dict[str, JsonValue]], Awaitable[str]] | None = None

    def __post_init__(self):
        if self.schema_json is not None:
            if self.args_schema is not None:
                raise ValueError("Specify only one input schema")
            schema = json.loads(self.schema_json)
            if not isinstance(schema, dict) or schema.get("type") != "object":
                raise ValueError("Tool inputs must be objects")
            Draft202012Validator.check_schema(schema)

    @property
    def gated(self) -> bool:
        return self.write or self.requires_approval or self.resource_version is not None

    def parameters(self) -> dict:
        if self.schema_json is not None:
            return json.loads(self.schema_json)
        if self.args_schema is None:
            raise ValueError("Missing tool argument schema")
        return {**self.args_schema.model_json_schema(), "additionalProperties": False}

    def validate(self, name: str, arguments: dict) -> dict:
        if self.args_schema is not None:
            try:
                obj = self.args_schema.model_validate(arguments, strict=True, extra="forbid")
            except ValidationError:
                raise ValueError(f"Invalid arguments for {name}") from None
            return obj.model_dump(mode="json")
        if self.schema_json is not None:
            # An untrusted schema must not trigger retrieval of remote references.
            validator = Draft202012Validator(self.parameters(), registry=Registry())
            if not validator.is_valid(arguments):
                raise ValueError(f"Invalid arguments for {name}")
        return arguments


class ToolRegistry(Mapping[str, Tool]):
    def __init__(self, tools: Mapping[str, Tool] | None = None):
        self._tools: dict[str, Tool] = {}
        self.register_many(tools or {})

    def __getitem__(self, name: str) -> Tool:
        return self._tools[name]

    def __iter__(self):
        return iter(self._tools)

    def __len__(self):
        return len(self._tools)

    def register(self, name: str, tool: Tool):
        self.register_many({name: tool})

    def unregister(self, name: str) -> Tool:
        """Existing bound agents keep their immutable selection."""
        return self._tools.pop(name)

    def register_many(self, tools: Mapping[str, Tool]):
        for name, tool in tools.items():
            if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", name):
                raise ValueError(f"Invalid tool name: {name}")
            if name in self:
                raise ValueError(f"Duplicate tool: {name}")
            if not isinstance(tool, Tool) or not callable(tool.handler):
                raise TypeError(f"Invalid tool: {name}")
        self._tools.update(tools)

    def tool(self, name: str, **options):
        def decorate(handler: Handler):
            self.register(name, Tool(handler, **options))
            return handler

        return decorate

    def bind(self, names: tuple[str, ...]) -> Mapping[str, Tool]:
        bound = {}
        for name in names:
            if name not in self:
                raise ValueError(f"Missing registered tool: {name}")
            tool = self[name]
            if not tool.description.strip() or (
                tool.args_schema is None and tool.schema_json is None
            ):
                raise ValueError(f"Model tool requires a description and args_schema: {name}")
            bound[name] = tool
        return MappingProxyType(bound)


def definitions(tools: Mapping[str, Tool]) -> list[dict]:
    return [
        {
            "type": "function",
            "function": {
                "name": name,
                "description": tool.description,
                "parameters": tool.parameters(),
            },
        }
        for name, tool in tools.items()
    ]
