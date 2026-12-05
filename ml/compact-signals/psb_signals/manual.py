"""Register verification rules against the fixed scoring categories and relations."""

import json
import math
import os
import re
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from .catalog import FAMILY_INDEX, Trigger
from .compact import ROUTES
from .fusion import EDGES


FIELD_NAME = re.compile(r"[a-z][a-z0-9_]{0,63}")
TRIGGER_ID = re.compile(r"T[0-9]{3,8}")
EDGE_BY_ID = {edge.id: edge for edge in EDGES}
ORDERED_OPERATORS = {"gt", "gte", "lt", "lte"}


def _number(value):
    return type(value) is int or (type(value) is float and math.isfinite(value))


def _plain_text(value):
    return isinstance(value, str) and bool(value.strip())


def _valid_scalar(value):
    return _number(value) or isinstance(value, (str, bool))


@dataclass(frozen=True)
class Condition:
    field: str
    op: str
    value: str | float | bool

    @classmethod
    def parse(cls, raw):
        if not isinstance(raw, dict) or set(raw) != {"field", "op", "value"}:
            raise ValueError("A condition must specify field, op and value")
        field, op, value = raw["field"], raw["op"], raw["value"]
        if not isinstance(field, str) or not FIELD_NAME.fullmatch(field):
            raise ValueError("Use a normalized field name such as amount_rub")
        if not isinstance(op, str) or op not in ORDERED_OPERATORS | {"eq"}:
            raise ValueError("Supported operators: eq, gt, gte, lt, lte")
        if not _valid_scalar(value) or (op in ORDERED_OPERATORS and not _number(value)):
            raise ValueError("An ordered comparison needs a number; eq also supports text and boolean")
        return cls(field, op, value)

    def accepts(self, actual):
        if self.op == "eq":
            compatible = type(actual) is type(self.value) or (_number(actual) and _number(self.value))
            return compatible and actual == self.value
        if not _number(actual):
            return False
        if self.op == "gt":
            return actual > self.value
        if self.op == "gte":
            return actual >= self.value
        if self.op == "lt":
            return actual < self.value
        return actual <= self.value


@dataclass(frozen=True)
class Rule:
    id: str
    name: str
    family: str
    route: str
    event_type: str
    window_days: int
    conditions: tuple[Condition, ...]
    links: tuple[tuple[str, str], ...]

    @classmethod
    def parse(cls, raw):
        required = {"id", "name", "family", "route", "event_type", "window_days", "conditions"}
        if not isinstance(raw, dict) or not required <= raw.keys() or raw.keys() - required - {"links"}:
            raise ValueError("Rule needs id, name, family, route, event_type, window_days and conditions")
        code = raw["id"]
        if (not isinstance(code, str) or not TRIGGER_ID.fullmatch(code) or int(code[1:]) < 114
                or code != f"T{int(code[1:]):03}"):
            raise ValueError("Use a trigger ID such as T114 or T1000")
        if not _plain_text(raw["name"]):
            raise ValueError("Set the trigger name")
        family, route = raw["family"], raw["route"]
        if not isinstance(family, str) or family not in FAMILY_INDEX or route not in ROUTES:
            raise ValueError("Choose an existing category and direction from the catalog")
        if not isinstance(raw["event_type"], str) or not FIELD_NAME.fullmatch(raw["event_type"]):
            raise ValueError("Set a normalized event type such as project_contract_signed")
        if type(raw["window_days"]) is not int or not 1 <= raw["window_days"] <= 90:
            raise ValueError("window_days must be between 1 and 90")
        if not isinstance(raw["conditions"], list) or not isinstance(raw.get("links", []), list):
            raise ValueError("conditions and links must be lists")
        conditions = tuple(Condition.parse(item) for item in raw["conditions"])
        links = []
        for item in raw.get("links", []):
            if not isinstance(item, dict) or set(item) != {"relation", "side"}:
                raise ValueError("A link must have relation and side")
            relation, side = item["relation"], item["side"]
            edge = EDGE_BY_ID.get(relation) if isinstance(relation, str) else None
            if edge is None or side not in ("leading", "dependent"):
                raise ValueError("Choose an existing relation and its leading or dependent side")
            if family != getattr(edge, f"{side}_family") or route != edge.route:
                raise ValueError(f"{code}: the category and direction must match the selected side of {relation}")
            links.append((relation, side))
        if len(set(links)) != len(links):
            raise ValueError(f"{code}: a relation side can only be listed once")
        return cls(code, raw["name"].strip(), family, route, raw["event_type"], raw["window_days"], conditions, tuple(links))

    def trigger(self):
        return Trigger(self.id, self.name, self.family, self.route, self.window_days, "Ручной",
                       self.event_type, "Подтверждённое событие и условия каталога", "Нужны поля из правила",
                       "catalog_rule")


def _read_registry(path):
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    if not isinstance(rows, list):
        raise ValueError("The trigger registry must be a JSON list")
    return rows


def _parse_registry(rows, base_ids):
    rules = [Rule.parse(item) for item in rows]
    all_ids = [*base_ids, *(rule.id for rule in rules)]
    if len(set(all_ids)) != len(all_ids):
        raise ValueError("A trigger ID can only be registered once")
    return tuple(rules)


def read_registry(path, base_ids):
    return _parse_registry(_read_registry(Path(path)), base_ids)


@contextmanager
def _registry_lock(path):
    with path.open("a+b") as lock:
        if os.name == "nt":
            import msvcrt

            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_EX)
            yield


def register_rule(path, definition, base_ids):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    rule = Rule.parse(definition)
    with _registry_lock(path.with_name(path.name + ".lock")):
        values = _read_registry(path)
        current = _parse_registry(values, base_ids)
        for old in current:
            if old.id == rule.id:
                if old == rule:
                    return rule, False
                raise ValueError(f"{rule.id} already exists with different settings")
        _parse_registry([*values, definition], base_ids)
        temp = None
        try:
            with tempfile.NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as file:
                temp = Path(file.name)
                json.dump([*values, definition], file, ensure_ascii=False, indent=2)
                file.write("\n")
                file.flush()
                os.fsync(file.fileno())
            os.replace(temp, path)
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)
    return rule, True


def case_with_rules(case, rules):
    if not rules or case.get("identity_verified") is not True:
        return case
    custom_ids = {rule.id for rule in rules}
    observations = list(case.get("observations", ()))
    if any(item.get("trigger_id") in custom_ids for item in observations):
        raise ValueError("Send normalized facts to evaluate manually registered triggers")
    covered = set(case.get("covered_triggers", ())) - custom_ids
    covered_types = set(case.get("covered_event_types", ()))
    as_of = date.fromisoformat(case["as_of"])
    facts_by_type = {}
    event_types = {rule.event_type for rule in rules}
    for fact in case.get("facts", ()):
        event_type = fact.get("event_type")
        if (event_type not in event_types or fact.get("verified") is not True or fact.get("company_id") != case["company_id"]
                or not _plain_text(fact.get("origin_id"))):
            continue
        event_day = date.fromisoformat(fact["event_date"])
        available = date.fromisoformat(fact["available_at"])
        if event_day <= available <= as_of:
            facts_by_type.setdefault(event_type, []).append(((as_of - event_day).days, fact))
    for rule in rules:
        if rule.event_type in covered_types:
            covered.add(rule.id)
        for age, fact in facts_by_type.get(rule.event_type, ()):
            if age > rule.window_days:
                continue
            fields = fact.get("fields", {})
            if not isinstance(fields, dict) or any(
                    not _valid_scalar(fields.get(condition.field)) for condition in rule.conditions):
                continue
            covered.add(rule.id)
            if all(condition.accepts(fields[condition.field]) for condition in rule.conditions):
                observations.append({key: fact[key] for key in ("event_date", "available_at", "origin_id", "verified")})
                observations[-1].update(trigger_id=rule.id, project_id=fact.get("project_id"))
    return dict(case, observations=observations, covered_triggers=sorted(covered))
