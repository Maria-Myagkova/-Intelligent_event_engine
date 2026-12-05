"""Synthetic, labelled source texts and a lightweight extractor for new channels."""

import re
from dataclasses import dataclass

import numpy as np
from scipy.special import softmax


LABELS = ('capacity', 'funded', 'hiring', 'installation', 'noise', 'order', 'pilot', 'problems', 'prototype', 'rollout', 'support')
TEXT_TRIGGER = {"prototype": 113, "pilot": 66, "order": 52, "rollout": 109,
                "installation": 102, "capacity": 68, "support": 96, "hiring": 81, "problems": 80}


def prototype_evidence(text):
    """Use explicit wording about stage, result and attribution to qualify a news candidate."""
    value = text.lower().replace("ё", "е")
    contradicted = re.search(r"первый тест[^.!?]{0,70}планир|испытан[^.!?]{0,30}еще не провод|"
                            r"тест еще не провод|не прош[еоли]+|относится к другой|это опроверга|"
                            r"успешном[^.!?]{0,30}тесте[^.!?]{0,40}не подтвер|не подтверждает, что испытан|"
                            r"тест[^.!?]{0,45}не выполнен|результатов испытаний не представлено|"
                            r"отрицательн[^.!?]{0,18}результат|результат отрицательн|чуж\w+ проект|"
                            r"итогов проверки пока нет|испытани\w* пока не состоя", value)
    if contradicted:
        return -1
    first_stage = re.search(r"(?:перв(?:ый|ое|ичн|оначальн|ая|ой|ых|ыми|ом|ую|ые)|дебютн|стартов)\w*", value)
    is_test = re.search(r"испыт|провер|тест|стенд", value)
    is_prototype = re.search(r"прототип|опытн|пробн|образец|образц|стенд|протез|модель", value)
    passed = re.search(r"успеш|с положительн|работоспособност|выполнил[^.!?]{0,35}(критери|услови)|"
                       r"выдержал|без замечаний|уложил[^.!?]{0,30}(?:требован|допуск)|зачтен", value)
    return int(bool(first_stage and is_test and is_prototype and passed))


def rule_text(text):
    value = text.lower()
    if re.search(r"планиру|слух|не подтверд|не прош|не выполн|учебн", value):
        return "noise"
    for label, pattern in (
        ("funded", r"профинансир|бюджет.*закрыт|кредит уже|выдал кредит"),
        ("rollout", r"тиражирован|второй этап|повторный заказ"),
        ("prototype", r"перв.{0,30}(?:испытан|тест)|испытан.{0,30}успеш"),
        ("pilot", r"пилот|опытная эксплуатация"),
        ("order", r"подписал|подписанный договор|заключён контракт"),
        ("installation", r"монтаж|пусконалад|установк"),
        ("capacity", r"приобрел|приобрёл|закупила|новая линия|закуплены"),
        ("support", r"субсиди|грант|получател|победител"),
        ("hiring", r"ваканси|подбор инженерн"),
        ("problems", r"сбой|перебо|поставка.*сорвала|задержк"),
    ):
        if re.search(pattern, value):
            return label
    return "noise"


@dataclass
class TextModel:
    pipeline: object
    use_prototype_evidence: bool = False


def text_probabilities(model, texts):
    if model.pipeline is None:
        return np.asarray([[float(rule_text(t) == label) for label in LABELS] for t in texts], dtype=np.float32)
    pipeline = model.pipeline
    classifier = pipeline.named_steps["clf"]
    if hasattr(classifier, "predict_proba"):
        scores = pipeline.predict_proba(texts).astype(np.float32)
    else:
        scores = softmax(2.5 * pipeline.decision_function(texts), axis=1).astype(np.float32)
    # These are normalized margins for triage. The probability of a future event is calibrated separately.
    stage = np.asarray([prototype_evidence(t) for t in texts])
    column = LABELS.index("prototype")
    scores[stage < 0, column] = 0
    if model.use_prototype_evidence:
        scores[stage > 0, column] = np.maximum(scores[stage > 0, column], .82)
        scores[stage == 0, column] *= .45
    return scores
