"""Поручения клиента агенту: разбор сообщения из чата в понятное поручение.

Разбирает код, модель не участвует. Чат только показывает, как поручение понято;
сохраняет его клиент кнопкой «Сохранить» в карточке под ответом.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from typing import Any

from .portfolio_builder import SECTOR_ISSUERS

# Клиент прямо называет сообщение поручением.
PREFIX = re.compile(r"^\s*(поручени[ея]|поручаю|запомни(те)?|дай(те)? поручение|новое поручение)\s*[:,.—–-]?\s*", re.IGNORECASE)
# «Напомни 25 декабря пополнить счёт на 20 000 ₽» — напоминание к дате.
REMIND = re.compile(r"^\s*(напомни(те)?|напоминай(те)?|поставь(те)? напоминание)\s*[:,.—–-]?\s*", re.IGNORECASE)
# «Поменяй максимальную долю на эмитента на 5%» — команда, а не вопрос.
SET_VERB = re.compile(r"(?<![а-яё])(поменя\w*|измени\w*|установи\w*|поставь\w*|сделай\w*|снизь\w*|понизь\w*|увеличь\w*|подними\w*|ограничь\w*)", re.IGNORECASE)
# «Подбери 3 облигации без девелоперов» — разовый запрос с условием, а не поручение на будущее.
SELECTION = re.compile(r"^\s*(?:пожалуйста[, ]+)?(подбер\w*|подобра\w*|найди\w*|покажи\w*|собер\w*|собрать|сформируй\w*|предложи\w*|посоветуй\w*|купи\w*|докупи\w*|вложи\w*|вложить)(?![а-яё])", re.IGNORECASE)
QUESTION = re.compile(r"\?|^\s*(что|как|какой|какая|какие|почему|зачем|сколько|можно ли|стоит ли|когда|где)(?![а-яё])", re.IGNORECASE)

# Слова клиента → отрасль в тех названиях, по которым сборщик портфеля исключает эмитентов.
SECTOR_WORDS: tuple[tuple[str, str], ...] = (
    (r"застройщик|девелоп|строител", "development"),
    (r"банк", "banks"),
    (r"лизинг", "leasing"),
    (r"нефт|газ", "oil_gas"),
    (r"металл|сталь", "metals"),
    (r"фарм", "pharma"),
    (r"медицин|клиник", "healthcare"),
    (r"телеком|связ|айти|(?<![а-яё])ит(?![а-яё])", "telecom"),
    (r"ритейл|магазин|торгов", "retail"),
    (r"энергет|электр", "energy"),
    (r"(?<![а-яё])апк(?![а-яё])|агро|сельск\w* хозяйств", "agro"),
    (r"хими|удобрен", "chemicals"),
    (r"транспорт|логист|перевозч", "transport"),
)
MONTHS = {"январ": 1, "феврал": 2, "март": 3, "апрел": 4, "ма": 5, "июн": 6, "июл": 7, "август": 8,
          "сентябр": 9, "октябр": 10, "ноябр": 11, "декабр": 12}
MONTH_RE = r"(январ[юя]|феврал[юя]|март[уа]|апрел[юя]|ма[юя]|июн[юя]|июл[юя]|август[уа]|сентябр[юя]|октябр[юя]|ноябр[юя]|декабр[юя])"
FRACTIONS = ((r"половин", 50.0), (r"треть", 33.0), (r"четверт", 25.0), (r"пят\w+ част", 20.0), (r"десят\w+ част", 10.0))


@dataclass
class InstructionDraft:
    """Как понято поручение: то, что видит клиент в карточке, и то, что вернётся при сохранении."""

    kind: str                      # text, coupons, sector, gov_share, issuer_limit, deadline
    text: str                      # формулировка для списка поручений
    title: str                     # что делать
    value: str                     # значение словами
    effect: str                    # что изменится после сохранения
    raw: str | None = None         # значение для сервера: reinvest, 33, девелопмент…
    due_date: str | None = None    # ГГГГ-ММ-ДД
    amount_rub: float | None = None
    now: str | None = None         # как сейчас на счёте — заполняет агент, если смог прочитать счёт

    def card(self) -> dict[str, Any]:
        return asdict(self)


# Одно отрицание может относиться к перечню через запятую, «и» или «или».
_EXCLUSION_LIST = re.compile(
    r"(?<![а-яё])(?:без|кроме|исключая|исключи(?:ть)?)\s+"
    r"([а-яё]+(?:(?:\s*,\s*|\s+(?:и|или)\s+)[а-яё]+)*)", re.I
)


def excluded_terms(text: str) -> set[str]:
    clauses = _EXCLUSION_LIST.findall(text.casefold().replace("ё", "е"))
    return {word for clause in clauses for word in re.findall(r"[а-яё]+", clause) if word not in {"и", "или"}}


def excluded_sector_keys(text: str) -> set[str]:
    words = excluded_terms(text)
    return {key for pattern, key in SECTOR_WORDS if any(re.search(pattern, word) for word in words)}


def excluded_in_request(text: str) -> tuple[str, ...]:
    """Названия эмитентов отраслей, исключённых в этом запросе."""
    return tuple(word for key in sorted(excluded_sector_keys(text)) for word in SECTOR_ISSUERS[key][1])


def blocked_sector(text: str, declaration: Any) -> str | None:
    """Отрасль из исключений профиля, бумагу которой клиент просит купить."""

    if declaration is None or not declaration.excluded_sectors:
        return None
    lowered = re.sub(r"(?<![а-яё])(?:без|кроме|исключая)\s+\S+", " ", text.lower().replace("ё", "е")) + " "
    for sector in declaration.excluded_sectors:
        for label, words in SECTOR_ISSUERS.values():
            if sector.lower()[:5] in label.lower() and any(
                    re.search(r"(?<![а-яё])" + re.escape(word.replace("ё", "е")), lowered) for word in words):
                return label
    return None


def _money(value: float) -> str:
    return f"{value:,.0f}".replace(",", " ") + " ₽"


def _day(value: date) -> str:
    return value.strftime("%d.%m.%Y")


def _percent(lowered: str) -> float | None:
    for pattern, value in FRACTIONS:
        if re.search(pattern, lowered):
            return value
    match = re.search(r"(\d{1,3})(?:[.,]\d+)?\s*(%|процент)", lowered)
    if not match:
        return None
    value = float(match.group(1))
    return value if 1 <= value <= 100 else None


def _amount(lowered: str) -> float | None:
    pattern = r"(\d[\d \u00a0]*(?:[.,]\d+)?)\s*(млн|миллион\w*|тыс\w*|к(?![а-яё]))?\s*(₽|руб\w*|р(?![а-яё]))?"
    for match in re.finditer(pattern, lowered):
        number = float(match.group(1).replace(" ", "").replace("\u00a0", "").replace(",", "."))
        unit = match.group(2) or ""
        if unit.startswith(("млн", "миллион")):
            number *= 1_000_000
        elif unit:
            number *= 1_000
        # «к 1 марта» — не сумма: нужна единица, знак рубля или хотя бы четырёхзначное число.
        if number >= 1000 and (unit or match.group(3) or float(match.group(1).replace(" ", "").replace("\u00a0", "").replace(",", ".")) >= 1000):
            return number
    return None


def _due(lowered: str, today: date) -> date | None:
    match = re.search(r"(?:к|до)\s+(\d{1,2})[./](\d{1,2})(?:[./](\d{2,4}))?", lowered)
    if match:
        day, month = int(match.group(1)), int(match.group(2))
        year = int(match.group(3)) if match.group(3) else today.year
        year += 2000 if year < 100 else 0
        try:
            found = date(year, month, day)
        except ValueError:
            return None
        return found if match.group(3) or found >= today else date(year + 1, month, day)
    match = re.search(r"(?:(?:к|до|в)\s+|(?<![\d.])(?=\d{1,2}\s+(?:" + MONTH_RE[1:] + r"))(?:(\d{1,2})\s+|(концу|началу|середине)\s+)?" + MONTH_RE, lowered)
    if match:
        month = next(number for stem, number in MONTHS.items() if match.group(3).startswith(stem) and
                     (stem != "ма" or match.group(3) in {"маю", "мая"}))
        day = int(match.group(1)) if match.group(1) else 28 if match.group(2) == "концу" else 15 if match.group(2) == "середине" else 1
        for year in (today.year, today.year + 1):
            try:
                found = date(year, month, day)
            except ValueError:
                return None
            if found >= today:
                return found
    match = re.search(r"через\s+(\d{1,3}|пол)?\s*(дн|день|недел|месяц|год|лет)", lowered)
    if match:
        count = 0.5 if match.group(1) == "пол" else float(match.group(1) or 1)
        days = {"дн": 1, "день": 1, "недел": 7, "месяц": 30, "год": 365, "лет": 365}[match.group(2)]
        return today + timedelta(days=round(count * days))
    return None


def parse_instruction(text: str, today: date | None = None) -> InstructionDraft | None:
    """Поручение из сообщения клиента; None — сообщение не поручение.

    Без слова «поручение» в начале распознаём только то, что однозначно звучит как указание:
    «купоны реинвестируй», «не покупай застройщиков», «держи треть в ОФЗ», «к марту понадобится 200 000 ₽».
    """

    today = today or date.today()
    reminder = REMIND.match(text)
    if reminder:
        body = REMIND.sub("", text, count=1).strip(" .!")
        lowered = body.lower().replace("ё", "е")
        due = _due(lowered, today)
        amount = _amount(lowered)
        if due is None:
            return None
        what = re.sub(r"(?:к|до|в)?\s*\d{1,2}[./]\d{1,2}(?:[./]\d{2,4})?|(?:к|до|в)?\s*(?:\d{1,2}\s+)?" + MONTH_RE + r"(?:\s+\d{4})?|через\s+\S+\s+\S+", " ", body, flags=re.I)
        what = " ".join(what.split()).strip(" ,.") or "проверить счёт"
        what = what[:1].lower() + what[1:]
        if amount is None:
            return InstructionDraft("text", f"{_day(due)}: {what}"[:300], "Напоминание", f"{_day(due)} — {what}"[:120],
                                    "Агент учтёт в ответах")
        return InstructionDraft("deadline", f"{_day(due)}: {what}"[:300], "Напоминание", f"{_day(due)} — {what}"[:120],
                                "Агент напомнит за две недели", due_date=due.isoformat(), amount_rub=amount, raw="reminder")
    explicit = bool(PREFIX.match(text))
    body = PREFIX.sub("", text, count=1).strip(" .!")
    lowered = body.lower().replace("ё", "е")
    if not body or (not explicit and QUESTION.search(body) and not SET_VERB.match(body)):
        return None
    if not explicit and SELECTION.match(body):
        return None

    if "купон" in lowered:
        stay = re.search(r"не реинвест|на сч[её]т|выплач|оставля|не покупа|не вкладыва|на карту|выводи", lowered)
        again = re.search(r"реинвест|докуп|покупа|вкладыва", lowered)
        if stay and (explicit or re.search(r"й(те)?(?![а-яё])|не реинвест", lowered)):
            return InstructionDraft("coupons", "Купоны оставлять на счёте", "Купоны", "оставлять на счёте",
                                    "Изменит профиль: купоны", raw="cash")
        if again and (explicit or re.search(r"реинвестируй|докупай|покупай|вкладывай", lowered)):
            return InstructionDraft("coupons", "Купоны реинвестировать", "Купоны", "реинвестировать",
                                    "Изменит профиль: купоны", raw="reinvest")

    if re.search(r"не (покупа|бери|брать|вкладыва|добавля|предлага)|исключи|убери|(?<![а-яё])без(?![а-яё])", lowered):
        for pattern, key in SECTOR_WORDS:
            if re.search(pattern, lowered):
                label = SECTOR_ISSUERS[key][0]
                return InstructionDraft("sector", f"Не покупать отрасль: {label.lower()}", "Не покупать", label.lower(),
                                        "Изменит профиль: отрасли", raw=label.lower())

    percent = _percent(lowered)
    if "офз" in lowered and not re.search(r"(?<![а-яё])(купи|докупи|продай)(?![а-яё])", lowered):
        if re.search(r"(?<![а-яё])без(?![а-яё])[^.,;]{0,12}офз|не (покупа|бери|брать|вкладыва|добавля|предлага)\w*[^.,;]{0,12}офз|"
                     r"(исключи|убери)\w*[^.,;]{0,12}офз", lowered):
            return InstructionDraft("gov_share", "Не покупать ОФЗ", "ОФЗ", "не покупать",
                                    "Изменит профиль: доля ОФЗ", raw="max:0")
        if percent and re.search(r"не больше|не более|максимум|до\s+\d", lowered):
            return InstructionDraft("gov_share", f"Держать долю ОФЗ не больше {percent:g}%", "Доля ОФЗ",
                                    f"не больше {percent:g}%", "Изменит профиль: доля ОФЗ", raw=f"max:{percent:g}")
    if "офз" in lowered and percent and not re.search(r"(?<![а-яё])(купи|докупи|продай)(?![а-яё])", lowered) and (
            explicit or re.search(r"держи|держать|пусть|не меньше|не менее|минимум|хотя бы", lowered)):
        return InstructionDraft("gov_share", f"Держать долю ОФЗ не меньше {percent:g}%", "Доля ОФЗ", f"не меньше {percent:g}%",
                                "Изменит профиль: доля ОФЗ", raw=f"{percent:g}")
    if percent and re.search(r"одн\w+ компани|одного эмитента|на (?:одного )?эмитента|на (?:одну )?компанию|одной бумаг|дол\w+ эмитент", lowered) and (
            explicit or re.search(r"не больше|не более|максимум|максимальн|ограничь|держи", lowered) or SET_VERB.search(lowered)):
        return InstructionDraft("issuer_limit", f"На одну компанию не больше {percent:g}%", "Одна компания", f"не больше {percent:g}%",
                                "Изменит профиль: лимит на компанию", raw=f"{percent:g}")

    amount, due = _amount(lowered), _due(lowered, today)
    if amount and due and (explicit or re.search(r"понадоб|нужн|потребу|вывед|забер|подготов", lowered)):
        return InstructionDraft("deadline", f"К {_day(due)} нужно {_money(amount)}", "Деньги к сроку", f"{_money(amount)} к {_day(due)}",
                                "Агент напомнит за две недели", due_date=due.isoformat(), amount_rub=amount)

    if not explicit:
        return None
    wording = body[:1].upper() + body[1:]
    return InstructionDraft("text", wording[:300], "Поручение", wording[:120], "Агент учтёт в ответах")


def reply_text(draft: InstructionDraft) -> str:
    """Ответ агента на поручение: как понял, что сейчас на счёте и что нужно нажать."""

    if draft.raw == "reminder" or draft.title == "Напоминание":
        parts = [f"Поставлю напоминание на {draft.value.replace(' — ', ': ', 1)}."]
    else:
        parts = [f"Понял поручение: {draft.text[:1].lower() + draft.text[1:]}."]
    if draft.now:
        parts.append(draft.now)
    parts.append("Нажмите «Сохранить» в карточке — до этого ничего не меняется.")
    return " ".join(parts)
