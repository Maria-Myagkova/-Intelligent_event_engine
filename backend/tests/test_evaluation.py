from app.evaluation import score
from app.schemas import Extraction


def example(inn=None):
    return {'event_type': 'business_expansion', 'event_quote': 'ООО Тест открыло новый цех.',
        'subject': {'value': 'ООО Тест', 'quote': 'ООО Тест'}, 'subject_role': 'company', 'inn': inn,
        'modality': 'fact', 'stage': None, 'event_date': None, 'amount': None, 'currency': None,
        'advance_percent': None, 'payment_days': None}


def test_detection_counts_and_field_accuracy_are_separate():
    expected = Extraction.model_validate({'events': [example({'value': '7707083893', 'quote': 'ИНН 7707083893'})]})
    actual = Extraction.model_validate({'events': [example(), example()]})
    result = score(expected, actual)
    assert (result['tp'], result['fp'], result['fn']) == (1, 1, 0)
    assert result['fields']['inn'] == {'correct': 0, 'total': 1}


def test_negative_and_missed_events():
    empty = Extraction(events=[])
    positive = Extraction.model_validate({'events': [example()]})
    assert score(empty, positive)['fp'] == 1
    assert score(positive, empty)['fn'] == 1
