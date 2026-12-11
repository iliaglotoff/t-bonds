import pytest

from bond_agent.config import PRODUCTION_MCP_URL, Settings


def test_parses_and_deduplicates_fallback_models() -> None:
    settings = Settings(
        _env_file=None,
        openrouter_api_key="test",
        t_invest_token="test",
        openrouter_fallback_models="model/a:free, model/b:free,model/a:free",
        openrouter_fallback_model="openrouter/free",
    )

    assert settings.openrouter_fallback_model_list == (
        "model/a:free",
        "model/b:free",
        "openrouter/free",
    )


def test_gpt_4o_mini_is_the_default_primary_model() -> None:
    settings = Settings(
        _env_file=None,
        openrouter_api_key="test",
        t_invest_token="test",
    )

    assert settings.allow_paid_openrouter_models is True
    assert settings.openrouter_model == "openai/gpt-4o-mini"
    assert settings.openrouter_research_model == "openai/gpt-4o-mini"


def test_paid_models_are_coerced_while_free_only_mode_is_explicitly_enabled() -> None:
    settings = Settings(
        _env_file=None,
        openrouter_api_key="test",
        t_invest_token="test",
        allow_paid_openrouter_models=False,
        openrouter_model="openai/gpt-oss-120b",
        openrouter_research_model="openai/gpt-4o-mini",
        openrouter_fallback_models="openai/gpt-4o-mini,openai/gpt-oss-20b:free",
    )

    assert settings.openrouter_model == "openrouter/free"
    assert settings.openrouter_research_model == "openrouter/free"
    assert settings.openrouter_fallback_model_list == ("openai/gpt-oss-20b:free",)


def test_production_requires_separate_token_and_explicit_flags() -> None:
    with pytest.raises(ValueError, match="ALLOW_PRODUCTION_MCP"):
        Settings(_env_file=None, openrouter_api_key="x", t_invest_token="sandbox", t_invest_mcp_url=PRODUCTION_MCP_URL)
    with pytest.raises(ValueError, match="PRODUCTION_T_INVEST_TOKEN"):
        Settings(_env_file=None, openrouter_api_key="x", t_invest_token="sandbox", t_invest_mcp_url=PRODUCTION_MCP_URL,
                 allow_production_mcp=True)
    settings = Settings(_env_file=None, openrouter_api_key="x", t_invest_token="sandbox", t_invest_mcp_url=PRODUCTION_MCP_URL,
                        allow_production_mcp=True, production_t_invest_token="production-secret",
                        production_owner_username="owner")
    assert settings.is_sandbox is False
    assert settings.t_invest_token == "production-secret"


def test_production_trading_requires_owner_and_keeps_amount_limit() -> None:
    settings = Settings(
        _env_file=None, openrouter_api_key="x", t_invest_token="sandbox",
        t_invest_mcp_url=PRODUCTION_MCP_URL, allow_production_mcp=True,
        production_t_invest_token="production-secret", production_owner_username="owner",
        allow_production_trading=True, max_trade_amount_rub=5_000,
    )
    assert settings.allow_production_trading is True
    assert settings.max_trade_amount_rub == 5_000
