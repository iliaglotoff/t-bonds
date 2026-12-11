"""One closed Friday at a time. State is committed together with the resulting snapshot."""
from datetime import date, timedelta
from math import log, nan
from statistics import median

import numpy as np

LEVEL = 1075.617434449067
GROWTH = 138.2892912372455
MODEL_THRESHOLD = 0.02353904487169764
COOLDOWN_DAYS = 28


def last_closed_friday(today):
    # A Friday close becomes eligible on Saturday Moscow time.
    return today - timedelta(days=(today.weekday() - 5) % 7 + 1)


def panel(day, boards, catalog, selected):
    curve = {}
    for row in boards["TQOB"]:
        if (row["SHORTNAME"].startswith("ОФЗ 262") and row["NUMTRADES"] >= 5 and row["VALUE"] > 0
                and (row["DURATION"] or 0) > 0 and row["YIELDATWAP"] is not None):
            curve.setdefault(row["DURATION"], []).append(row["YIELDATWAP"])
    if len(curve) < 5:
        return {}
    durations = sorted(curve)
    yields = [sum(curve[d]) / len(curve[d]) for d in durations]
    owners = {sec: inn for inn, c in catalog.items() for sec in c["securities"]}
    options = {}
    for row in boards["TQCB"]:
        inn = owners.get(row["SECID"])
        duration = row["DURATION"] or 0
        if (inn and row["FACEUNIT"] == "RUB" and row["NUMTRADES"] >= 15 and row["VALUE"] > 0
                and duration > 90 and durations[0] <= duration <= durations[-1] and row["YIELDATWAP"] is not None
                and (not row["COUPON_DETAILS"] or "Фиксированный" in row["COUPON_DETAILS"])):
            options.setdefault(inn, {})[row["SECID"]] = row
    rows = {}
    for inn, issues in options.items():
        history = catalog[inn]["history"]
        grade = next(((d, g) for d, g in reversed(history) if d < day.isoformat()), None)
        if not grade or grade[1] is None or (day - date.fromisoformat(grade[0])).days > 550:
            continue
        sec = selected.get(inn)
        if sec not in issues:
            sec = max(issues, key=lambda s: (issues[s]["VALUE"], s))
        selected[inn] = sec
        row = issues[sec]
        duration = row["DURATION"]
        spread = float((row["YIELDATWAP"] - np.interp(duration, durations, yields)) * 100)
        rows[inn] = dict(isin=sec, grade=grade[1], duration=duration, spread=spread, eligible_issues=len(issues))
    return rows


def relative_growth(inn, weeks):
    first = weeks[0]
    def continuous(key):
        return key in first and all(key in w and w[key]["isin"] == first[key]["isin"] for w in weeks)
    if not continuous(inn):
        return None, False
    base = first[inn]
    peers = []
    for key, row in first.items():
        gap = abs(base["grade"] - row["grade"])
        distance = abs(log(base["duration"] / row["duration"]))
        if key != inn and gap <= 3 and distance <= log(3):
            peers.append((gap, distance, key))
    keys = [key for _, _, key in sorted(peers)[:3] if continuous(key)]
    if len(keys) < 2:
        return None, False
    excess = []
    for prev, curr in zip(weeks, weeks[1:]):
        own = curr[inn]["spread"] - prev[inn]["spread"]
        excess.append(own - median(curr[key]["spread"] - prev[key]["spread"] for key in keys))
    return sum(excess), sum(x > 0 for x in excess) >= 2 and excess[-1] > 0 and weeks[-1][inn]["spread"] > base["spread"]


def advance(day, rows, state, score):
    history = state["weeks"]
    prior = [history.get((day - timedelta(days=n)).isoformat(), {}) for n in (21, 14, 7)]
    watch = {}
    stamp = day.toordinal()
    for inn, row in rows.items():
        rel, persistent = relative_growth(inn, [*prior, rows])
        high = row["spread"] >= LEVEL
        growing = rel is not None and rel >= GROWTH and persistent
        issuer = state["issuers"].setdefault(inn, {})
        switched = issuer.get("isin", row["isin"]) != row["isin"]
        if switched:
            issuer.update(anchor=row["spread"], calm=0, rearmed=False)
        if issuer.get("previous") != stamp - 7:
            issuer["calm"] = 0
        issuer.update(previous=stamp, isin=row["isin"])
        if not (high or growing):
            issuer["calm"] = issuer.get("calm", 0) + 1 if rel is not None else 0
            if issuer["calm"] >= 2:
                issuer["rearmed"] = True
            continue
        issuer["calm"] = 0
        rule = stamp - issuer.get("rule", 0) >= COOLDOWN_DAYS and (
            "rule" not in issuer or (not switched and (
                issuer.get("rearmed") or row["spread"] - issuer["anchor"] >= GROWTH)))
        if rule:
            issuer.update(rule=stamp, anchor=row["spread"], rearmed=False)
        def change(week):
            p = week.get(inn)
            return row["spread"] - p["spread"] if p and p["isin"] == row["isin"] else nan
        value = score([row["spread"], rel if rel is not None else nan, row["duration"], row["grade"],
                       change(prior[-1]), change(prior[0]), row["eligible_issues"]])
        model = value >= MODEL_THRESHOLD and stamp - issuer.get("model", 0) >= COOLDOWN_DAYS
        if model:
            issuer["model"] = stamp
        trigger = (rule or model) and stamp - issuer.get("combined", 0) >= COOLDOWN_DAYS
        if trigger:
            issuer["combined"] = stamp
        watch[inn] = dict(spread=row["spread"], relative=rel, isin=row["isin"], high=high, growing=growing,
                          score=value, rule=bool(rule), model=bool(model), notify=bool(trigger))
    history[day.isoformat()] = rows
    state["weeks"] = {d: w for d, w in history.items() if (day - date.fromisoformat(d)).days < 21}
    state.update(date=day.isoformat(), watch=watch)
    return watch
