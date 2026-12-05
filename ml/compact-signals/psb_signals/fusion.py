"""Evidence gates, lead–lag relations and a transparent weighted priority score."""

from dataclasses import dataclass

import numpy as np
from scipy.optimize import minimize
from scipy.special import expit, logit


@dataclass(frozen=True)
class Edge:
    id: str
    route: str
    leading_family: str
    dependent_family: str
    leading: tuple
    dependent: tuple
    max_lag: int = 120


EDGES = (
    Edge("validation_to_orders", "opportunity", "validation", "orders", (113, 66), (51, 52, 55, 107)),
    Edge("validation_to_rollout", "opportunity", "validation", "execution", (113, 66), (102, 103, 104, 109)),
    Edge("validation_to_capacity", "opportunity", "validation", "capacity", (113, 66), (67, 68, 111)),
    Edge("support_to_capacity", "opportunity", "support", "capacity", (96, 105), (67, 68, 111)),
    Edge("orders_to_execution", "opportunity", "orders", "execution", (51, 52, 55), (102, 103, 104, 109)),
    Edge("orders_to_hiring", "opportunity", "orders", "hiring", (51, 52, 55), (81, 82, 84, 86), 90),
    Edge("orders_to_trade", "opportunity", "orders", "trade", (51, 52, 55), (91, 92, 93)),
    Edge("tax_to_court", "risk", "tax", "court", (1, 2, 3, 5), (11, 12, 15, 16)),
    Edge("court_to_enforcement", "risk", "court", "enforcement", (11, 15, 16), (21, 22, 23, 28)),
    Edge("enforcement_to_insolvency", "risk", "enforcement", "insolvency", (21, 22, 23, 28), (24, 25, 26, 27)),
    Edge("finance_to_tax", "risk", "finance", "tax", (31, 32, 33, 34, 35, 36), (1, 2, 3, 4)),
    Edge("supply_to_stoppage", "risk", "supply", "sites", (80, 99), (76, 77, 79), 90),
)


def signal_strength(score, quality):
    return np.maximum(0, (score.astype(np.float32) - 50) / 50) * quality


def dedup_same_evidence(signal, origin):
    """For a route, retain only the strongest signal sharing the same originating evidence."""
    result = signal.copy()
    for row in np.flatnonzero(((origin > 0) & (signal != 0)).sum(axis=1) > 1):
        used = set()
        for col in np.argsort(-np.abs(signal[row]), kind="stable"):
            key = int(origin[row, col])
            if not key or not signal[row, col]:
                continue
            if key in used:
                result[row, col] = 0
            else:
                used.add(key)
    return result


def _best_edge(panel, edge):
    recency = panel.recency()
    top = np.zeros(len(panel.company), dtype=np.float32)
    leading, dependent = np.asarray(edge.leading) - 1, np.asarray(edge.dependent) - 1
    confirmed_leading = panel.quality[:, leading] >= .8
    confirmed_dependent = panel.quality[:, dependent] >= .8
    lead_visible = np.any(confirmed_leading, axis=1)
    for a in leading[confirmed_leading.any(axis=0)]:
        for b in dependent[confirmed_dependent.any(axis=0)]:
            lag = panel.age[:, a] - panel.age[:, b]
            ok = (panel.age[:, b] >= 0) & (lag > 0) & (lag <= edge.max_lag)
            ok &= (panel.quality[:, a] >= .8) & (panel.quality[:, b] >= .8)
            ok &= (panel.origin[:, a] > 0) & (panel.origin[:, b] > 0) & (panel.origin[:, a] != panel.origin[:, b])
            if edge.route == "opportunity":
                ok &= (panel.project[:, a] > 0) & (panel.project[:, a] == panel.project[:, b])
            effect = np.sqrt(recency[:, a] * recency[:, b]) * ok
            top = np.maximum(top, effect)
    return top, lead_visible


@dataclass
class RouteModel:
    route: str
    intercept: float
    coefficients: np.ndarray
    edge_coefficients: np.ndarray
    percentiles: np.ndarray
    with_edges: bool
    regularization: float

    def raw(self, values, relations):
        return self.intercept + values @ self.coefficients + relations @ self.edge_coefficients


def _bounded_logistic(x, y, max_coef, l2):
    y = y.astype(np.float64)
    prior = float(logit((y.sum()+.5) / (len(y)+1)))

    def objective(params):
        terms = params[0] + x @ params[1:]
        error = expit(terms) - y
        loss = np.sum(np.logaddexp(0, terms) - y * terms) + .5 * l2 * np.sum(params[1:]**2)
        gradient = np.r_[error.sum(), x.T @ error + l2 * params[1:]]
        return loss, gradient

    result = minimize(objective, np.r_[prior, np.zeros(x.shape[1])], jac=True, method="L-BFGS-B",
                      bounds=[(None, None), *[(0., v) for v in max_coef]], options={"maxiter": 200, "ftol": 1e-10})
    if not result.success:
        raise RuntimeError(f"Score fit failed: {result.message}")
    return float(result.x[0]), result.x[1:]


def route_decision(case, panel, route_scores, opportunity_verified=False):
    if not case.get("identity_verified", False):
        return "verify_company", "До вывода подтвердить ИНН и роль компании."
    observed_material_risk = (panel.quality[0, np.array([25, 26, 27])-1] >= .8).any()
    if observed_material_risk:
        return "review_with_risk", "Есть подтверждённая существенная стадия дела. Менеджеру нужны обе карточки."
    if case.get("funding_already_confirmed", False):
        return "funded_context", "Для этого проекта подтверждено финансирование. Сохранить историю и проверить следующий проект."
    opportunity = route_scores["opportunity"]
    dependency_confirmed = opportunity_verified or opportunity["dependency_contributions"][0].any()
    if opportunity["score"][0] >= 85 or (dependency_confirmed and opportunity["score"][0] >= 70):
        return "check_financing_need", "Проверить бюджет, собственные средства, сроки и потребность в финансировании проекта."
    if 0 <= panel.age[0, 112] <= 30 and panel.quality[0, 112] >= .44:
        return "verify_early_opportunity", "Проверить испытание и выяснить, планирует ли компания финансировать подготовку выпуска."
    return "monitor", "Продолжить наблюдение за следующей стадией проекта."
