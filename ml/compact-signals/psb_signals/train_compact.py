"""Fit the shared model and priority weights against the earlier synthetic splits."""

import argparse
import csv
import json
from pathlib import Path

import joblib
import numpy as np
from lightgbm import LGBMClassifier
from sklearn.ensemble import RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from .catalog import FAMILIES, FAMILY_NAMES, read_catalog
from .compact import (fit_category_models, forecast_panel, precision_and_f1, relation_matrix, route_outputs,
                      route_trigger_mask, shared_features, trigger_scale)
from .fusion import EDGES
from .panel import FIELDS, SECTORS, SPLITS, Outcomes, Panel, feature_context


SEED = 98431


def load_panel(legacy, triggers):
    return load_panel_files(legacy / "data" / "point_in_time_inputs.npz", legacy / "data" / "future_outcomes.npz", triggers)


def load_panel_files(input_file, outcome_file, triggers):
    with np.load(input_file, allow_pickle=False) as inputs:
        if (list(inputs["trigger_ids"]) != [t.id for t in triggers] or list(inputs["feature_names"]) != list(FIELDS)
                or list(inputs["sector_names"]) != list(SECTORS) or list(inputs["split_names"]) != list(SPLITS)):
            raise ValueError("The previous panels and compact catalog use different schemas")
        panel = Panel(**{name: inputs[name] for name in Panel.__annotations__})
    with np.load(outcome_file, allow_pickle=False) as future:
        if not np.array_equal(panel.company, future["company"]) or not np.array_equal(panel.cutoff, future["cutoff"]):
            raise ValueError("The input and target panels are unaligned")
        outcomes = Outcomes(future["trigger_day"], future["financing_need_day"], future["adverse_event_day"])
    return panel, outcomes


def write_rows(path, rows):
    rows = list(rows)
    with path.open("w", encoding="utf-8-sig", newline="") as file:
        fields = list(dict.fromkeys(key for row in rows for key in row))
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def read_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


def macro(records):
    fields = ("ap", "precision_at_5pct", "f1_at_5pct")
    return {field: float(np.mean([float(r[field]) for r in records])) for field in fields}


def trigger_results(days, forecasts, triggers, phase):
    return [dict(trigger_id=t.id, family=t.family, phase=phase,
                 **precision_and_f1(days[:, i] > 0, forecasts[:, i], days[:, i])) for i, t in enumerate(triggers)]


def archived_test_scores(panel, triggers, available, priorities):
    visible = {
        route: available[:, route_trigger_mask(triggers, route)].any(axis=1)
        for route in priorities
    }
    for i in np.flatnonzero(panel.split == SPLITS.index("test")):
        yield {
            "company_id": str(panel.company[i]),
            "provenance": "synthetic",
            **{
                f"{route}_score_1_100": int(result["score"][i]) if visible[route][i] else None
                for route, result in priorities.items()
            },
        }


def shared_tournament(panel, cache, triggers, outcomes):
    rng = np.random.default_rng(SEED)
    training = np.flatnonzero(panel.split == 0)
    x, y = [], []
    for i, trigger in enumerate(triggers):
        sample = np.sort(rng.choice(training, min(len(training), 3200), replace=False))
        x.append(shared_features(panel, cache, i, trigger, sample))
        y.append(outcomes.triggers[sample, i] > 0)
    x, y = np.concatenate(x), np.concatenate(y)
    candidates = {
        "rule": None,
        "shared_logistic": make_pipeline(SimpleImputer(strategy="median", add_indicator=True), StandardScaler(),
                                         LogisticRegression(C=.25, max_iter=160, random_state=SEED)),
        "shared_lightgbm": LGBMClassifier(n_estimators=140, max_depth=5, num_leaves=18, learning_rate=.065,
                                          min_child_samples=180, reg_lambda=4, max_bin=63, n_jobs=4,
                                          verbosity=-1, deterministic=True, force_col_wise=True, random_state=SEED),
        "shared_random_forest": RandomForestClassifier(n_estimators=56, max_depth=8, min_samples_leaf=85,
                                                       max_samples=.45, n_jobs=4, random_state=SEED),
    }
    valid = panel.split == 1
    records = []
    for name, estimator in candidates.items():
        if estimator is not None:
            print(f"Fitting {name} on {len(y):,} company/trigger rows", flush=True)
            estimator.fit(x, y)
        predicted = forecast_panel(estimator, panel, cache, triggers, valid)
        stats = macro(trigger_results(outcomes.triggers[valid], predicted, triggers, "select"))
        records.append(dict(model=name, **stats))
        print(f"{name}: Precision@5%={stats['precision_at_5pct']:.5f}, F1@5%={stats['f1_at_5pct']:.5f}", flush=True)
    best = max(records, key=lambda row: (row["precision_at_5pct"], row["f1_at_5pct"]))
    return best["model"], candidates[best["model"]], records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--previous", required=True, type=Path, help="Unpacked PSB_early_signals")
    parser.add_argument("--out", default=Path("."), type=Path, help="Compact package with data/trigger_catalog.csv")
    args = parser.parse_args()
    legacy, folder = args.previous, args.out
    (folder / "models").mkdir(exist_ok=True)
    results = folder / "results"
    results.mkdir(exist_ok=True)
    triggers = read_catalog(folder / "data" / "trigger_catalog.csv")
    panel, outcomes = load_panel(legacy, triggers)
    cache = feature_context(panel)
    name, estimator, selection = shared_tournament(panel, cache, triggers, outcomes)
    write_rows(results / "forecast_candidates.csv", selection)
    print(f"Winner: {name}; scoring {len(panel.company):,} companies", flush=True)
    future = forecast_panel(estimator, panel, cache, triggers)
    calibration = panel.split == 2
    quantiles = np.linspace(0, 1, 199)
    references = {
        category: np.quantile(future[calibration][:, [t.family == category for t in triggers]], quantiles)
        for category in FAMILIES
    }
    _, _, _, strength, confirmed, available = trigger_scale(
        panel, triggers, future, references, np.ones(len(triggers), dtype=bool)
    )
    relations = relation_matrix(panel)
    engines, scoring_candidates = fit_category_models(panel, triggers, strength, confirmed, relations, outcomes)
    write_rows(results / "priority_candidates.csv", scoring_candidates)
    text = joblib.load(legacy / "models" / "pipeline.joblib")["text"]
    joblib.dump({"version": 1, "forecast": estimator, "forecast_name": name, "text": text,
                 "routes": engines, "references": references, "base_ids": tuple(t.id for t in triggers)},
                folder / "models" / "compact.joblib", compress=3)
    scores = route_outputs(panel, triggers, strength, confirmed, relations, engines)
    write_rows(results / "test_company_scores.csv", archived_test_scores(panel, triggers, available, scores))
    route_rows = []
    for route, days in (("opportunity", outcomes.need_day), ("risk", outcomes.adverse_day)):
        for split in (4, 5, 6):
            group = panel.split == split
            route_rows.append(dict(architecture="compact", route=route, test_set=SPLITS[split],
                                   provenance="synthetic", **precision_and_f1(days[group] > 0,
                                   scores[route]["synthetic_probability"][group], days[group])))
    for row in read_rows(legacy / "results" / "route_metrics.csv"):
        if row.pop("variant") != "selected":
            continue
        route_rows.append(dict(architecture="previous", **row,
                               f1_at_5pct=2 * int(row["positive_in_budget"]) / (int(row["budget_n"]) + int(row["positive"]))))
    write_rows(results / "priority_comparison.csv", route_rows)
    trigger_rows = []
    for split in (5, 6):
        group = panel.split == split
        trigger_rows.extend(trigger_results(outcomes.triggers[group], future[group], triggers, SPLITS[split]))
    write_rows(results / "per_trigger_metrics.csv", trigger_rows)
    previous_triggers = read_rows(legacy / "results" / "trigger_metrics.csv")
    for row in previous_triggers:
        row["f1_at_5pct"] = 2 * int(row["positive_in_budget"]) / (int(row["budget_n"]) + int(row["positive"]))
    comparison = []
    for split in ("test", "stress"):
        for architecture, key, rows in (("compact", "phase", trigger_rows), ("previous", "test_set", previous_triggers)):
            comparison.append(dict(architecture=architecture, phase=split,
                                   **macro([row for row in rows if row[key] == split])))
    write_rows(results / "forecast_comparison.csv", comparison)
    write_rows(results / "category_weights.csv", (
        dict(route=route, family=family, category=FAMILY_NAMES[family], coefficient=float(weight),
             aggregation=config["aggregation"])
        for route, config in engines.items() for family, weight in zip(FAMILIES, config["model"].coefficients)
    ))
    write_rows(results / "dependency_weights.csv", (
        dict(id=edge.id, route=edge.route, leading_family=edge.leading_family, dependent_family=edge.dependent_family,
             max_lag_days=edge.max_lag, coefficient=float(engines[edge.route]["model"].edge_coefficients[i]))
        for i, edge in enumerate(EDGES)
    ))
    counts = dict(news_text_classifier=1, shared_event_forecast=int(estimator is not None), financing_ranker=1, risk_ranker=1)
    manifest = dict(active_models=counts, model_count=sum(counts.values()), forecast_model=name, seed=SEED,
                    base_triggers=len(triggers), company_count=len(panel.company), family_count=len(FAMILIES),
                    dependency_count=len(EDGES),
                    priority_aggregation={route: config["aggregation"] for route, config in engines.items()},
                    provenance="synthetic")
    (results / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    for row in route_rows[:6]:
        print(f"{row['route']}/{row['test_set']}: {row['positive_in_budget']}/{row['budget_n']} confirmed targets, "
              f"F1={row['f1_at_5pct']:.4f}, AP={row['ap']:.4f}", flush=True)


if __name__ == "__main__":
    main()
