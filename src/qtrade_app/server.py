"""通用多模型服务入口：自动扫描 agents/ 目录并装配共享工具池。"""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from pathlib import Path

import yaml

from qtrade_agent import (
    AgentSpec,
    ModelAgent,
    ModelPrice,
    SkillRegistry,
    Tool,
    build_agent,
)
from qtrade_agent.service import create_app
from qtrade_app.tools import build_tool_pool

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[2]

DEFAULT_PRICES: dict[tuple[str, str], ModelPrice] = {
    ("openai", "deepseek-chat"): ModelPrice(input_per_million="0.27", output_per_million="1.10"),
    ("openai", "deepseek-reasoner"): ModelPrice(
        input_per_million="0.55", output_per_million="2.19"
    ),
}


def load_dotenv(path: Path | None = None) -> None:
    """从本地 .env 加载环境变量（不覆盖进程中已设置的同名变量）。"""
    env_file = path or (ROOT / ".env")
    if not env_file.is_file():
        return
    for raw in env_file.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip("\"'")
        if key and key not in os.environ and value:
            os.environ[key] = value


def discover_agents(
    agents_dir: Path | None = None,
    *,
    tools: Mapping[str, Tool] | None = None,
    skills: SkillRegistry | None = None,
    only: set[str] | None = None,
) -> dict[str, ModelAgent]:
    """扫描 agents/*/agent.yaml 并自动装配所有条件满足的角色。"""
    directory = agents_dir or (ROOT / "agents")
    tool_pool = dict(tools) if tools is not None else build_tool_pool()
    skill_registry = skills or (
        SkillRegistry.discover(ROOT / "skills")
        if (ROOT / "skills").is_dir()
        else SkillRegistry()
    )
    loaded: dict[str, ModelAgent] = {}
    if not directory.is_dir():
        return loaded

    for config in sorted(directory.glob("*/agent.yaml")):
        try:
            spec = AgentSpec.load(config)
        except (OSError, TypeError, ValueError, yaml.YAMLError) as exc:
            logger.warning("跳过无效角色配置 %s: %s", config, exc)
            continue
        if only is not None and spec.name not in only:
            continue
        try:
            agent = build_agent(spec, tools=tool_pool, skills=skill_registry)
        except ValueError as exc:
            logger.info("跳过未就绪角色 %s (%s): %s", spec.name, config.parent.name, exc)
            continue
        loaded[spec.name] = agent
    return loaded


def build_app(
    *,
    agents_dir: Path | None = None,
    data_dir: Path | None = None,
    console_dir: Path | None = None,
):
    load_dotenv()
    raw_only = os.environ.get("QTRADE_AGENTS", "").strip()
    only = {name.strip() for name in raw_only.split(",") if name.strip()} if raw_only else None
    agents = discover_agents(agents_dir, only=only)
    if not agents:
        raise SystemExit(
            "未加载到任何可用角色。请检查 agents/*/agent.yaml 及 .env 中的模型 API Key 配置。"
        )
    api_key = os.environ.get("QTRADE_API_KEY", "qtrade-local-dev-key")
    dist = console_dir or (ROOT / "console/dist")
    mounted_console = dist if dist.is_dir() else None
    storage = data_dir or Path(os.environ.get("QTRADE_DATA_DIR", ROOT / ".qtrade/app-service"))
    return create_app(
        storage,
        agents,
        api_key=api_key,
        console_dir=mounted_console,
        prices=DEFAULT_PRICES,
    )
