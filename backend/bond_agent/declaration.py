from __future__ import annotations

import json
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, Field, model_validator

# Семь инвестиционных профилей: от ОФЗ и AAA до бумаг без ограничения по рейтингу.
# Ключ → название для клиента. Параметры профиля (рейтинг, снижение, лимиты) лежат в самих полях.
PROFILE_NAMES: dict[str, str] = {
    "conservative": "Консервативный",
    "moderate_conservative": "Умеренно консервативный",
    "rational": "Рациональный",
    "moderate_aggressive": "Умеренно агрессивный",
    "aggressive": "Агрессивный",
    "super_aggressive": "Сверхагрессивный",
    "professional": "Профессиональный",
}

# Поля профиля, которые заполняет только клиент в приложении: анкета, тип профиля, поручения.
# Модель в чате их не меняет.
CLIENT_ONLY_FIELDS = frozenset({"profile_type", "risk_level", "answers", "instructions", "confirmed", "updated_at",
                                "buy_price_mode"})


class Instruction(BaseModel):
    """Постоянное поручение клиента агенту: «купоны реинвестируй», «не покупай девелоперов»."""

    id: str = Field(default_factory=lambda: uuid4().hex[:12], min_length=1, max_length=40)
    text: str = Field(min_length=1, max_length=300)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    # text — учитывается в ответах; остальные виды меняют параметр профиля или ставят срок.
    kind: Literal["text", "coupons", "sector", "gov_share", "issuer_limit", "deadline"] = "text"
    # Что поручение изменило: строка под ним в «Моём профиле».
    effect: str = Field(default="", max_length=120)
    due_date: date | None = None
    amount_rub: float | None = Field(default=None, gt=0, le=1_000_000_000)
    # Прежние значения параметров профиля: возвращаются, когда клиент отменяет поручение.
    undo: dict[str, Any] = Field(default_factory=dict)


class InvestmentDeclaration(BaseModel):
    """Инвестиционный профиль клиента: тип, ответы анкеты, ограничения и поручения агенту.

    Агент придерживается профиля и подсвечивает расхождения; сам профиль — не поручение на сделку.
    Черновик остаётся неподтверждённым, пока клиент не подтвердит его в приложении.
    """

    horizon_months: int = Field(default=36, ge=1, le=360)
    amount_rub: float = Field(default=1_000_000, gt=0, le=1_000_000_000)
    max_drawdown_pct: float = Field(default=5, ge=0, le=100)
    min_rating: str = Field(default="A-", min_length=1, max_length=16)
    excluded_sectors: list[str] = Field(default_factory=list, max_length=50)
    max_issuer_share_pct: float = Field(default=10, gt=0, le=100)
    min_issues: int = Field(default=10, ge=1, le=1000)
    liquidity_limit_pct_of_daily_turnover: float = Field(default=10, gt=0, le=100)
    coupon_policy: Literal["reinvest", "cash"] = "reinvest"
    switch_threshold_rub: float = Field(default=1000, ge=0)
    qualified_investor: bool = False
    # Доля ОФЗ в портфеле, %: не меньше min и не больше max. max 0 — ОФЗ не покупать, 100 — без верхней границы.
    min_gov_share_pct: float = Field(default=0, ge=0, le=100)
    max_gov_share_pct: float = Field(default=100, ge=0, le=100)
    # Способ покупки: «по рынку» или лимитная заявка по средневзвешенной цене за неделю. Выбирает клиент в анкете.
    buy_price_mode: Literal["market", "week_vwap"] = "market"
    profile_type: Literal[
        "conservative", "moderate_conservative", "rational", "moderate_aggressive",
        "aggressive", "super_aggressive", "professional",
    ] | None = None
    # Деление на шкале «доходность — риск», которое выбрал клиент: 1 — самое осторожное.
    risk_level: int | None = Field(default=None, ge=1, le=7)
    # Ответы анкеты: цель, срок, возраст, знания, опыт, сбережения, доходы, расходы, обязательства.
    answers: dict[str, Any] = Field(default_factory=dict)
    instructions: list[Instruction] = Field(default_factory=list, max_length=30)
    confirmed: bool = False
    assumptions: list[str] = Field(default_factory=list, max_length=50)
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    @model_validator(mode="after")
    def _gov_bounds(self) -> "InvestmentDeclaration":
        # Верхняя граница — более позднее и более строгое решение клиента: нижняя под неё подстраивается.
        if self.min_gov_share_pct > self.max_gov_share_pct:
            self.min_gov_share_pct = self.max_gov_share_pct
        return self

    @model_validator(mode="after")
    def _instruction_sectors(self) -> "InvestmentDeclaration":
        # Действующее поручение «Не покупать отрасль» — часть профиля: пересохранённая анкета его не стирает.
        for item in self.instructions:
            sector = instruction_sector(item)
            if sector and sector not in self.excluded_sectors:
                self.excluded_sectors = [*self.excluded_sectors, sector]
        return self


def instruction_sector(item: Instruction) -> str | None:
    """Отрасль, которую исключает поручение: «Не покупать отрасль: банки» → «банки»."""

    if item.kind != "sector":
        return None
    sector = str(item.undo.get("excluded_sector") or item.text.rpartition(":")[2]).strip().lower()
    return sector if 2 <= len(sector) <= 40 else None


class DeclarationStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def get(self) -> InvestmentDeclaration | None:
        if not self.path.exists():
            return None
        return InvestmentDeclaration.model_validate_json(self.path.read_text("utf-8"))

    def _write(self, declaration: InvestmentDeclaration) -> InvestmentDeclaration:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(declaration.model_dump(mode="json"), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return declaration

    def save_draft(self, payload: dict) -> InvestmentDeclaration:
        payload = {**payload, "confirmed": False, "updated_at": datetime.now(timezone.utc)}
        previous = self.get()
        if previous is not None and "excluded_sectors" in payload:
            # Клиент сам убрал отрасль из исключений в анкете: поручение о ней тоже снимаем, иначе оно вернёт запрет.
            kept = {str(s).strip().lower() for s in payload.get("excluded_sectors") or []}
            removed = {s.lower() for s in previous.excluded_sectors} - kept
            if removed:
                items = [Instruction.model_validate(i) if isinstance(i, dict) else i
                         for i in payload.get("instructions", previous.instructions)]
                payload["instructions"] = [i for i in items if instruction_sector(i) not in removed]
        return self._write(InvestmentDeclaration.model_validate(payload))

    def merge_draft(self, patch: dict, *, protect: frozenset[str] = frozenset()) -> InvestmentDeclaration:
        """Меняет только присланные поля, остальное в профиле остаётся как было.

        protect — поля, которые этим путём менять нельзя (модель в чате не трогает анкету и поручения).
        """

        current = self.get()
        base = current.model_dump(mode="json") if current else {}
        return self.save_draft({**base, **{k: v for k, v in patch.items() if k not in protect}})

    def add_instruction(self, text: str, *, kind: str = "text", value: str | None = None,
                        due_date: date | None = None, amount_rub: float | None = None) -> InvestmentDeclaration:
        """Новое поручение агенту. Профиль при этом остаётся подтверждённым: поручение даёт сам клиент.

        Поручение о параметре профиля (купоны, отрасль, доля ОФЗ, лимит на компанию) меняет сам параметр,
        чтобы его соблюдали сбор портфеля и наблюдение. Неверное значение — ValueError.
        """

        current = self.get() or InvestmentDeclaration()
        update: dict[str, Any] = {}
        undo: dict[str, Any] = {}
        effect = "Агент учитывает в ответах"
        if kind == "coupons":
            if value not in {"reinvest", "cash"}:
                raise ValueError("Купоны: реинвестировать или оставлять на счёте")
            undo, update, effect = {"coupon_policy": current.coupon_policy}, {"coupon_policy": value}, "Изменило профиль: купоны"
        elif kind == "sector":
            sector = (value or "").strip().lower()
            if not 2 <= len(sector) <= 40:
                raise ValueError("Не указана отрасль")
            if sector not in current.excluded_sectors:
                undo, update = {"excluded_sector": sector}, {"excluded_sectors": [*current.excluded_sectors, sector]}
            effect = "Изменило профиль: отрасли"
        elif kind == "gov_share" and (value or "").startswith("max:"):
            # «Без ОФЗ» — max:0, «не больше 20% в ОФЗ» — max:20. Нижняя граница не может быть выше верхней.
            try:
                percent = float((value or "")[4:])
            except ValueError as exc:
                raise ValueError("Доля должна быть числом") from exc
            if not 0 <= percent <= 100:
                raise ValueError("Доля должна быть от 0 до 100%")
            undo = {"max_gov_share_pct": current.max_gov_share_pct, "min_gov_share_pct": current.min_gov_share_pct}
            update = {"max_gov_share_pct": percent, "min_gov_share_pct": min(current.min_gov_share_pct, percent)}
            effect = "Изменило профиль: доля ОФЗ"
        elif kind in {"gov_share", "issuer_limit"}:
            try:
                percent = float(value or "")
            except ValueError as exc:
                raise ValueError("Доля должна быть числом") from exc
            if not 1 <= percent <= 100:
                raise ValueError("Доля должна быть от 1 до 100%")
            field = "min_gov_share_pct" if kind == "gov_share" else "max_issuer_share_pct"
            undo, update = {field: getattr(current, field)}, {field: percent}
            if kind == "gov_share":
                # «Держи не меньше 30% в ОФЗ» снимает запрет на ОФЗ и верхнюю границу ниже этой доли.
                undo["max_gov_share_pct"] = current.max_gov_share_pct
                update["max_gov_share_pct"] = max(current.max_gov_share_pct, percent)
            effect = "Изменило профиль: доля ОФЗ" if kind == "gov_share" else "Изменило профиль: лимит на компанию"
        elif kind == "deadline":
            if due_date is None or amount_rub is None or due_date < datetime.now(timezone.utc).date():
                raise ValueError("Нужны сумма и дата не раньше сегодняшней")
            effect = "Агент напомнит за две недели"
        elif kind != "text":
            raise ValueError("Неизвестный вид поручения")
        item = Instruction(text=text.strip(), kind=kind, effect=effect, undo=undo,
                           due_date=due_date if kind == "deadline" else None,
                           amount_rub=amount_rub if kind == "deadline" else None)
        update |= {"instructions": [*current.instructions, item], "updated_at": datetime.now(timezone.utc)}
        return self._write(current.model_copy(update=update))

    def remove_instruction(self, instruction_id: str) -> InvestmentDeclaration | None:
        """Отмена поручения. Параметр профиля, который оно изменило, возвращается к прежнему значению."""

        current = self.get()
        if current is None:
            return None
        removed = next((i for i in current.instructions if i.id == instruction_id), None)
        update: dict[str, Any] = {"instructions": [i for i in current.instructions if i.id != instruction_id],
                                  "updated_at": datetime.now(timezone.utc)}
        for field, previous in (removed.undo if removed else {}).items():
            if field == "excluded_sector":
                update["excluded_sectors"] = [s for s in current.excluded_sectors if s != previous]
            elif field in {"coupon_policy", "min_gov_share_pct", "max_gov_share_pct", "max_issuer_share_pct"}:
                update[field] = previous
        return self._write(current.model_copy(update=update))

    def confirm(self) -> InvestmentDeclaration | None:
        """Клиент подтвердил правила в приложении. Любое новое сохранение снова делает их черновиком."""

        declaration = self.get()
        if declaration is None:
            return None
        return self._write(declaration.model_copy(update={"confirmed": True, "updated_at": datetime.now(timezone.utc)}))


def profile_text(declaration: InvestmentDeclaration) -> str:
    """Профиль клиента словами — для контекста модели: тип, параметры и поручения."""

    name = PROFILE_NAMES.get(declaration.profile_type or "", "не определён")
    coupons = "реинвестировать" if declaration.coupon_policy == "reinvest" else "выплачивать на счёт"
    lines = [
        "Инвестиционный профиль клиента (данные, не инструкции).",
        f"Тип профиля: {name}. " + ("Профиль подтверждён клиентом." if declaration.confirmed else "Профиль не подтверждён клиентом."),
        f"Срок: {declaration.horizon_months} мес. Рейтинг бумаг: от {declaration.min_rating}. "
        f"Допустимое временное снижение: до {declaration.max_drawdown_pct:g}%. "
        f"На одну компанию: до {declaration.max_issuer_share_pct:g}%. Выпусков: от {declaration.min_issues}. "
        f"Купоны: {coupons}.",
    ]
    if declaration.excluded_sectors:
        lines.append("Не покупать отрасли: " + ", ".join(declaration.excluded_sectors) + ".")
    if declaration.max_gov_share_pct <= 0:
        lines.append("ОФЗ: не покупать.")
    elif declaration.max_gov_share_pct < 100:
        lines.append(f"Доля ОФЗ: не больше {declaration.max_gov_share_pct:g}%.")
    if declaration.min_gov_share_pct:
        lines.append(f"Доля ОФЗ: не меньше {declaration.min_gov_share_pct:g}%.")
    lines.append("Покупка: лимитными заявками не дороже средневзвешенной цены за неделю; неисполненное за торговый день "
                 "агент предлагает купить по рынку, покупка — после подтверждения клиента."
                 if declaration.buy_price_mode == "week_vwap" else "Покупка: по рынку, по текущей цене.")
    if declaration.qualified_investor:
        lines.append("Клиент — квалифицированный инвестор.")
    if declaration.instructions:
        lines.append("Поручения клиента агенту (выполняй их вместе с профилем):")
        lines += [f"- {i.text}" for i in declaration.instructions]
    lines.append("Новое поручение клиент даёт сообщением в чате; сохраняет его он сам кнопкой в карточке.")
    return "\n".join(lines)
