"""Рейтинг и отрасль позиций для аналитики структуры портфеля."""

import asyncio
import json

from bond_agent import monitor, position_traits
from bond_agent.position_traits import rating_grades, sector_label


class Knowledge:
    """Репозиторий рейтингов: отвечает по эмитенту, по одному из них — с задержкой."""

    def __init__(self, slow=()):
        self.asked, self.slow = [], set(slow)

    async def call(self, name, args):
        assert name == "lookup_credit_ratings"
        issuer = args["query"]
        self.asked.append(issuer)
        if issuer in self.slow:
            await asyncio.sleep(0.2)
        grades = {"ПГК": "ruAA", "ХК Новотранс": "A+(RU)"}
        matches = [{"object_name": "", "subject_name": issuer, "agency": "Эксперт РА", "rating": grades[issuer],
                    "date": "2026-10-01"}] if issuer in grades else []
        return json.dumps({"matches": matches})


def test_sector_is_a_label_from_the_questionnaire_and_ofz_is_the_state():
    assert sector_label("ХК Новотранс 002Р-01", "ХК Новотранс") == "Транспорт"
    assert sector_label("ОФЗ 26238", "ОФЗ") == "Государство"
    assert sector_label("Неведомая компания 001Р-01", "Неведомая компания") is None


def test_ratings_come_from_the_repository_and_are_never_invented(monkeypatch):
    monkeypatch.setattr(monitor, "_rating_cache", {})
    knowledge = Knowledge()
    bonds = [("ПГК 003Р-01", "ПГК"), ("ХК Новотранс 002Р-01", "ХК Новотранс"), ("ОФЗ 26238", "ОФЗ"),
             ("Неведомая компания 001Р-01", "Неведомая компания")]
    grades = asyncio.run(rating_grades(knowledge, bonds))
    assert grades == {"ПГК 003Р-01": "AA", "ХК Новотранс 002Р-01": "A+"}   # без рейтинга и ОФЗ — не в ответе
    assert "ОФЗ" not in knowledge.asked
    asyncio.run(rating_grades(knowledge, bonds))
    assert knowledge.asked.count("ПГК") == 1                               # второй раз — из памяти процесса


def test_slow_repository_does_not_hold_the_overview_and_fills_the_cache_later(monkeypatch):
    monkeypatch.setattr(monitor, "_rating_cache", {})
    knowledge = Knowledge(slow={"ПГК"})
    bonds = [("ПГК 003Р-01", "ПГК"), ("ХК Новотранс 002Р-01", "ХК Новотранс")]

    async def scenario():
        first = await rating_grades(knowledge, bonds, budget=0.05)
        await asyncio.sleep(0.3)                                           # поиск доделывается в фоне
        return first, await rating_grades(knowledge, bonds, budget=0.05)

    first, second = asyncio.run(scenario())
    assert first == {"ХК Новотранс 002Р-01": "A+"}
    assert second == {"ПГК 003Р-01": "AA", "ХК Новотранс 002Р-01": "A+"}
    assert not position_traits._background
