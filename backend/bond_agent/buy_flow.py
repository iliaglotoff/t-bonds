"""Deterministic purchase clarification, recovered from the user's saved chat.

Only our immediately preceding clarification can resume a request. No model,
new API fields, or account-global intent state; unrelated messages cancel it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Sequence

from .limit_purchase import explicit_limit
from .purchase import (_amount, _lots, _ordinal, _pieces, _refs_all, ISIN_RE,
                       is_purchase_request, name_query, non_bond_asset)
from .security import is_advice_question

PREFIX = "Для покупки облигаций: "
_NO_OFZ = re.compile(
    r"\b(?:без|исключи(?:те)?|убери(?:те)?|не\s+(?:покупай(?:те)?|бери(?:те)?|добавляй(?:те)?))\s+"
    r"(?:офз|государственн\w*\s+облигаци\w*)\b",
    re.I,
)


def excludes_ofz(text: str) -> bool:
    return bool(_NO_OFZ.search(text))


@dataclass
class BuyPlan:
    text: str
    question: str | None = None
    criteria: dict[str, Any] | None = None


def _horizon(text: str) -> float | None:
    match = re.search(r"(?:на|до|срок\w*)\s+(\d+(?:[.,]\d+)?)\s*(год\w*|лет|мес\w*)", text, re.I)
    if match:
        value = float(match[1].replace(",", "."))
        return value / 12 if match[2].lower().startswith("мес") else value
    if re.search(r"\bна\s+год\b", text, re.I):
        return 1.0
    return None


def invest_command(text: str) -> str | None:
    """«На счёт пришло 30 тысяч, вложи на два года» — та же покупка, что «купи облигации на 30 000 ₽ на 2 года»."""

    if not re.search(r"(?<![а-яё])(?:вложи(?:те)?|инвестируй(?:те)?|размести(?:те)?)(?![а-яё])", text, re.I):
        return None
    if is_advice_question(text) or re.search(r"(?<![а-яё])не\s+(?:вклад|влож|инвест)", text, re.I):
        return None
    if re.search(r"(?<![а-яё])в\s+(?!ОФЗ)[А-ЯЁA-Z]", text):
        return None  # названа конкретная компания: разбирает обычная покупка
    probe = re.sub(r"(\d[\d \u00a0]*(?:[.,]\d+)?\s*(?:тыс\w*|млн|миллион\w*|[кk])?)\s*(?:руб\w*|₽)?", r"на \1 ", text, count=1)
    total, _ = _amount(probe)
    money = f"на {total:.0f} ₽" if total is not None else ""
    if not money and re.search(r"свободн\w*\s+(?:деньги|средств\w*|рубл\w*)|вс[её]\s+деньги|остаток", text, re.I):
        money = "на все свободные деньги"
    words = {"один": "1", "два": "2", "три": "3", "четыре": "4", "пять": "5"}
    term = re.search(r"на\s+(один|два|три|четыре|пять|\d+(?:[.,]\d+)?)\s*(год\w*|лет|мес\w*)", text, re.I)
    period = f"на {words.get(term[1].lower(), term[1])} {term[2]}" if term else ""
    if excludes_ofz(text):
        what = "облигации без ОФЗ"
    else:
        what = "ОФЗ" if re.search(r"(?<![а-яё])офз(?![а-яё])", text, re.I) else "облигации"
    return " ".join(f"Купи {what} {money} {period}".split())


def _generic(text: str) -> bool:
    if ISIN_RE.search(text) or _refs_all(text) or _ordinal(text) is not None:
        return False
    rest = re.sub(r"(?:на|до)\s+(?:\d+(?:[.,]\d+)?\s*(?:год\w*|лет|мес\w*)|год)", " ", text, flags=re.I)
    rest = name_query(_NO_OFZ.sub(" ", rest))
    rest = re.sub(r"\b(?:офз|корпоративн\w*|государственн\w*|компан\w*|также|только|или|и|надежн\w*|надёжн\w*|консервативн\w*|по|моему|профилю)\b", " ", rest, flags=re.I)
    return not rest.strip()


def _answer(question: str, text: str, previous: str = "") -> str | None:
    """Only a value for a known slot may resume a saved purchase clarification."""
    if re.fullmatch(r"да|ок|окей", text, re.I):
        return ""  # re-asking is handled separately; do not contaminate the request
    if is_purchase_request(text) or re.search(r"\b(?:подбер\w*|подобра\w*|покажи|найди|расскажи|проанализируй|отмен\w*)\b", text, re.I):
        return None
    if "максимальную цену" in question.lower():
        price = re.fullmatch(
            r"(?:по\s+|цена\s+|лимит(?:ная цена)?\s+)?(\d+(?:[.,]\d+)?\s*(?:%|процент\w*|пункт\w*|п\.|₽|руб\w*)"
            r"(?:\s+(?:от\s+)?номинал\w*|\s+за\s+(?:облигаци\w*|бумаг\w*|штук\w*))?)(?:,\s*(.+?))?[.! ]*", text, re.I)
        if price:
            if price[2]:
                repeated = re.fullmatch(r"(один|\d+)\s+лот(?:а|ов)?\s+(ОФЗ\s+\d{5})", price[2], re.I)
                if not repeated or _lots(price[2]) != _lots(previous) or not re.search(r"\b"+re.escape(repeated[2])+r"\b", previous, re.I):
                    return None
            return "лимитная цена " + price[1]
        return None
    if "какой выпуск" in question.lower():
        if not re.search(r"[?]|\b(?:что|как|где|почему|отмен\w*)\b", text, re.I) and (ISIN_RE.search(text) or re.search(r"\d{4,}", text)):
            return text
        return None
    if _amount(text) != (None, None):
        return text
    if "на какую сумму" in question.lower():
        if re.fullmatch(r"(?:на\s+)?\d[\d \u00a0\u202f]*(?:[.,]\d+)?\s*(?:тыс\w*|млн|лям\w*|[кkmм]|т\.)?\s*(?:руб(?:ль|ля|лей)?\.?|₽|р\.?)?[.! ]*", text, re.I):
            return text if re.match(r"на\s+", text, re.I) else "на " + text
        return None
    if "на какой срок" in question.lower():
        words = {"один": "1", "два": "2", "три": "3", "пять": "5", "десять": "10"}
        text = re.sub(r"^на\s+", "", text, flags=re.I)
        for word, number in words.items():
            text = re.sub(r"^" + word + r"\b", number, text, flags=re.I)
        if re.fullmatch(r"(?:\d+(?:[.,]\d+)?\s*)?(?:год\w*|лет|мес\w*)", text, re.I):
            return "на " + text
        if re.fullmatch(r"по (?:моему )?профилю", text, re.I):
            return text
        return None
    if "только ОФЗ" in question:
        if _NO_OFZ.fullmatch(text.strip(".! ")):
            return "без ОФЗ"
        if re.fullmatch(r"(?:(?:только|также|и|или|так же)\s+)?(?:ОФЗ|государственные(?: облигации)?|корпоративные(?: облигации)?|облигации компаний)(?: и (?:ОФЗ|компании|корпоративные|облигации компаний))?", text, re.I):
            return text
        if re.fullmatch(r"по (?:моему )?профилю", text, re.I):
            return text
    return None


def purchase_plan(conversation: Sequence[dict[str, str]], profile: Any = None) -> BuyPlan | None:
    turns = [m for m in conversation if m.get("role") in {"user", "assistant"}]
    if not turns or turns[-1]["role"] != "user":
        return None
    latest = turns[-1]["content"].strip()
    text = latest
    if _pieces(latest) and re.fullmatch(r"\d+\s+самую\s+деш[её]вую[.! ]*", latest, re.I):
        return BuyPlan(latest, PREFIX + "какой выпуск купить? Укажите номер ОФЗ или ISIN; количество уже указано.")
    # A new purchase starts fresh; a standalone discovery request ends the old
    # clarification even when it mentions a profile, OFZ or a number.
    if not is_purchase_request(_NO_OFZ.sub(" ", latest)):
        if len(turns) < 2 or turns[-2]["role"] != "assistant" or not turns[-2]["content"].startswith(PREFIX):
            return None
        if re.fullmatch(r"да|ок|окей", latest, re.I):
            return BuyPlan(latest, question=turns[-2]["content"])
        answer = _answer(turns[-2]["content"], latest, turns[-3]["content"] if len(turns) >= 3 else "")
        if answer is None:
            return None
        index = len(turns) - 2
        parts = [answer]
        while index >= 1 and turns[index]["role"] == "assistant" and turns[index]["content"].startswith(PREFIX):
            previous = turns[index - 1]
            if previous["role"] != "user":
                return None
            short_choice = bool(re.fullmatch(r"\d+\s+самую\s+деш[её]вую[.! ]*", previous["content"], re.I))
            if is_purchase_request(previous["content"]) or short_choice:
                parts.insert(0, previous["content"])
                text = " ".join(parts)
                if "какой выпуск" in turns[index]["content"].lower():
                    lots = _lots(previous["content"])
                    pieces = _pieces(previous["content"])
                    if lots:
                        text = f"Купи {lots} лотов {answer}"
                    elif pieces:
                        text = f"Купи {pieces} штук {answer}"
                break
            if index < 3 or turns[index - 2]["role"] != "assistant" or not turns[index - 2]["content"].startswith(PREFIX):
                return None
            prior_answer = _answer(turns[index - 2]["content"], previous["content"])
            if prior_answer is None:
                return None
            if prior_answer:
                parts.insert(0, prior_answer)
            index -= 2
        else:
            return None
    intent = _NO_OFZ.sub(" ", text)
    if (not is_purchase_request(intent) or is_advice_question(text) or non_bond_asset(text)
            or re.search(r"\bне\s+(купи\w*|покуп\w*|бери)|отмен|повтори|столько же|то же|ещ[её] раз", intent, re.I)):
        return None
    total, per = _amount(text)
    if re.search(r"лимит", text, re.I):
        if not explicit_limit(text):
            return BuyPlan(text, PREFIX + "какую максимальную цену за облигацию поставить? Укажите число и единицу: % номинала или ₽. «Чуть выше рынка» не задаёт точную цену.")
        return BuyPlan(text) if text != latest else None
    generic = _generic(text)
    if (_pieces(text) or _lots(text)) and (generic or re.search(r"самую\s+деш[её]вую", text, re.I)):
        return BuyPlan(text, PREFIX + "какой выпуск купить? Укажите номер ОФЗ или ISIN; количество уже указано.")
    # Named issues, table selections and explicit quantities keep the existing resolver.
    if not generic:
        if total is not None or per is not None or _pieces(text) or _lots(text) or re.search(r"на\s+вс[её]\w*\s+(деньги|баланс|средств)", text, re.I):
            return BuyPlan(text) if text != latest else None
        if name_query(text) and not _refs_all(text) and _ordinal(text) is None and not re.search(r"рейтинг|доходн|купон|сектор|отрасл", text, re.I):
            return BuyPlan(text, PREFIX + f"на какую сумму подготовить «{name_query(text)}»?")
        return None
    all_cash = bool(re.search(r"на\s+вс[её]\w*\s+(?:свободн\w*\s+)?(?:деньги|средств\w*|баланс|сумм\w*|рубл\w*|кэш)", text, re.I))
    if total is None and not all_cash:
        return BuyPlan(text, PREFIX + "на какую сумму подготовить покупку?")
    if total is not None and (not total.is_finite() or not Decimal(0) < total <= Decimal("1000000000")):
        return BuyPlan(text, PREFIX + "укажите сумму от 1 до 1 000 000 000 ₽.")
    has_ofz = bool(re.search(r"\bофз\b|государственн", text, re.I))
    mixed = bool(re.search(r"корпоратив|компан", text, re.I))
    kind = "ofz" if has_ofz and not mixed else None
    if mixed and not has_ofz and not re.search(r"также", text, re.I):
        kind = "corporate"
    explicit = list(re.finditer(r"только\s+(офз|корпоратив\w*|облигаци\w*\s+компан\w*)", text, re.I))
    if explicit:
        kind = "ofz" if explicit[-1][1].lower() == "офз" else "corporate"
    if excludes_ofz(text):
        kind = "corporate"
    horizon = _horizon(text)
    use_profile = profile is not None and (profile.confirmed or bool(re.search(r"по.*профил", text, re.I)))
    money = "все свободные деньги" if total is None else f"{total:,.0f}".replace(",", " ") + " ₽"
    if not kind and not mixed and not use_profile:
        return BuyPlan(text, PREFIX + f"на {money} подобрать только ОФЗ или также облигации компаний?")
    if horizon is None and not use_profile:
        return BuyPlan(text, PREFIX + f"на какой срок подобрать облигации на {money}?")
    if horizon is not None and not 0 < horizon <= 30:
        return BuyPlan(text, PREFIX + "укажите срок от 1 месяца до 30 лет.")
    criteria = {"sector": "any", "objective": "balanced", "core": True, "max_issues": 10}
    if total is None:
        criteria["budget_share"] = 1.0
    else:
        criteria["budget_rub"] = str(total)
    if kind:
        criteria["kind"] = kind
    if horizon is not None:
        criteria["max_years"] = horizon
    return BuyPlan(text, criteria=criteria)
