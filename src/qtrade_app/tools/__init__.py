"""业务工具池统一注册入口。"""

from qtrade_agent import Tool
from qtrade_app.tools.ashare import build_ashare_tools


def build_tool_pool() -> dict[str, Tool]:
    """返回所有可供角色按需绑定的业务工具。"""
    tools: dict[str, Tool] = {}
    tools.update(build_ashare_tools())
    return tools


__all__ = ["build_ashare_tools", "build_tool_pool"]
