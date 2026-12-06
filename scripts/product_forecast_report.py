"""Reproduce the PSB Radar forecast benchmark and chart-ready exports."""

import argparse
from collections import Counter
import csv
from datetime import date
from pathlib import Path
import json
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

import numpy as np

from backend.app.services.ingestion import add_seeds
from backend.app.services.portfolio import archive_portfolio, pilot_portfolio
from backend.app.ml.product_recommender import product_recommender
from backend.app.services.product_signals import ARCHIVE_PRODUCTS
from backend.app.repositories.store import Store


ROOT = Path(__file__).resolve().parents[1]
BUDGETS = (.01, .025, .05, .10, .20)
HOLDOUT = ("test", "stress")


def write_rows(path, rows):
    rows = iter(rows)
    first = next(rows)
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=tuple(first))
        writer.writeheader()
        writer.writerow(first)
        writer.writerows(rows)


def evaluate_splits(panel, triggers, days, scores, cutoffs, split_names):
    from psb_signals.modeling import evaluate

    metrics, curves = [], []
    for phase in HOLDOUT:
        mask = panel.split == split_names.index(phase)
        for model, matrix in scores.items():
            for index, trigger in enumerate(triggers):
                prediction = matrix[mask, index]
                truth = days[mask, index] > 0
                result = evaluate(truth, prediction, days[mask, index])
                true = result["positive_in_budget"]
                result.update(
                    fp=result["budget_n"] - true, fn=result["positive"] - true,
                    f1_at_5pct=2 * true / (result["budget_n"] + result["positive"]),
                )
                metrics.append({
                    "split": phase, "provenance": "synthetic", "model": model, "trigger_id": trigger.id,
                    "trigger": trigger.name, "family": trigger.family, "route": trigger.route,
                    "horizon_days": trigger.horizon_days, **result,
                })
                order = np.argsort(-prediction, kind="stable")
                for budget in BUDGETS:
                    k = max(1, int(np.ceil(budget * len(truth))))
                    caught = int(truth[order[:k]].sum())
                    curves.append((phase, model, trigger.id, budget, k, caught, result["positive"]))
                if model == "compact":
                    eligible = panel.coverage[mask, index] & ~(
                        (panel.age[mask, index] >= 0) & (panel.age[mask, index] <= 90)
                    )
                    selected = eligible & (prediction >= cutoffs[trigger.id])
                    result = metrics[-1]
                    n_selected, hits = int(selected.sum()), int((truth & selected).sum())
                    result.update(
                        forecast_threshold=cutoffs[trigger.id], threshold_n=n_selected, threshold_tp=hits,
                        threshold_precision=hits / n_selected if n_selected else None,
                        threshold_recall=hits / result["positive"] if result["positive"] else None,
                        threshold_f1=2 * hits / (n_selected + result["positive"]) if n_selected + result["positive"] else None,
                    )
                else:
                    metrics[-1].update(dict.fromkeys(
                        ("forecast_threshold", "threshold_n", "threshold_tp", "threshold_precision",
                         "threshold_recall", "threshold_f1")
                    ))

    summary, budget_rows = [], []
    for phase in HOLDOUT:
        for model in scores:
            batch = [row for row in metrics if row["split"] == phase and row["model"] == model]
            summary.append({
                "split": phase, "model": model, "provenance": "synthetic",
                "companies": batch[0]["n"], "triggers": len(batch),
                **{key: float(np.mean([row[key] for row in batch if row[key] is not None]))
                   for key in ("prevalence", "ap", "precision_at_5pct", "recall_at_5pct", "f1_at_5pct")},
            })
            for budget in BUDGETS:
                series = [(k, tp, positive) for p, m, _, b, k, tp, positive in curves
                          if (p, m, b) == (phase, model, budget)]
                budget_rows.append({
                    "split": phase, "model": model, "provenance": "synthetic", "budget": budget,
                    "selected_pairs": sum(k for k, _, _ in series),
                    "tp": sum(tp for _, tp, _ in series),
                    "macro_precision": float(np.mean([tp/k for k, tp, _ in series])),
                    "macro_recall": float(np.mean([tp/n for _, tp, n in series if n])),
                    "macro_f1": float(np.mean([2*tp/(k+n) for k, tp, n in series])),
                })
    return metrics, summary, budget_rows


def dependencies(panel, outcomes, scorer, split_names):
    from psb_signals.catalog import FAMILY_NAMES
    from psb_signals.compact import relation_matrix
    from psb_signals.fusion import EDGES

    matrix = relation_matrix(panel)
    verified = (panel.age >= 0) & (panel.age <= 90) & (panel.origin > 0) & (panel.quality >= .8)
    for index, edge in enumerate(EDGES):
        ahead = np.any(verified[:, np.array(edge.leading) - 1], axis=1)
        future = np.any(outcomes.triggers[:, np.array(edge.dependent) - 1] > 0, axis=1)
        ordered = matrix[:, index] > 0
        route_day = outcomes.need_day if edge.route == "opportunity" else outcomes.adverse_day
        weight = float(scorer.routes[edge.route]["model"].edge_coefficients[index])
        for phase in (*HOLDOUT, "weights"):
            cohort = panel.split == split_names.index(phase)
            yes, no = cohort & ahead, cohort & ~ahead
            pairs, no_pairs = cohort & ordered, cohort & ~ordered
            yes_count, no_count = int(yes.sum()), int(no.sum())
            future_yes, future_no = int((yes & future).sum()), int((no & future).sum())
            p_yes = future_yes / yes_count if yes_count else None
            p_no = future_no / no_count if no_count else None
            yield {
                "split": phase, "provenance": "synthetic", "edge": edge.id, "route": edge.route,
                "leading_family": FAMILY_NAMES[edge.leading_family],
                "dependent_family": FAMILY_NAMES[edge.dependent_family],
                "leading_ids": ", ".join(f"T{n:03}" for n in edge.leading),
                "dependent_ids": ", ".join(f"T{n:03}" for n in edge.dependent),
                "max_lag_days": edge.max_lag, "same_project": edge.route == "opportunity",
                "n_lead": yes_count, "n_no_lead": no_count,
                "n_future_with_lead": future_yes, "n_future_without_lead": future_no,
                "p_future_given_lead": p_yes, "p_future_without_lead": p_no,
                "lift": p_yes / p_no if p_yes is not None and p_no else None,
                "ordered_pairs_n": int(pairs.sum()), "ordered_pairs_outcome_n": int((pairs & (route_day > 0)).sum()),
                "no_pairs_n": int(no_pairs.sum()), "no_pairs_outcome_n": int((no_pairs & (route_day > 0)).sum()),
                "coefficient": weight,
            }


def flatten_portfolio(result):
    row = {key: result[key] for key in ("company_id", "name", "as_of", "provenance", "status", "forecast_status")}
    row["products_n"] = len(result["products"])
    row["risk_trigger_ids"] = ", ".join(risk["trigger_id"] for risk in result["risk_checks"])
    row["observed_trigger_ids"] = ", ".join(sorted({item["trigger_id"] for item in result["observations"]}))
    for i in range(3):
        product = result["products"][i] if i < len(result["products"]) else {}
        for key in ("id", "name", "basis", "trigger_id", "evidence_title", "evidence_date", "source_url",
                    "condition", "check", "model_score"):
            row[f"product_{i+1}_{key}"] = product.get(key)
    return row


def pilot_rows(out, as_of):
    with TemporaryDirectory(prefix="psb-pilot-", dir=out) as folder:
        store = Store(Path(folder))
        add_seeds(store)
        companies = sorted(store.companies().values(), key=lambda company: (company.name.casefold(), company.inn))
        results = [pilot_portfolio(store, company, as_of) for company in companies]
        with patch("backend.app.services.recommendations.structured_scenarios", return_value=((), "")):
            baseline = [pilot_portfolio(store, company, as_of) for company in companies]
    write_rows(out / "pilot_company_recommendations.csv", (
        {**flatten_portfolio(result), "active_msp": company.active}
        for company, result in zip(companies, results, strict=True)
    ))
    write_rows(out / "pilot_product_coverage.csv", (
        {"as_of": as_of.isoformat(), "method": method, "companies": len(companies),
         "active_companies": sum(company.active for company in companies),
         "companies_with_products": sum(bool(item["products"]) for item in batch),
         "companies_with_risk_check": sum(bool(item["risk_checks"]) for item in batch)}
        for method, batch in (("text_only", baseline), ("text_and_structured_signals", results))
    ))
    return results


def matrix_csv(path, panel, triggers, split_names, values, format_value):
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["company_id", "as_of", "split", *[trigger.id for trigger in triggers]])
        for i, row in enumerate(values):
            writer.writerow([
                str(panel.company[i]), date.fromordinal(int(panel.cutoff[i])).isoformat(),
                split_names[panel.split[i]], *[format_value(value) for value in row],
            ])


def run(bundle, out, as_of, write_cutoffs):
    sys.path.insert(0, str(bundle.resolve()))
    from psb_signals.catalog import FAMILY_NAMES
    from psb_signals.compact import forecast_panel
    from psb_signals.panel import SPLITS, feature_context
    from psb_signals.score import Scorer
    from psb_signals.train_compact import load_panel

    out.mkdir(parents=True, exist_ok=True)
    scorer = Scorer(bundle)
    triggers = scorer.triggers
    if any(trigger.route != "opportunity" for trigger in triggers if trigger.id in ARCHIVE_PRODUCTS):
        raise ValueError("A commercial scenario is attached to a non-opportunity trigger")
    panel, outcomes = load_panel(bundle, triggers)
    cache = feature_context(panel)
    print(f"Scoring {len(panel.company):,} companies × {len(triggers)} triggers", flush=True)
    forecasts = forecast_panel(scorer.forecast, panel, cache, triggers)
    rule_scores = forecast_panel(None, panel, cache, triggers)
    calibration = panel.split == SPLITS.index("calibrate")
    thresholds = np.quantile(forecasts[calibration], .95, axis=0)
    cutoffs = {trigger.id: float(value) for trigger, value in zip(triggers, thresholds, strict=True)}
    if write_cutoffs:
        write_cutoffs.write_text(json.dumps(cutoffs, indent=2) + "\n", encoding="utf-8")
    metrics, summary, curves = evaluate_splits(panel, triggers, outcomes.triggers,
                                               {"compact": forecasts, "rules": rule_scores}, cutoffs, SPLITS)
    write_rows(out / "trigger_metrics.csv", metrics)
    write_rows(out / "precision_budget.csv", curves)
    with (bundle / "results" / "forecast_comparison.csv").open(encoding="utf-8-sig", newline="") as stream:
        archived = list(csv.DictReader(stream))
    for row in archived:
        compact = next(item for item in summary if item["split"] == row["phase"] and item["model"] == "compact")
        if row["architecture"] == "compact":
            for key in ("ap", "precision_at_5pct", "f1_at_5pct"):
                if not np.isclose(compact[key], float(row[key]), atol=1e-8):
                    raise ValueError(f"Replayed benchmark disagrees with archive: {row['phase']} {key}")
            continue
        summary.append({
            "split": row["phase"], "model": "previous", "provenance": "synthetic",
            "companies": compact["companies"], "triggers": compact["triggers"],
            "prevalence": compact["prevalence"], "ap": float(row["ap"]),
            "precision_at_5pct": float(row["precision_at_5pct"]), "recall_at_5pct": None,
            "f1_at_5pct": float(row["f1_at_5pct"]),
        })
    write_rows(out / "forecast_comparison.csv", summary)
    write_rows(out / "trigger_dependencies.csv", dependencies(panel, outcomes, scorer, SPLITS))
    write_rows(out / "trigger_catalog.csv", (
        {"trigger_id": trigger.id, "trigger": trigger.name, "family": FAMILY_NAMES[trigger.family],
         "route": trigger.route, "horizon_days": trigger.horizon_days, "confirmation_rule": trigger.rule,
         "fields_to_collect": trigger.missing}
        for trigger in triggers
    ))
    print("Writing company-level predictions and product routing", flush=True)
    matrix_csv(out / "all_trigger_scores.csv", panel, triggers, SPLITS, forecasts, lambda p: f"{p:.8f}")
    seen = (panel.age >= 0) & (panel.age <= 90)
    available = np.where(seen, np.where((panel.quality >= .8) & (panel.origin > 0), 2, 1),
                         np.where(panel.coverage, 0, -1))
    matrix_csv(out / "trigger_source_status.csv", panel, triggers, SPLITS, available, int)
    pilots = pilot_rows(out, as_of)
    counts = Counter(("pilot", product["basis"], product["id"])
                     for result in pilots for product in result["products"])
    forecast_rows, products = [], []
    for i in range(len(panel.company)):
        result = archive_portfolio(panel, i, triggers, forecasts[i], cutoffs)
        phase = SPLITS[panel.split[i]]
        products.append({
            **flatten_portfolio(result), "split": phase, "forecast_triggers_n": len(result["forecasts"]),
        })
        for product in result["products"]:
            counts[phase, product["basis"], product["id"]] += 1
        for rank, forecast in enumerate(result["forecasts"], 1):
            forecast_rows.append({
                "company_id": result["company_id"], "as_of": result["as_of"], "split": phase,
                "provenance": "synthetic", "rank": rank, **forecast,
            })
    write_rows(out / "demo_company_recommendations.csv", products)
    write_rows(out / "demo_ranked_triggers.csv", forecast_rows)
    catalog = product_recommender().by_id
    write_rows(out / "product_mix.csv", (
        {"split": group, "basis": basis, "product_id": product, "product": catalog[product].name, "companies": count}
        for (group, basis, product), count in sorted(counts.items())
    ))
    triggers_by_id = {trigger.id: trigger for trigger in triggers}
    write_rows(out / "trigger_product_map.csv", (
        {
            "trigger_id": trigger_id, "trigger": triggers_by_id[trigger_id].name,
            "order": rank, "product_id": product_id, "product": catalog[product_id].name,
            "condition": condition, "check": catalog[product_id].check, "url": catalog[product_id].url,
        }
        for trigger_id, options in ARCHIVE_PRODUCTS.items()
        for rank, (product_id, condition) in enumerate(options, 1)
    ))
    with ZipFile(ROOT / "ml" / "early-signals" / "PSB_early_signals.zip") as original:
        (out / "archived_fns_metrics.csv").write_bytes(original.read("results/real_fns_metrics.csv"))
    print(f"Verified the stored model benchmark and exported {len(products):,} demo profiles", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, default=ROOT / "data" / "compact-signals")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--as-of", type=date.fromisoformat, required=True)
    parser.add_argument("--write-cutoffs", type=Path)
    args = parser.parse_args()
    run(args.bundle, args.out, args.as_of, args.write_cutoffs)
