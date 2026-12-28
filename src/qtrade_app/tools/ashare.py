"""基于公开 HTTP 接口的轻量 A 股行情工具（无需额外依赖或行情 API Key）。"""

from __future__ import annotations

import codecs
import re

import httpx
from pydantic import BaseModel, Field

from qtrade_agent import Tool

_HEADERS = {"User-Agent": "Mozilla/5.0"}
_TIMEOUT = 15.0

_CORE_INDICES = (
    "sh000001",  # 上证指数
    "sz399001",  # 深证成指
    "sz399006",  # 创业板指
    "sh000688",  # 科创50
    "sh000300",  # 沪深300
    "sh000905",  # 中证500
)


async def _http_get(url: str, *, params: dict | None = None) -> httpx.Response:
    try:
        async with httpx.AsyncClient(
            timeout=_TIMEOUT, headers=_HEADERS, trust_env=False
        ) as client:
            resp = await client.get(url, params=params)
            resp.raise_for_status()
            return resp
    except httpx.TimeoutException as exc:
        raise TimeoutError(f"行情接口超时: {url}") from exc
    except httpx.TransportError as exc:
        raise ConnectionError(f"行情接口连接失败: {url}") from exc


def normalize_symbol(raw: str) -> str:
    """将 6 位股票代码或带前缀代码规范为 sh/sz/bj + 6位数字格式。"""
    s = raw.strip().lower().replace(".", "")
    if re.fullmatch(r"(sh|sz|bj)\d{6}", s):
        return s
    if re.fullmatch(r"\d{6}", s):
        if s.startswith(("6", "9")):
            return f"sh{s}"
        if s.startswith(("0", "2", "3")):
            return f"sz{s}"
        if s.startswith(("4", "8")):
            return f"bj{s}"
    raise ValueError(f"不支持的 A 股代码格式: {raw}（示例: 600519、000001、sh000001）")


def _to_float(value: str) -> float | None:
    try:
        return float(value) if value else None
    except ValueError:
        return None


def _parse_quote_line(line: str) -> dict | None:
    match = re.match(r'^v_([a-z]{2}\d{6})="(.*)";?$', line.strip())
    if not match or not match.group(2):
        return None
    symbol = match.group(1)
    p = match.group(2).split("~")
    if len(p) < 38:
        return None
    return {
        "symbol": symbol,
        "code": p[2],
        "name": p[1],
        "price": _to_float(p[3]),
        "prev_close": _to_float(p[4]),
        "open": _to_float(p[5]),
        "high": _to_float(p[33]),
        "low": _to_float(p[34]),
        "change": _to_float(p[31]),
        "change_pct": _to_float(p[32]),
        "volume_hands": _to_float(p[6]),
        "amount_wan": _to_float(p[37]),
        "turnover_pct": _to_float(p[38]) if len(p) > 38 else None,
        "pe": _to_float(p[39]) if len(p) > 39 else None,
        "pb": _to_float(p[46]) if len(p) > 46 else None,
        "float_mv_yi": _to_float(p[44]) if len(p) > 44 else None,
        "total_mv_yi": _to_float(p[45]) if len(p) > 45 else None,
        "timestamp": p[30],
    }


async def _fetch_quotes(symbols: list[str]) -> list[dict]:
    query = ",".join(symbols)
    resp = await _http_get(f"https://qt.gtimg.cn/q={query}")
    text = resp.content.decode("gbk", errors="replace")
    quotes = []
    for line in text.splitlines():
        item = _parse_quote_line(line)
        if item is not None:
            quotes.append(item)
    return quotes


class EmptyArgs(BaseModel):
    pass


class QuoteArgs(BaseModel):
    symbols: list[str] = Field(
        min_length=1,
        max_length=20,
        description="A 股股票或指数代码列表，例如 ['600519', '000001', 'sh000001']",
    )


class KlineArgs(BaseModel):
    symbol: str = Field(description="A 股股票或指数代码，例如 'sh000001' 或 '600519'")
    days: int = Field(default=20, ge=2, le=120, description="获取最近多少个交易日的日 K 线（2~120）")


class SearchArgs(BaseModel):
    keyword: str = Field(min_length=1, max_length=32, description="股票中文简称、拼音缩写或代码")


async def get_market_overview(arguments: dict, operation_id: str) -> dict:
    quotes = await _fetch_quotes(list(_CORE_INDICES))
    return {"source": "qt.gtimg.cn", "indices": quotes}


async def get_stock_quote(arguments: dict, operation_id: str) -> dict:
    normalized = [normalize_symbol(s) for s in arguments["symbols"]]
    quotes = await _fetch_quotes(normalized)
    return {"source": "qt.gtimg.cn", "quotes": quotes}


async def get_stock_kline(arguments: dict, operation_id: str) -> dict:
    symbol = normalize_symbol(arguments["symbol"])
    days = int(arguments.get("days", 20))
    resp = await _http_get(
        "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get",
        params={"param": f"{symbol},day,,,{days},qfq"},
    )
    body = resp.json()
    stock_data = (body.get("data") or {}).get(symbol) or {}
    rows = stock_data.get("qfqday") or stock_data.get("day") or []
    bars = [
        {
            "date": row[0],
            "open": float(row[1]),
            "close": float(row[2]),
            "high": float(row[3]),
            "low": float(row[4]),
            "volume": float(row[5]),
        }
        for row in rows
        if len(row) >= 6
    ]
    summary = {}
    if bars:
        first_close = bars[0]["close"]
        last_close = bars[-1]["close"]
        period_pct = round((last_close - first_close) / first_close * 100, 2) if first_close else 0.0
        summary = {
            "start_date": bars[0]["date"],
            "end_date": bars[-1]["date"],
            "count": len(bars),
            "period_change_pct": period_pct,
            "period_high": max(b["high"] for b in bars),
            "period_low": min(b["low"] for b in bars),
            "latest_close": last_close,
        }
    return {"source": "web.ifzq.gtimg.cn", "symbol": symbol, "summary": summary, "bars": bars}


async def search_stock(arguments: dict, operation_id: str) -> dict:
    keyword = arguments["keyword"].strip()
    resp = await _http_get(
        "https://smartbox.gtimg.cn/s3/",
        params={"v": 2, "q": keyword, "t": "gp"},
    )
    raw = resp.text
    match = re.search(r'v_hint="(.*)"', raw)
    if not match or not match.group(1) or match.group(1) == "N":
        return {"source": "smartbox.gtimg.cn", "keyword": keyword, "matches": []}
    decoded = codecs.decode(match.group(1), "unicode_escape")
    matches = []
    for entry in decoded.split("^"):
        parts = entry.split("~")
        if len(parts) >= 5 and parts[0] in ("sh", "sz", "bj"):
            matches.append(
                {
                    "symbol": f"{parts[0]}{parts[1]}",
                    "code": parts[1],
                    "name": parts[2],
                    "pinyin": parts[3],
                    "category": parts[4],
                }
            )
    return {"source": "smartbox.gtimg.cn", "keyword": keyword, "matches": matches[:10]}


def build_ashare_tools() -> dict[str, Tool]:
    return {
        "get_market_overview": Tool(
            get_market_overview,
            description="获取 A 股主要大盘指数（上证、深证、创业板、科创50、沪深300、中证500）最新实时行情",
            args_schema=EmptyArgs,
        ),
        "get_stock_quote": Tool(
            get_stock_quote,
            description="批量查询 A 股个股或指数最新实时行情（现价、涨跌幅、成交额、换手率、PE/PB、市值等）",
            args_schema=QuoteArgs,
        ),
        "get_stock_kline": Tool(
            get_stock_kline,
            description="查询指定 A 股个股或指数最近 N 个交易日的前复权日 K 线及区间涨跌幅摘要",
            args_schema=KlineArgs,
        ),
        "search_stock": Tool(
            search_stock,
            description="按中文简称、拼音缩写或代码搜索 A 股股票代码",
            args_schema=SearchArgs,
        ),
    }
