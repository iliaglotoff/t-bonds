from __future__ import annotations

import json
import re
from typing import Any

from .declaration import CLIENT_ONLY_FIELDS, DeclarationStore, InvestmentDeclaration
from .orders import OrderProposalStore
from .table_artifacts import TableArtifactStore


def _profile_patch_schema() -> dict[str, Any]:
    """Поля профиля, которые модель может менять по просьбе клиента. Анкета, тип и поручения — не её."""

    schema = InvestmentDeclaration.model_json_schema()
    props = {k: v for k, v in schema.get("properties", {}).items() if k not in CLIENT_ONLY_FIELDS}
    return {"type": "object", "properties": props, "additionalProperties": False}


GET_DECLARATION_TOOL = {
    "type": "function",
    "function": {
        "name": "get_declaration",
        "description": "Получить инвестиционный профиль клиента: тип, параметры и поручения.",
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
    },
}

SAVE_DECLARATION_TOOL = {
    "type": "function",
    "function": {
        "name": "save_declaration_draft",
        "description": (
            "Изменить параметры инвестиционного профиля клиента. Передавай только поля, которые клиент "
            "попросил изменить; остальные сохранятся. Это не подтверждение и не разрешение на торговлю."
        ),
        "parameters": _profile_patch_schema(),
    },
}

PREPARE_TRADE_ORDER_TOOL = {
    "type": "function",
    "function": {
        "name": "prepare_trade_order",
        "description": (
            "Подготовить предложение заявки на покупку или продажу облигации: "
            "лимитной, по лучшей цене или рыночной. "
            "Инструмент создаёт карточку заявки с кнопкой «Подтвердить» под ответом; "
            "заявка уходит только по нажатию этой кнопки."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "account_id": {"type": "string", "description": "ID песочного брокерского счёта"},
                "instrument_id": {
                    "type": "string",
                    "description": "Проверенный ticker_classCode из позиции портфеля или каталога T-Invest. Никогда не составляй идентификатор из названия бумаги.",
                },
                "instrument_name": {"type": "string", "description": "Название для подтверждения"},
                "quantity": {"type": "integer", "minimum": 1, "description": "Количество лотов"},
                "direction": {
                    "type": "string",
                    "enum": ["ORDER_DIRECTION_BUY", "ORDER_DIRECTION_SELL"],
                    "description": "Покупка или продажа",
                },
                "order_type": {
                    "type": "string",
                    "enum": [
                        "ORDER_TYPE_LIMIT",
                        "ORDER_TYPE_BESTPRICE",
                        "ORDER_TYPE_MARKET",
                    ],
                    "description": "Режим заявки; по умолчанию лимитная",
                },
                "price": {
                    "type": "string",
                    "description": "Лимитная цена; обязательна только для лимитной заявки",
                },
                "price_type": {
                    "type": "string",
                    "enum": ["PRICE_TYPE_CURRENCY", "PRICE_TYPE_POINT"],
                },
                "time_in_force": {
                    "type": "string",
                    "enum": [
                        "TIME_IN_FORCE_DAY",
                        "TIME_IN_FORCE_FILL_AND_KILL",
                        "TIME_IN_FORCE_FILL_OR_KILL",
                    ],
                    "description": "Срок действия лимитной заявки",
                },
                "rationale": {
                    "type": "string",
                    "description": ("Кратко: почему выбраны бумага, цена и количество. Без сумм в рублях, выручки "
                                    "и комиссии: их считает брокер и показывает карточка заявки"),
                },
            },
            "required": [
                "account_id",
                "instrument_id",
                "instrument_name",
                "quantity",
                "direction",
                "rationale",
            ],
            "additionalProperties": False,
        },
    },
}

_MONEY_SENTENCE = re.compile(r"₽|\bруб|комисси|выручк|к оплате|спишется|получите", re.IGNORECASE)


def without_money(rationale: str) -> str:
    """Убирает из обоснования модели фразы с деньгами: модель ошибалась в них в десять раз.

    Ручной тест 3 декабря 2026: «Ожидаемая выручка: 873,9 ₽ … комиссия 0,43695 ₽» при расчёте брокера 8 739 ₽ и 4,37 ₽.
    Сумму, НКД и комиссию клиент видит из расчёта T‑Invest.
    """
    sentences = re.split(r"(?<=[.!?])\s+", rationale.strip())
    kept = " ".join(s for s in sentences if s and not _MONEY_SENTENCE.search(s)).strip()
    return kept or "Заявка по вашему запросу. Сумму и комиссию покажет расчёт T‑Invest."


PUBLISH_TABLE_TOOL = {
    "type": "function",
    "function": {
        "name": "publish_table",
        "description": (
            "Создать проверенную таблицу для отображения в чате и скачивания в CSV и Markdown. "
            "Используй для сравнений трёх и более инструментов с одинаковыми полями."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "minLength": 1, "maxLength": 160},
                "columns": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 20,
                    "items": {"type": "string"},
                },
                "rows": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 200,
                    "items": {
                        "type": "array",
                        "items": {
                            "anyOf": [
                                {"type": "string"},
                                {"type": "number"},
                                {"type": "integer"},
                                {"type": "boolean"},
                                {"type": "null"},
                            ]
                        },
                    },
                },
                "notes": {"type": "string"},
            },
            "required": ["title", "columns", "rows"],
            "additionalProperties": False,
        },
    },
}


class LocalTools:
    def __init__(
        self,
        store: DeclarationStore,
        order_store: OrderProposalStore,
        table_store: TableArtifactStore,
        sandbox_account_id: str = "",
        environment: str = "sandbox",
    ) -> None:
        self.store = store
        self.order_store = order_store
        self.table_store = table_store
        self.sandbox_account_id = sandbox_account_id
        self.declaration_saved = False  # сохранял ли агент черновик профиля в этой реплике
        self.environment = environment if environment in {"sandbox", "production"} else "sandbox"

    @property
    def names(self) -> set[str]:
        return {
            "get_declaration",
            "save_declaration_draft",
            "prepare_sandbox_buy_order",
            "prepare_trade_order",
            "publish_table",
        }

    @property
    def schemas(self) -> list[dict]:
        return [
            GET_DECLARATION_TOOL,
            SAVE_DECLARATION_TOOL,
            PREPARE_TRADE_ORDER_TOOL,
            PUBLISH_TABLE_TOOL,
        ]

    def schemas_for(self, names: set[str] | frozenset[str]) -> list[dict]:
        return [schema for schema in self.schemas if schema["function"]["name"] in names]

    def call(self, name: str, arguments: dict[str, Any]) -> str:
        if name == "get_declaration":
            declaration = self.store.get()
            payload = declaration.model_dump(mode="json") if declaration else None
            return json.dumps({"declaration": payload}, ensure_ascii=False)
        if name == "save_declaration_draft":
            declaration = self.store.merge_draft(arguments, protect=CLIENT_ONLY_FIELDS)
            self.declaration_saved = True
            return json.dumps(
                {
                    "status": "draft_saved",
                    "warning": "Профиль изменён и ждёт подтверждения клиента в приложении. Это не торговое поручение.",
                    "declaration": declaration.model_dump(mode="json"),
                },
                ensure_ascii=False,
            )
        if name in {"prepare_sandbox_buy_order", "prepare_trade_order"}:
            if name == "prepare_sandbox_buy_order":
                arguments = {**arguments, "direction": "ORDER_DIRECTION_BUY"}
            if (
                self.sandbox_account_id
                and arguments.get("account_id") != self.sandbox_account_id
            ):
                raise PermissionError(
                    "Заявка должна использовать счёт, выбранный в профиле."
                )
            arguments = {**arguments, "rationale": without_money(str(arguments.get("rationale") or ""))}
            order = self.order_store.save_pending({**arguments, "environment": self.environment})
            return json.dumps(
                {
                    "status": "awaiting_human_confirmation",
                    "warning": (
                        "Заявка ещё не отправлена. Под ответом появится карточка с кнопкой "
                        "«Подтвердить». Не проси пользователя вводить коды или фразы подтверждения."
                    ),
                    "proposal": order.model_dump(mode="json"),
                },
                ensure_ascii=False,
            )
        if name == "publish_table":
            artifact = self.table_store.publish(arguments)
            return json.dumps(
                {
                    "status": "table_published",
                    "title": artifact.title,
                    "rows": len(artifact.rows),
                    "columns": artifact.columns,
                    "message": "Таблица показана под чатом; доступны файлы CSV и Markdown.",
                },
                ensure_ascii=False,
            )
        raise KeyError(f"Unknown local tool: {name}")
