"""Score the fixed-model catalog and register additional evidence-based triggers."""

import argparse
import json
import os
from dataclasses import asdict
from pathlib import Path

import joblib
import numpy as np

from .catalog import FAMILIES, FAMILY_INDEX, FAMILY_NAMES, read_catalog
from .compact import forecast_panel, relation_definitions, relation_matrix, route_outputs, route_trigger_mask, trigger_scale
from .fusion import EDGES, route_decision
from .manual import case_with_rules, read_registry, register_rule
from .panel import feature_context, panel_from_case


class Scorer:
    def __init__(self, path, *, registry=None):
        path = Path(path)
        artifact = joblib.load(path / "models" / "compact.joblib")
        self.triggers = tuple(read_catalog(path / "data" / "trigger_catalog.csv"))
        self.base_ids = tuple(t.id for t in self.triggers)
        if artifact["version"] != 1 or tuple(artifact["base_ids"]) != self.base_ids:
            raise ValueError("The scoring artifact and base catalog are incompatible")
        self.text = artifact["text"]
        self.forecast = artifact["forecast"]
        self.forecast_name = artifact["forecast_name"]
        self.references = artifact["references"]
        self.routes = artifact["routes"]
        registry_path = registry if registry is not None else os.getenv("RADAR_TRIGGER_REGISTRY")
        self.registry = Path(registry_path) if registry_path else path / "data" / "manual_triggers.json"

    @property
    def model_count(self):
        return 1 + (self.forecast is not None) + len(self.routes)

    def add_trigger(self, definition):
        rule, added = register_rule(self.registry, definition, self.base_ids)
        return {"trigger_id": rule.id, "added": added, "model_count": self.model_count,
                "category_weight": self.category_weight(rule.family, rule.route)}

    def manual_rules(self):
        return read_registry(self.registry, self.base_ids)

    def category_weight(self, family, route):
        if route == "context":
            return 0.
        index = FAMILY_INDEX[family]
        if route == "mitigant":
            return -float(self.routes["risk"]["model"].coefficients[index])
        return float(self.routes[route]["model"].coefficients[index])

    def catalog(self):
        rules = self.manual_rules()
        all_triggers = self.triggers + tuple(rule.trigger() for rule in rules)
        categories = []
        for family in FAMILIES:
            categories.append(dict(id=family, name=FAMILY_NAMES[family],
                                   weights={route: self.category_weight(family, route) for route in self.routes}))
        definitions = relation_definitions(enumerate(rules, start=len(self.triggers)))
        links = [dict(asdict(edge), leading=[all_triggers[n - 1].id for n in edge.leading],
                      dependent=[all_triggers[n - 1].id for n in edge.dependent],
                      weight=float(self.routes[edge.route]["model"].edge_coefficients[i]))
                 for i, edge in enumerate(definitions)]
        return {"model_count": self.model_count, "categories": categories, "dependencies": links,
                "triggers": [dict(asdict(t), calculation=self.forecast_name if i < len(self.triggers) else "catalog_rule",
                                  category_weight=self.category_weight(t.family, t.route))
                             for i, t in enumerate(all_triggers)]}

    def _score_panel(self, panel, triggers, definitions):
        base_count = len(self.triggers)
        enabled = np.arange(len(triggers)) < base_count
        forecasts = forecast_panel(self.forecast, panel, feature_context(panel), self.triggers)
        forecasts = np.pad(forecasts, ((0, 0), (0, len(triggers) - base_count)))
        scores, statuses, qualities, strength, confirmed, available = trigger_scale(
            panel, triggers, forecasts, self.references, enabled
        )
        matched_rules = (~enabled) & panel.coverage & ~available
        statuses[matched_rules] = "rule_not_matched"
        relations = relation_matrix(panel, definitions)
        return {"scores": scores, "statuses": statuses, "qualities": qualities, "strength": strength,
                "confirmed": confirmed, "available": available, "forecasts": forecasts, "relations": relations,
                "priorities": route_outputs(panel, triggers, strength, confirmed, relations, self.routes)}

    def score_panel(self, panel):
        """Score a batch of the original 113 columns, such as the synthetic pilot panel."""
        if panel.age.shape[1] != len(self.triggers):
            raise ValueError("The panel must follow the base catalog's column order")
        return self._score_panel(panel, self.triggers, EDGES)

    def score(self, case):
        rules = self.manual_rules()
        triggers = self.triggers + tuple(rule.trigger() for rule in rules)
        definitions = relation_definitions(enumerate(rules, start=len(self.triggers)))
        expanded = case_with_rules(case, rules)
        panel = panel_from_case(expanded, self.text, [t.id for t in triggers])
        data = self._score_panel(panel, triggers, definitions)
        opportunity_edges = [i for i, edge in enumerate(EDGES) if edge.route == "opportunity"]
        opportunity_verified = bool(data["relations"][0, opportunity_edges].any())
        decision, reason = route_decision(case, panel, data["priorities"], opportunity_verified)
        priority = {}
        for route, output in data["priorities"].items():
            directs = output["trigger_contributions"][0]
            dependency = output["dependency_contributions"][0]
            relevant = route_trigger_mask(triggers, route)
            has_data = bool(data["available"][0, relevant].any())
            priority[route] = {
                "score_1_100": int(output["score"][0]) if has_data else 50,
                "has_data": has_data,
                "sum_logit": round(float(output["raw"][0]), 8) if has_data else None,
                "prototype_probability": round(float(output["synthetic_probability"][0]), 8) if has_data else None,
                "covered_triggers": int(panel.coverage[0, relevant].sum()),
                "top_triggers": [{"id": triggers[i].id, "contribution": round(float(directs[i]), 8)}
                                 for i in np.argsort(-np.abs(directs), kind="stable")[:6] if abs(directs[i]) > 1e-10],
                "active_dependencies": [{"id": EDGES[j].id, "contribution": round(float(dependency[j]), 8)}
                                        for j in np.argsort(-dependency, kind="stable") if dependency[j] > 1e-10],
                "verified_dependencies": [{"id": edge.id, "contribution": round(float(dependency[j]), 8)}
                                          for j, edge in enumerate(EDGES)
                                          if edge.route == route and data["relations"][0, j] > 0],
            }
        scores = []
        for i, trigger in enumerate(triggers):
            custom = i >= len(self.triggers)
            status = str(data["statuses"][0, i])
            forecast = data["forecasts"][0, i] if not custom and status == "forecast" else None
            scores.append({
                "trigger_id": trigger.id, "name": trigger.name, "family": trigger.family, "route": trigger.route,
                "score_1_100": int(data["scores"][0, i]), "status": status,
                "forecast_model": "catalog_rule" if custom else self.forecast_name,
                "forecast_provenance": "verified_source" if custom else "synthetic",
                "horizon_days": trigger.horizon_days,
                "forecast_signal": round(float(forecast), 8) if forecast is not None else None,
                "probability_fns": None,
                "probability_synthetic": round(float(forecast), 8) if forecast is not None else None,
                "quality": round(float(data["qualities"][0, i]), 8),
                "category_weight": round(self.category_weight(trigger.family, trigger.route), 8),
                "opportunity_contribution": round(float(data["priorities"]["opportunity"]["trigger_contributions"][0, i]), 8),
                "risk_contribution": round(float(data["priorities"]["risk"]["trigger_contributions"][0, i]), 8),
            })
        prototype_lead = panel.age[0, 112] >= 0 and panel.quality[0, 112] >= .44
        product = "Оборотное финансирование подготовки серии" if prototype_lead and decision in (
            "verify_early_opportunity", "check_financing_need") else None
        registered_ids = {rule.id for rule in rules}
        rule_evidence = [
            {key: observation[key] for key in ("trigger_id", "origin_id", "event_date")}
            for observation in expanded.get("observations", ())
            if observation["trigger_id"] in registered_ids and case.get("identity_verified") is True
        ]
        return {"company_id": case["company_id"], "as_of": case["as_of"],
                "provenance": case.get("provenance", "unspecified"), "calibration_domain": "synthetic",
                "decision": decision, "reason": reason, "product_hypothesis": product,
                "model_count": self.model_count, "priority": priority, "triggers": scores,
                "rule_evidence": rule_evidence}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, default=Path("."))
    parser.add_argument("--registry", type=Path)
    commands = parser.add_mutually_exclusive_group(required=True)
    commands.add_argument("--input", type=Path)
    commands.add_argument("--add-trigger", type=Path)
    commands.add_argument("--catalog", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    engine = Scorer(args.run, registry=args.registry)
    if args.catalog:
        result = engine.catalog()
    elif args.add_trigger:
        result = engine.add_trigger(json.loads(args.add_trigger.read_text(encoding="utf-8")))
    else:
        case = json.loads(args.input.read_text(encoding="utf-8"))
        result = [engine.score(x.get("input", x)) for x in case] if isinstance(case, list) else engine.score(case.get("input", case))
    payload = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.write_text(payload, encoding="utf-8")
    else:
        print(payload, end="")


if __name__ == "__main__":
    main()
