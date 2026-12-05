
"""Offline comparison on identical temporal windows. Predictions never feed live signals."""
import argparse
import csv
from datetime import date
import json
from pathlib import Path
import random

import numpy as np
from sklearn.metrics import average_precision_score, f1_score

FEATURES = ("debt", "debt_delta", "income", "expense", "headcount")
TARGETS = ("debt_appeared", "debt_grew", "financial_deterioration")

def synthetic_example():
    randomizer = random.Random(2401)
    periods = ["2025-03-31", "2025-06-30", "2025-09-30", "2025-12-31", "2026-03-31", "2026-06-30"]
    rows = []
    for period, next_period in zip(periods, periods[1:]):
        for index in range(90):
            debt = randomizer.choice([0, 0, 0, 3200, 22000, 80_000])
            income = randomizer.randint(700_000, 5_000_000)
            expense = randomizer.randint(1_000_000, 4_000_000)
            change = randomizer.choice([None, -2000, 3000, 50_000])
            risk = randomizer.random()
            rows.append(dict(
                observed_on=period, label_known_on=next_period, debt=debt, debt_delta=change,
                income=income, expense=expense, headcount=randomizer.randint(5, 100),
                debt_appeared=int(debt == 0 and risk < (.6 if expense > income else .2)),
                debt_grew=int(debt > 0 and risk < (.7 if (change or 0) > 0 else .25)),
                financial_deterioration=int(risk < (.7 if expense > income else .18)),
            ))
    return rows

def evaluate(rows, synthetic=False):
    from catboost import CatBoostClassifier
    from lightgbm import LGBMClassifier

    dates = sorted({date.fromisoformat(row["observed_on"]) for row in rows})
    if len(dates) < 3:
        raise ValueError("Нужно минимум три периода наблюдения и известные исходы.")
    cutoff = dates[-1]
    train = [r for r in rows if date.fromisoformat(r["observed_on"]) < cutoff
             and r.get("label_known_on") and date.fromisoformat(r["label_known_on"]) <= cutoff]
    test = [r for r in rows if date.fromisoformat(r["observed_on"]) == cutoff
            and r.get("label_known_on") and date.fromisoformat(r["label_known_on"]) > cutoff]

    def examples(group, target):
        rows = [r for r in group if r.get(target) in (0, 1, "0", "1")]
        x = np.asarray([[float(r[k]) if r.get(k) not in (None, "") else np.nan for k in FEATURES] for r in rows])
        return x, np.asarray([int(r[target]) for r in rows])

    report = {"data": "synthetic_demo" if synthetic else "provided_history", "holdout_period": str(cutoff),
              "targets": {}}
    for name in TARGETS:
        x_train, y_train = examples(train, name)
        x_test, y_test = examples(test, name)
        if len(set(y_train)) < 2 or len(set(y_test)) < 2:
            report["targets"][name] = {"status": "insufficient_labels"}
            continue
        estimators = {
            "CatBoost": CatBoostClassifier(iterations=55, depth=4, verbose=False, random_seed=42,
                                           allow_writing_files=False, thread_count=2),
            "LightGBM": LGBMClassifier(n_estimators=55, max_depth=4, verbosity=-1, random_state=42, n_jobs=2),
        }
        scores = {}
        for label, classifier in estimators.items():
            classifier.fit(x_train, y_train)
            values = classifier.predict_proba(x_test)[:, 1]
            scores[label] = {"average_precision": round(average_precision_score(y_test, values), 4),
                             "f1": round(f1_score(y_test, values >= .5), 4)}
        report["targets"][name] = {"train": len(y_train), "test": len(y_test),
                                   "positive_test": int(y_test.sum()), "scores": scores}
    return report

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--history", type=Path)
    source.add_argument("--demo-synthetic", action="store_true")
    args = parser.parse_args()
    if args.demo_synthetic:
        data = synthetic_example()
    else:
        with args.history.open(encoding="utf-8-sig", newline="") as stream:
            data = list(csv.DictReader(stream))
    print(json.dumps(evaluate(data, args.demo_synthetic), ensure_ascii=False, indent=2))

if __name__ == "__main__":
    main()
