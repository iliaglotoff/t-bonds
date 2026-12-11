"""Public closed-week observations. No account data is sent to market data providers."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
import json
from math import exp
from pathlib import Path
import ssl
import re
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import httpx

from .model import apply_catboost_model
from .signals import advance, last_closed_friday, panel

HERE = Path(__file__).parent
ISS = "https://iss.moex.com/iss"
COLUMNS = "SECID,SHORTNAME,NUMTRADES,VALUE,DURATION,YIELDATWAP,FACEUNIT,COUPON_DETAILS"
SCALE = "AAA AA+ AA AA- A+ A A- BBB+ BBB BBB- BB+ BB BB- B+ B B- CCC CC C RD D".split()


def save(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")))
    tmp.replace(path)


def board(client, day, code):
    rows = []
    url = f"{ISS}/history/engines/stock/markets/bonds/boards/{code}/securities.json"
    while True:
        response = client.get(url, params={"date": str(day), "start": len(rows), "iss.meta": "off",
                                          "history.columns": COLUMNS})
        response.raise_for_status()
        data = response.json()
        page = data["history"]
        rows.extend(dict(zip(page["columns"], r, strict=True)) for r in page["data"])
        if len(rows) == data["history.cursor"]["data"][0][1]:
            return rows
        if not page["data"] or len(rows) >= 30000:
            raise ValueError(f"Incomplete MOEX board {code} {day}")


def issuer_metadata(client, inn, company):
    from bs4 import BeautifulSoup
    url = f"https://raexpert.ru/database/companies/{company['agency_id']}/"
    def profile(link):
        response = client.get(link)
        if response.status_code == 404:
            return None
        response.raise_for_status()
        soup = BeautifulSoup(response.content, "html.parser")
        if inn in soup.get_text(" ", strip=True) and soup.select_one(".b-actions__rates"):
            return soup
        return None

    soup = profile(url)
    if soup is None:
        release_url = company["release"]
        if urlsplit(release_url).hostname != "raexpert.ru":
            raise ValueError("Unknown grade source")
        release = client.get(release_url)
        release.raise_for_status()
        doc = BeautifulSoup(release.content, "html.parser")
        for a in doc.select('a[href*="/database/companies/"]'):
            path = urlsplit(a["href"]).path
            if re.fullmatch(r"/database/companies/[\w.-]+/?", path) and path.rstrip("/") != urlsplit(url).path.rstrip("/"):
                soup = profile("https://raexpert.ru" + path)
                if soup:
                    break
        if soup is None:
            raise ValueError("Issuer identity unavailable")
    grades = {}
    for box in soup.select(".b-actions__rates"):
        if not box.select_one('.b-actions__subtitle a[href="/ratings/credits/"], .b-actions__subtitle a[href="/ratings/credits_holding/"]'):
            continue
        for tr in box.select("table tr"):
            cells = tr.select("td")
            if not cells:
                continue
            value, link = cells[0].select_one("span span"), cells[-1].select_one("a[href]")
            if not value or not link:
                continue
            stamp = datetime.strptime(link.get_text(strip=True), "%d.%m.%Y").date().isoformat()
            grade = value.get_text(strip=True).translate(str.maketrans("АВСавс−–","ABCabc--"))
            if grade.lower().startswith("ru") and grade[2:].upper() in SCALE:
                grades[stamp] = SCALE.index(grade[2:].upper())
            elif "отозван" in value.get_text(strip=True).lower():
                grades.setdefault(stamp, None)
    if not grades:
        raise ValueError("Issuer grade history unavailable")
    issues = set()
    for start in range(0, 30000, 100):
        result = client.get(f"{ISS}/securities.json", params={"q": inn, "limit": 100, "start": start, "iss.meta": "off"})
        result.raise_for_status()
        page = result.json()["securities"]
        for values in page["data"]:
            r = dict(zip(page["columns"], values, strict=True))
            if str(r["emitent_inn"]) == inn and r["group"] == "stock_bonds" and r["isin"] == r["secid"]:
                issues.add(r["isin"])
        if len(page["data"]) < 100:
            return dict(company, securities=sorted(issues), history=sorted(grades.items()))
    raise ValueError("Incomplete issue directory")


def refresh_catalog(client, baseline):
    def fetch(item):
        inn, company = item
        try:
            return inn, issuer_metadata(client, inn, company)
        except (ValueError, KeyError, httpx.HTTPError):
            return inn, None
    with ThreadPoolExecutor(max_workers=3) as pool:
        catalog = {inn: c for inn, c in pool.map(fetch, baseline.items()) if c}
    if len(catalog) < len(baseline) * .8:
        raise RuntimeError("Issuer directory incomplete")
    return catalog


def refresh(folder, today):
    folder.mkdir(parents=True, exist_ok=True)
    file = folder / "observations.json"
    state = json.loads((file if file.exists() else HERE / "seed.json").read_text())
    target = last_closed_friday(today)
    if date.fromisoformat(state["date"]) >= target:
        return state
    catalog = json.loads((HERE / "catalog.json").read_text())
    context = ssl.create_default_context()
    for cert in (HERE.parents[1] / "certs").glob("*"):
        context.load_verify_locations(cafile=str(cert))
    with httpx.Client(verify=context, timeout=30, follow_redirects=True) as client:
        if target > date(2026, 11, 30):
            catalog = refresh_catalog(client, catalog)
        day = date.fromisoformat(state["date"]) + timedelta(days=7)
        while day <= target:
            boards = {b: board(client, day, b) for b in ("TQOB", "TQCB")}
            rows = panel(day, boards, catalog, state["selected"])
            if not rows and (boards["TQOB"] or boards["TQCB"]):
                raise ValueError("Incomplete market cross section")
            advance(day, rows, state, lambda x: 1 / (1 + exp(-apply_catboost_model(x))))
            state["directory"] = {inn: {"name": catalog[inn]["name"], "securities": catalog[inn]["securities"]}
                                  for inn in state["watch"]}
            save(file, state)
            day += timedelta(days=7)
    return state


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    state = refresh(args.folder, datetime.now(ZoneInfo("Europe/Moscow")).date())
    print(state["date"], len(state["watch"]), sum(r["notify"] for r in state["watch"].values()))
