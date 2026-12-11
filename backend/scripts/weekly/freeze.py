"""Reproduce the deployed market model and checkpoint from the frozen research directory."""
import csv
from datetime import date
import gzip
from math import exp
import json
from pathlib import Path
import sys

import pandas as pd
from catboost import CatBoostClassifier

from bond_agent.weekly.signals import advance, panel, MODEL_THRESHOLD

outputs = Path(sys.argv[1]).resolve()
target = Path(__file__).resolve().parents[2] / "bond_agent/weekly"
source = outputs / "watchlist-models"
cfg = json.loads((source / "protocol.json").read_text())
prior = pd.read_csv(source / "frozen/prior.csv.gz")
train = prior[prior.date.between("2022-01-01", cfg["initial_fit_signal_end"]) & prior.label.notna()]
model = CatBoostClassifier(**cfg["catboost"])
features = cfg["features_market"]
model.fit(train[features], train.label)
validation = prior[prior.date.between(*cfg["calibration"]) & (prior.high | prior.growing)]
assert abs(pd.Series(model.predict_proba(validation[features])[:, 1]).quantile(.8) - MODEL_THRESHOLD) < 1e-10
model.save_model(str(target / "model.py"), format="python")
from bond_agent.weekly.model import apply_catboost_model

def score(values):
    return 1.0 / (1.0 + exp(-apply_catboost_model(values)))

research = outputs / "weekly-credit-radar"
sys.path.insert(0, str(research))
import experiment
histories, universe = experiment.records()
catalog = {inn: dict(name=c["name"], securities=sorted(c["securities"]), agency_id=c["agency_id"], release=c["release"],
                     history=[[str(d.date()), v] for d, (v, _) in histories[inn].items()])
           for inn, c in universe.items()}
state = dict(weeks={}, issuers={}, selected={})
sent = set()
for path in sorted((research / "input/market").glob("*-TQCB.json.gz")):
    day = date.fromisoformat(path.name[:10])
    boards = {}
    for board in ("TQOB", "TQCB"):
        with gzip.open(str(path).replace("TQCB", board), "rt") as f:
            boards[board] = json.load(f)
    rows = panel(day, boards, catalog, state["selected"])
    if str(day) < "2025-01-03":
        state["weeks"][str(day)] = rows
        continue
    for inn, hit in advance(day, rows, state, score).items():
        if hit["notify"]:
            sent.add((str(day), inn))
with (outputs / "combined-credit-signals/signals.csv").open() as f:
    reference = {(row["date"], row["inn"]) for row in csv.DictReader(f) if row["sent_28"] == "True"}
assert sent == reference, (len(sent), len(reference), sorted(sent ^ reference)[:10])
for name, contents in [("catalog", catalog), ("seed", state)]:
    (target / (name + ".json")).write_text(json.dumps(contents, ensure_ascii=False, separators=(",", ":")))
print(f"Verified {len(sent)} issuer/date notifications, checkpoint {state['date']}.")
