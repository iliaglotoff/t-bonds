"""Рейтинг и отрасль облигаций на счёте — для аналитики структуры портфеля.

Обзор счёта должен открываться быстро, а репозиторий рейтингов отвечает до двадцати секунд. Поэтому
обзор ждёт рейтинги недолго: что успело прийти или уже лежит в памяти — отдаём, остальное доищется
в фоне и попадёт в следующий ответ. Рейтинг не выдумываем: не нашли — None.
"""

from __future__ import annotations

import asyncio
from typing import Any

RATING_BUDGET = 4.0      # сколько секунд обзор счёта готов ждать рейтинги
GOV_ISSUER = "ОФЗ"
GOV_SECTOR = "Государство"

_background: set[asyncio.Task] = set()  # поиски, которые не уложились в бюджет: держим ссылку, пока не закончатся


def sector_label(bond_name: str, issuer: str) -> str | None:
    """Отрасль выпуска словами, как в анкете: «Транспорт». None — отрасль не определена."""

    from .portfolio_builder import SECTOR_ISSUERS, bond_sector

    if issuer == GOV_ISSUER:
        return GOV_SECTOR
    key = bond_sector(bond_name)
    return SECTOR_ISSUERS[key][0] if key else None


async def rating_grades(knowledge: Any, bonds: list[tuple[str, str]], budget: float = RATING_BUDGET) -> dict[str, str]:
    """Рейтинги выпусков: {название выпуска: «AA+»}. bonds — пары (название выпуска, эмитент).

    У ОФЗ рейтинга в репозитории нет — их в ответе не будет. Выпуск, рейтинг которого не успел
    найтись за budget секунд, тоже пропускаем; поиск продолжается и пополняет память процесса.
    """

    from .bond_research import _rating_grade
    from .monitor import cached_issuer_ratings, held_rating, issuer_ratings

    issuers = list(dict.fromkeys(issuer for _, issuer in bonds if issuer and issuer != GOV_ISSUER))
    found: dict[str, list[dict[str, Any]]] = {}
    tasks: dict[asyncio.Task, str] = {}
    for issuer in issuers:
        cached = cached_issuer_ratings(issuer)
        if cached is not None:
            found[issuer] = cached
        else:
            tasks[asyncio.create_task(issuer_ratings(knowledge, issuer))] = issuer
    if tasks:
        done, pending = await asyncio.wait(tasks, timeout=budget)
        for task in done:
            if not task.cancelled() and task.exception() is None and task.result() is not None:
                found[tasks[task]] = task.result()
        for task in pending:
            _background.add(task)
            task.add_done_callback(_finished)
    grades: dict[str, str] = {}
    for name, issuer in bonds:
        best = held_rating(found[issuer], name) if found.get(issuer) else None
        grade = _rating_grade(str(best.get("rating", ""))) if best else ""
        if grade:
            grades[name] = grade
    return grades


def _finished(task: asyncio.Task) -> None:
    _background.discard(task)
    if not task.cancelled():
        task.exception()  # забираем ошибку, чтобы цикл событий не ругался на непрочитанную
