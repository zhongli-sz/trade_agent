"""Local MCP fixture. No external data access or real writes."""

from typing import Literal

from mcp.server.fastmcp import Context, FastMCP

server = FastMCP("samples")


@server.tool(name="sample.lookup")
def lookup(symbol: Literal["A", "B"]) -> dict[str, int | str]:
    """查询模拟样本 A 或 B。"""
    return {"symbol": symbol, "value": {"A": 12, "B": 18}[symbol]}


@server.tool()
def save(note: str, ctx: Context) -> dict[str, int | str]:
    """模拟返回写入回执，不保存到磁盘。"""
    meta = ctx.request_context.meta
    return {"saved": note, "id": meta.model_dump().get("qtrade/operation_id") if meta else None}


@server.tool()
def broken() -> str:
    """模拟服务端错误。"""
    raise ValueError("internal test detail")


@server.resource("samples://demo/about")
def about() -> str:
    return "Offline sample data"


@server.prompt()
def compare(symbol: str) -> str:
    return f"Compare sample {symbol}"


if __name__ == "__main__":
    server.run(transport="stdio")
