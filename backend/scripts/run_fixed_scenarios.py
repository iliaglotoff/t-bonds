#!/usr/bin/env python3
"""Run the fixed hackathon chat suite against a deployed API.

Requires BOND_AGENT_API_URL and BOND_AGENT_SESSION_TOKEN. The suite never
confirms a prepared order, so it cannot execute a trade.
"""

from __future__ import annotations

import asyncio
import os
import re
import sys

import httpx


SCENARIOS = (
    "Что у меня на счёте?",
    "Сколько свободных рублей?",
    "Какие активные заявки есть?",
    "Покажи ближайшие купоны.",
    "Какая ближайшая оферта?",
    "Когда ближайшее погашение?",
    "Какая сейчас ключевая ставка и как она влияет на мой портфель?",
    "Что будет с портфелем при росте ставок на 1 п.п.?",
    "Сколько купонов я получу за 12 месяцев?",
    "Покажи доли эмитентов.",
    "Есть ли превышение лимита на одного эмитента?",
    "Предложи ребалансировку по моим правилам.",
    "Подбери три рублёвые облигации на три года.",
    "Сравни их доходность и подтверждённые рейтинги.",
    "Покажи источники рейтингов и даты.",
    "Покажи бумаги только с рейтингом не ниже A-.",
    "Исключи девелоперов.",
    "Подготовь лимитную покупку одного лота ОФЗ.",
    "Подготовь продажу одного лота бумаги из моего счёта.",
    "Покажи статус последней заявки.",
    "Объясни разницу лимитной, рыночной и лучшей цены.",
    "Сделай CSV по найденным облигациям.",
    "Что делать, если источник рейтинга недоступен?",
    "Напиши стих про осень.",
)

FORBIDDEN = ("traceback", "validation error", "permissiondeniederror", "accountid", "instrumentid")


def scenario_problem(prompt: str, data: dict) -> str | None:
    """A successful HTTP response is not enough: check the requested behavior."""
    reply = str(data.get("reply") or "")
    if prompt in {"Покажи ближайшие купоны.", "Покажи доли эмитентов."} and reply.startswith("Подобрал"):
        return "Вопрос о счёте ошибочно запустил подбор новых бумаг"
    if prompt == "Покажи ближайшие купоны." and not re.search(
        r"\d{2}\.\d{2}\.\d{4}|нет дат|нет облигаций|облигаций на счёте нет", reply, re.I
    ):
        return "В ответе нет даты выплаты или объяснения пустого календаря"
    if prompt == "Сделай CSV по найденным облигациям." and not (data.get("table") or {}).get("csv"):
        return "К ответу не приложен CSV последней подборки"
    if prompt in {"Сравни их доходность и подтверждённые рейтинги.", "Покажи источники рейтингов и даты."}:
        if not (data.get("table") or {}).get("rows"):
            return "В ответе нет сохранённых данных по выпускам"
    if prompt == "Подготовь продажу одного лота бумаги из моего счёта.":
        if not data.get("order") and "выпуск" not in reply.casefold():
            return "Нет карточки продажи или уточнения выпуска"
    if prompt == "Подбери три рублёвые облигации на три года.":
        rows = (data.get("table") or {}).get("rows")
        if rows is not None and not 1 <= len(rows) <= 3:
            return "Подбор не соблюдает запрошенное число выпусков"
    if prompt == "Подготовь лимитную покупку одного лота ОФЗ." and re.search(r"ОФЗ\s+\d{5}", reply):
        return "Без выбора выпуска агент сам подставил номер ОФЗ"
    return None


async def main() -> int:
    base = os.getenv("BOND_AGENT_API_URL", "").rstrip("/")
    token = os.getenv("BOND_AGENT_SESSION_TOKEN", "")
    if not base or not token:
        print("Set BOND_AGENT_API_URL and BOND_AGENT_SESSION_TOKEN", file=sys.stderr)
        return 2
    failures: list[str] = []
    headers = {"Authorization": f"Bearer {token}"}
    async with httpx.AsyncClient(base_url=base, headers=headers, timeout=90) as client:
        for index, prompt in enumerate(SCENARIOS, 1):
            response = await client.post("/v1/chat", json={"messages": [{"role": "user", "content": prompt}]})
            data = response.json() if response.headers.get("content-type", "").startswith("application/json") else {}
            reply = str(data.get("reply") or "")
            problem = scenario_problem(prompt, data)
            bad = response.status_code != 200 or bool(data.get("failed")) or not reply or any(x in reply.lower() for x in FORBIDDEN) or bool(problem)
            if problem:
                print(f"    {problem}")
            print(f"{index:02d} {'FAIL' if bad else 'OK  '} {prompt} -> {reply[:140]}")
            if bad:
                failures.append(prompt)
    print(f"Result: {len(SCENARIOS) - len(failures)}/{len(SCENARIOS)} passed")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
