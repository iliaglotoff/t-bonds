"""Public end-of-day features and the frozen spread50 baseline/challenger."""
from collections import defaultdict
from functools import cache
from pathlib import Path
import json
import math
import statistics

ASSETS = Path(__file__).resolve().parent
MANIFEST = json.loads((ASSETS / "manifest.json").read_text())
COLUMNS = "TRADEDATE,DURATION,YIELDATWAP,NUMTRADES,VALUE,FACEUNIT,COUPON_DETAILS"
FIXED = "Фиксированный с известными купонами"


def usable(row):
    return ((row["DURATION"] or 0) > 0 and row["YIELDATWAP"] is not None
            and row["NUMTRADES"] >= 5 and (row["VALUE"] or 0) > 0)


def market_series(histories):
    from bisect import bisect_left
    curve = defaultdict(lambda: defaultdict(list))
    for ticker in MANIFEST["government"]:
        for row in histories[ticker]:
            day = row["TRADEDATE"]
            if usable(row) and day.weekday() < 5:
                curve[day][row["DURATION"]].append(row["YIELDATWAP"])
    days = sorted(d for d, buckets in curve.items() if sum(map(len, buckets.values())) >= 5)
    panel = {}
    for ticker in MANIFEST["issues"]:
        points = {}
        for row in histories[ticker]:
            day, duration = row["TRADEDATE"], row["DURATION"]
            if day not in days or not usable(row) or row["FACEUNIT"] != "RUB" or row["COUPON_DETAILS"] != FIXED:
                continue
            xs = sorted(curve[day])
            if not xs[0] <= duration <= xs[-1]:
                continue
            hi = bisect_left(xs, duration)
            upper = statistics.mean(curve[day][xs[hi]])
            rf = upper
            if xs[hi] != duration:
                lower = statistics.mean(curve[day][xs[hi-1]])
                rf = lower + (upper-lower)*(duration-xs[hi-1])/(xs[hi]-xs[hi-1])
            points[day] = dict(spread=(row["YIELDATWAP"]-rf)*100, duration=duration, riskfree=rf,
                               turnover=math.log1p(row["VALUE"]), trades=math.log1p(row["NUMTRADES"]))
        panel[ticker] = points
    return days, panel


def features(points, days, articles):
    if len(days) < 6 or any(d not in points for d in days[-6:]):
        return None
    window = [points[d] for d in days[-6:]]
    delta = [b["spread"]-a["spread"] for a,b in zip(window,window[1:])]
    scores = [a["ndi"] for a in articles]
    return dict(**window[-1], d1=delta[-1], d5=window[-1]["spread"]-window[0]["spread"],
                sd5=statistics.stdev(delta), rate_d5=window[-1]["riskfree"]-window[0]["riskfree"],
                news_count=len(scores), ndi=statistics.mean(scores) if scores else 0.0)


@cache
def classifier(key):
    from catboost import CatBoostClassifier
    model = CatBoostClassifier()
    model.load_model(str(ASSETS / (key + ".cbm")))
    return model


def score(cols):
    result = {}
    for key in ("market", "bond"):
        model = classifier(key)
        result[key] = float(model.predict_proba([[cols[k] for k in MANIFEST["features"][key]]],thread_count=1)[0,1])
    return result


def resolve(record, days, points):
    from datetime import date
    day = date.fromisoformat(record["session"])
    if day not in days:
        return
    i = days.index(day)
    future = days[i+1:i+6]
    if len(future) < 5:
        return
    if any(d not in points for d in future):
        record["outcome"] = "missing"
        return
    record["outcome"] = any(points[d]["spread"] - record["spread"] >= 50 for d in future)
    record["outcome_session"] = future[-1].isoformat()
