from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


SANDBOX_MCP_URL = "https://sandbox-invest-public-api.tbank.ru/mcp"
PRODUCTION_MCP_URL = "https://invest-public-api.tbank.ru/mcp"


def is_free_model(model: str) -> bool:
    model = str(model or "").strip()
    return model == "openrouter/free" or model.endswith(":free")


class Settings(BaseSettings):
    """Runtime configuration loaded from environment variables or `.env`."""

    model_config = SettingsConfigDict(
        env_file=("../.env", ".env"),  # .env в корне репозитория; локальный backend/.env переопределяет
        env_file_encoding="utf-8",
        extra="ignore",
    )

    openrouter_api_key: str = Field(min_length=1)
    # GPT-4o mini is the primary tool-capable model. Free models remain in the
    # fallback chain so temporary provider failures do not stop the agent.
    openrouter_model: str = "openai/gpt-4o-mini"
    openrouter_research_model: str = "openai/gpt-4o-mini"
    trade_intent_mode: Literal["off", "shadow", "active"] = "off"
    allow_paid_openrouter_models: bool = True
    openrouter_fallback_models: str = (
        "openai/gpt-oss-20b:free,"
        "baidu/ernie-5.5-flash-preview:free,"
        "nvidia/nemotron-3-ultra-550b-a55b:free,"
        "nvidia/nemotron-3.5-lightning:free,"
        "openrouter/free"
    )
    # Backward compatibility for existing installations using the old singular name.
    openrouter_fallback_model: str = ""
    # Выбрана платная модель — отвечает только она: при сбое повторяем её же, на бесплатные не уходим.
    openrouter_selected_model_only: bool = True
    openrouter_web_tools_enabled: bool = True
    openrouter_web_search_engine: str = "auto"
    openrouter_web_fetch_engine: str = "openrouter"
    openrouter_web_max_results: int = Field(default=5, ge=1, le=25)
    openrouter_web_max_total_results: int = Field(default=10, ge=1, le=50)
    openrouter_web_fetch_max_content_tokens: int = Field(default=8000, ge=500, le=50000)
    openrouter_datetime_tool_enabled: bool = True
    t_invest_token: str = Field(min_length=1)
    production_t_invest_token: str = ""
    t_invest_mcp_url: str = SANDBOX_MCP_URL
    allow_production_mcp: bool = False
    allow_production_trading: bool = False
    production_owner_username: str = ""
    # Заявки не ограничивает: поле остаётся только в ответах /v1 ради совместимости с приложением.
    max_trade_amount_rub: int = Field(default=10_000, ge=1, le=10_000_000)
    max_agent_steps: int = Field(default=8, ge=1, le=20)
    max_response_tokens: int = Field(default=2048, ge=128, le=8192)
    max_history_chars: int = Field(default=8000, ge=2000, le=50000)
    context_compact_trigger_pct: int = Field(default=85, ge=50, le=100)
    context_compact_target_pct: int = Field(default=55, ge=20, le=90)
    declaration_path: Path = Path("data/declaration.json")
    order_proposal_path: Path = Path("data/order_proposal.json")
    order_audit_path: Path = Path("data/order_audit.jsonl")
    basket_path: Path = Path("data/basket.json")
    # Лента агента: события мониторинга портфеля (сверка счёта с профилем клиента).
    monitor_path: Path = Path("data/monitor.json")
    # Как часто сервер сам сверяет счета с профилями, минуты; 0 — не сверять по расписанию.
    monitor_interval_minutes: int = Field(default=15, ge=0, le=1440)
    alert_worker_enabled: bool = True
    apns_key_path: Path = Path("/run/secrets/apns/AuthKey.p8")
    apns_key_id: str = ""
    apns_team_id: str = ""
    apns_topic: str = "com.tbonds.app"
    apns_allow_development: bool = False
    table_artifacts_dir: Path = Path("data/tables")
    documents_dir: Path = Path("data/documents")
    qdrant_url: str = "http://127.0.0.1:6333"
    qdrant_collection: str = "bond_agent_knowledge_v1"
    qdrant_api_key: str | None = None
    rag_embedding_model: str = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
    rag_embedding_dimensions: int = Field(default=384, ge=32, le=4096)
    rag_legacy_sqlite_path: Path = Path("data/rag.sqlite3")
    auth_required: bool = True
    auth_db_path: Path = Path("data/auth.sqlite3")
    database_url: str | None = None
    user_data_root: Path = Path("data/users")
    sandbox_account_id: str = ""

    @property
    def auth_dsn(self) -> str | None:
        import os
        # An empty conninfo asks libpq to use the PG* environment supplied by Compose.
        return self.database_url or ("" if os.getenv("PGHOST") else None)

    @property
    def push_configured(self) -> bool:
        return bool(self.alert_worker_enabled and self.apns_key_id and self.apns_team_id and self.apns_topic)

    def for_user(self, user_id: str) -> "Settings":
        """Scope private user state while keeping the knowledge base shared."""

        safe_user_id = "".join(character for character in user_id if character.isalnum())
        if not safe_user_id:
            raise ValueError("Invalid user id")
        root = self.user_data_root / safe_user_id
        return self.model_copy(
            update={
                "declaration_path": root / "declaration.json",
                "order_proposal_path": root / "order_proposal.json",
                "order_audit_path": root / "order_audit.jsonl",
                "basket_path": root / "basket.json",
                "monitor_path": root / "monitor.json",
                "table_artifacts_dir": root / "tables",
            }
        )

    @property
    def openrouter_fallback_model_list(self) -> tuple[str, ...]:
        """Return a stable, de-duplicated fallback chain from environment settings."""

        candidates = [
            *self.openrouter_fallback_models.split(","),
            self.openrouter_fallback_model,
        ]
        result: list[str] = []
        for candidate in candidates:
            model = candidate.strip()
            if not self.allow_paid_openrouter_models and not (
                model == "openrouter/free" or model.endswith(":free")
            ):
                continue
            if model and model not in result:
                result.append(model)
        return tuple(result)

    def fallback_models_for(self, model: str) -> tuple[str, ...]:
        """Запасные модели для выбранной: у платной при включённом правиле их нет."""

        if self.openrouter_selected_model_only and not is_free_model(model):
            return ()
        return self.openrouter_fallback_model_list

    @model_validator(mode="after")
    def block_production_by_default(self) -> "Settings":
        if not self.allow_paid_openrouter_models:
            if not (
                self.openrouter_model == "openrouter/free"
                or self.openrouter_model.endswith(":free")
            ):
                object.__setattr__(self, "openrouter_model", "openrouter/free")
            if not (
                self.openrouter_research_model == "openrouter/free"
                or self.openrouter_research_model.endswith(":free")
            ):
                object.__setattr__(self, "openrouter_research_model", "openrouter/free")
        normalized = self.t_invest_mcp_url.rstrip("/")
        sandbox = SANDBOX_MCP_URL.rstrip("/")
        production = PRODUCTION_MCP_URL.rstrip("/")
        if normalized not in {sandbox, production}:
            raise ValueError("Разрешены только официальные MCP T‑Invest: песочница или боевой контур.")
        if normalized == production and not self.allow_production_mcp:
            raise ValueError(
                "Подключение к боевому MCP заблокировано. Явное разрешение возможно через "
                "ALLOW_PRODUCTION_MCP=true."
            )
        if normalized == production:
            if not self.production_t_invest_token.strip():
                raise ValueError("Для боевого MCP задайте отдельный PRODUCTION_T_INVEST_TOKEN.")
            if not self.production_owner_username.strip():
                raise ValueError("Для боевого MCP задайте PRODUCTION_OWNER_USERNAME.")
            object.__setattr__(self, "t_invest_token", self.production_t_invest_token.strip())
        if self.context_compact_target_pct >= self.context_compact_trigger_pct:
            raise ValueError("CONTEXT_COMPACT_TARGET_PCT must be lower than the trigger")
        if self.openrouter_web_max_total_results < self.openrouter_web_max_results:
            raise ValueError(
                "OPENROUTER_WEB_MAX_TOTAL_RESULTS must be at least OPENROUTER_WEB_MAX_RESULTS"
            )
        return self

    @property
    def is_sandbox(self) -> bool:
        return self.t_invest_mcp_url.rstrip("/") == SANDBOX_MCP_URL.rstrip("/")
