import pytest

from qtrade_app import build_tool_pool, discover_agents
from qtrade_app.tools.ashare import _parse_quote_line, normalize_symbol


def test_normalize_symbol():
    assert normalize_symbol("600519") == "sh600519"
    assert normalize_symbol("000001") == "sz000001"
    assert normalize_symbol("300750") == "sz300750"
    assert normalize_symbol("830799") == "bj830799"
    assert normalize_symbol("SH000001") == "sh000001"
    with pytest.raises(ValueError):
        normalize_symbol("AAPL")


def test_parse_quote_line():
    raw = (
        'v_sh600519="1~贵州茅台~600519~1531.49~1526.75~1518.75~20681~0~0~0~0~0~0~0~0~0~0~0~0~0~'
        '0~0~0~0~0~0~0~0~0~0~20261225161444~4.74~0.31~1537.70~1518.00~0~0~316658~0.17~23.30~'
        '0~0~0~0~19144.87~19144.87~8.00";'
    )
    quote = _parse_quote_line(raw)
    assert quote is not None
    assert quote["symbol"] == "sh600519"
    assert quote["name"] == "贵州茅台"
    assert quote["price"] == 1531.49
    assert quote["change_pct"] == 0.31
    assert quote["pe"] == 23.30
    assert quote["pb"] == 8.00


def test_discover_agents_skips_unconfigured_and_loads_ready(tmp_path, monkeypatch):
    ready = tmp_path / "alpha"
    ready.mkdir()
    (ready / "instructions.md").write_text("测试角色", encoding="utf-8")
    (ready / "agent.yaml").write_text(
        "name: alpha\n"
        'version: "1.0"\n'
        "instructions: instructions.md\n"
        "model:\n"
        "  provider: openai\n"
        "  name: deepseek-chat\n"
        "  base_url: https://api.deepseek.com/v1\n"
        "  api_key_env: ALPHA_TEST_KEY\n"
        "tools:\n"
        "  - get_market_overview\n",
        encoding="utf-8",
    )

    missing_key = tmp_path / "beta"
    missing_key.mkdir()
    (missing_key / "instructions.md").write_text("缺少密钥", encoding="utf-8")
    (missing_key / "agent.yaml").write_text(
        "name: beta\n"
        'version: "1.0"\n'
        "instructions: instructions.md\n"
        "model:\n"
        "  provider: openai\n"
        "  name: qwen-plus\n"
        "  base_url: https://dashscope.aliyuncs.com/compatible-mode/v1\n"
        "  api_key_env: MISSING_BETA_KEY\n",
        encoding="utf-8",
    )

    monkeypatch.setenv("ALPHA_TEST_KEY", "sk-test-alpha")
    monkeypatch.delenv("MISSING_BETA_KEY", raising=False)
    loaded = discover_agents(tmp_path, tools=build_tool_pool())
    assert list(loaded) == ["alpha"]
    assert "get_market_overview" in loaded["alpha"].tools
