"""Private references to verified chat artifacts for one account and trading mode."""
from __future__ import annotations

import re
from dataclasses import dataclass

from .basket import BasketStore
from .monitor_store import MonitorStore, claim, release

_CANONICAL = re.compile(r"[A-Z0-9]{3,25}_[A-Z0-9]{2,12}|(?:RU|SU)[A-Z0-9]{10}")
_DOCUMENT_ID = re.compile(r"[0-9a-f]{24}")
_ID = re.compile(r"[0-9a-f-]{32,36}")
_NO_TRADE = re.compile(
    r"^(?:(?:нет|спасибо)[, ]+)?(?:пока\s+)?(?:ничего\s+)?не\s+"
    r"(?:(?:продавай|покупай|отправляй|готовь)(?:те)?|делай\s+со\s+сч[её]том)"
    r"(?:\s+заявк[иу])?(?:[, ]+и\s+не\s+(?:продавай|покупай|отправляй)(?:те)?)*$"
)
_ACK = re.compile(r"(?:да[, ]+)?(?:цену|параметры)\s+(?:увидел[аи]?|вижу|понял[аи]?)")
_STATUS = re.compile(
    r"(?:отправлен\w*|ушл\w*|отправил\w*)[^.!?]{0,40}(?:черновик|отправлен|брокеру)|"
    r"\b(?:это|она|он|они|заявка|план)\s+(?:уже\s+)?отправлен\w*\s*\?"
)
_REFERENT = re.compile(r"\b(?:по ней|по нему|она|у неё|у нее|там|эт(?:ой|ого|от)\s+(?:бумаг\w*|выпуск\w*|эмитент\w*))\b", re.I)


def chat_command(text: str) -> str:
    """Strip conversational lead-ins only when followed by an explicit command."""
    return re.sub(
        r"^\s*(?:ладно[, ]+|стоп[, ]+уточню:\s*|нет,\s*не\s+вс[её][.!]\s*)"
        r"(?=подготов(?:ь|ьте)\b|продай(?:те)?\b|купи(?:те)?\b)", "", text, flags=re.I,
    )


def refusal(text: str) -> tuple[frozenset[str], str] | None:
    """Return cancelled sides and an independent instruction, if explicitly requested."""
    clauses = re.split(r"(?<=[.!?])\s+", text.strip())
    sides: set[str] = set()
    instruction = ""
    for clause in clauses:
        query = " ".join(clause.casefold().strip(" .!?").split())
        if re.match(r"^(?:(?:нет|пожалуйста)[, ]+)?(?:отмени(?:те)?|отмена|отменить)\b", query) and "?" not in clause:
            explicit = re.search(r"\b(?:продаж\w*|покупк\w*)\b", query)
            sides.update({"sell" if explicit[0].startswith("продаж") else "buy"} if explicit else {"buy", "sell"})
        elif english := re.fullmatch(r"(?:please )?(?:don't|do not) (buy|sell)(?: (?:or|and) (buy|sell))?(?: anything)?", query):
            sides.update(side for side in english.groups() if side)
        elif _NO_TRADE.fullmatch(query):
            named = {side for side, verb in (("buy", "покупай"), ("sell", "продавай")) if verb in query}
            sides.update(named or {"buy", "sell"})
        elif query == "остановись, ничего не готовь":
            sides.add("sell")
        elif re.fullmatch(r"(?:нет[, ]+)?(?:пока\s+)?без сделок|(?:я\s+)?передумал[аи]?"
                          r"(?:[, ]+пока не готовить заявки)?|пока не готовить заявки|ничего не готовить", query):
            sides.update(("buy", "sell"))
        elif re.match(r"^(?:дай(?:те)?\s+)?поручение\b", query):
            instruction = clause
    return (frozenset(sides), instruction) if sides else None


def is_draft_ack(text: str) -> bool:
    return bool(_ACK.fullmatch(text.casefold().strip(" .!?")))


def is_draft_status(text: str) -> bool:
    return bool(_STATUS.search(text.casefold()))


def requests_order_card(text: str, *, focused: bool) -> bool:
    query = " ".join(text.casefold().split()).strip(" .!?")
    if re.fullmatch(r"(?:покажи(?:те)?|открой(?:те)?|верни(?:те)?) (?:снова |мой |последний )?"
                    r"(?:черновик(?: заявки)?|карточку (?:этой |моей )?заявки)", query):
        return True
    return focused and bool(re.fullmatch(r"(?:нет кнопки|не вижу кнопку|где (?:кнопка|карточка))"
                                         r"(?: подтверждения| подтвердить(?: покупку| продажу)?)?", query))


def refers_to_instrument(text: str) -> bool:
    return bool(_REFERENT.search(text))


@dataclass
class ChatFocus:
    account_id: str | None
    mode: str
    instrument: str | None = None
    selection_id: str | None = None
    table_id: str | None = None
    draft_kind: str | None = None
    draft_id: str | None = None
    document_id: str | None = None

    @classmethod
    def load(cls, settings, state=None) -> ChatFocus:
        focus = cls(settings.sandbox_account_id, "sandbox" if settings.is_sandbox else "production")
        if not focus.in_scope(state):
            return focus
        for field, pattern in (("instrument", _CANONICAL), ("selection_id", _ID), ("table_id", _ID), ("draft_id", _ID),
                               ("document_id", _DOCUMENT_ID)):
            value = state.get(field)
            if isinstance(value, str) and pattern.fullmatch(value):
                setattr(focus, field, value)
        if focus.draft_id and state.get("draft_kind") in ("plan", "order", "basket"):
            focus.draft_kind = state["draft_kind"]
        return focus

    def in_scope(self, state) -> bool:
        return isinstance(state, dict) and (state.get("account_id"), state.get("mode")) == (self.account_id, self.mode)

    def matches(self, item) -> bool:
        return bool(item and self.account_id and item.account_id == self.account_id and item.environment == self.mode)

    def remember_instrument(self, value: str | None) -> None:
        self.instrument = value if value and _CANONICAL.fullmatch(value) else None

    def remember_draft(self, kind: str, artifact_id: str) -> None:
        self.draft_kind, self.draft_id = kind, artifact_id


def draft_reply(focus: ChatFocus, settings, orders, *, acknowledgment: bool) -> str:
    item = None
    if focus.draft_kind == "order":
        order = orders.get()
        if focus.matches(order) and order.request_id == focus.draft_id:
            item = order
    elif focus.draft_kind == "basket":
        basket = BasketStore(settings.basket_path).get()
        if focus.matches(basket) and basket.request_id == focus.draft_id:
            item = basket
    elif focus.draft_kind == "plan" and focus.account_id:
        plan = MonitorStore(settings.monitor_path).get(focus.account_id, focus.draft_id)
        if focus.matches(plan):
            item = plan
    if item is None:
        if acknowledgment:
            return "Понял. Если захотите подготовить заявку, укажите выпуск и условия."
        return "В этом диалоге для выбранного счёта нет связанной заявки. История отправки доступна в разделе «Заявки»."
    if item.status in {"pending", "new"}:
        return "Это черновик. Заявки не отправлены. Для отправки нажмите «Подтвердить» в карточке."
    lines = getattr(item, "actions", getattr(item, "legs", None))
    count = sum(line.status == "submitted" for line in lines) if lines is not None else int(item.status == "submitted")
    if item.status in {"cancelled", "dismissed"} and count == 0:
        return "Черновик закрыт. Подтверждённых отправок по этой карточке нет."
    if count:
        return f"Подтверждена отправка заявок брокеру: {count}. Фактическое исполнение проверьте в разделе «Заявки»."
    return "Отправка не подтверждена. Проверьте раздел «Заявки», прежде чем пытаться отправить повторно."


def cancel_drafts(focus: ChatFocus, settings, orders, sides: frozenset[str]) -> tuple[str, list[dict]]:
    """Dismiss unsubmitted local drafts only. Never cancel an order at the broker."""
    from .rebalance_policy import POLICY_VERSION

    descriptions = []
    closed_plans = []
    if focus.account_id:
        if "buy" in sides:
            baskets = BasketStore(settings.basket_path, settings.order_audit_path)
            basket = baskets.get()
            if focus.matches(basket) and basket.status == "pending":
                try:
                    baskets.transition(basket.request_id, "cancelled", "basket_cancelled", only_pending=True)
                except ValueError:
                    pass  # The draft changed before it could be cancelled.
                else:
                    descriptions.append("корзину покупки"
                                        if len(basket.legs) != 1 else f"покупку: {basket.legs[0].name}")
        order = orders.get()
        if focus.matches(order) and order.status == "pending" and order.direction.rsplit("_", 1)[-1].lower() in sides:
            try:
                orders.transition(order.request_id, "cancelled")
            except ValueError:
                pass
            else:
                side = "продажу" if order.direction.endswith("SELL") else "покупку"
                descriptions.append(f"{side}: {order.instrument_name}")
        store = MonitorStore(settings.monitor_path, settings.order_audit_path)
        for candidate in store.open_events(focus.account_id).values():
            if candidate.kind != "rebalance" or candidate.subject not in {"sale_all", POLICY_VERSION} or not claim(candidate.id):
                continue
            try:
                event = store.get(focus.account_id, candidate.id)
                if (focus.matches(event) and event.status == "new" and event.actions
                        and all(action.status == "pending" and action.side in sides for action in event.actions)):
                    event.status = "dismissed"
                    store.save_event(event, "chat_plan_dismissed")
                    descriptions.append("план продажи" if event.subject == "sale_all" else "план ребалансировки")
                    closed_plans.append(event.public())
            finally:
                release(candidate.id)
    if not descriptions:
        return "На выбранном счёте нет подходящих неотправленных черновиков. Отправленные заявки доступны в разделе «Заявки».", []
    return "Отменил " + ", ".join(descriptions) + ". Эти заявки не отправлялись.", closed_plans
