# Ранние сигналы для ПСБ Радара

- `PSB_100_triggers.xlsx` — исходный общий каталог из 100 триггеров для МСП.
- `PSB_Model_Analysis.ipynb` — отчёт со встроенными результатами экспериментов.
- `PSB_early_signals.zip` — отраслевой каталог из 113 триггеров, код, модели и данные экспериментов. Для расшифровки ID в ответе API используйте `data/trigger_catalog.csv` из ZIP. Некоторые ID общего Excel имеют другие значения.

## Подключение локального API

Из корня репозитория распакуйте архив в `data/early-signals`. Установите зависимости пакета и backend в одном Python-окружении. Модели подгружаются при первом запросе. Архив содержит Python-объекты в формате joblib, используйте доверенную копию.

Для Linux или macOS с активированным виртуальным окружением:

```bash
python -m zipfile -e ml/early-signals/PSB_early_signals.zip data/early-signals
python -m pip install -r backend/requirements.txt -r data/early-signals/requirements.txt
RADAR_SCORING_DIR="$PWD/data/early-signals" PYTHONPATH="$PWD/backend:$PWD/data/early-signals" \
  python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Для Windows с активированным виртуальным окружением:

```powershell
python -m zipfile -e ml/early-signals/PSB_early_signals.zip data/early-signals
python -m pip install -r backend/requirements.txt -r data/early-signals/requirements.txt
$env:RADAR_SCORING_DIR = "$PWD\data\early-signals"
$env:PYTHONPATH = "$PWD\backend;$PWD\data\early-signals"
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Для запроса по ИНН нужен запущенный PostgreSQL с миграциями и загруженными выпусками ФНС. Для тестового сценария из архива база не нужна.

- `POST /api/v1/radar/priority/preview` принимает один объект `input` из `data/early-signals/examples/demo_cases.json`. Возвращает 113 результатов по триггерам, два приоритета и вклады отдельных сигналов и последовательностей. Подтверждение входных фактов задаёт вызывающая сторона. Маркировка ответа — `submitted_preview`.
- `GET /api/v1/radar/companies/{inn}/priority` проверяет ИНН по загруженному реестру МСП и берёт свежие наблюдения из двух полных выпусков ФНС. Адаптер подтверждает появление опубликованной задолженности (T001) и рост опубликованной суммы (T002). В ответе есть ссылки на выпуски и реквизиты найденных XML-записей. Если для направления данных недостаточно, общий `score_1_100` равен `null`, статус — `insufficient_data`.

Пока пакет не настроен, оба маршрута возвращают 503. Ветки ленты и уведомлений продолжают работать через существующие маршруты. Сводные веса обучены на синтетических данных. Балл 1–100 предназначен для экспериментов с приоритетом проверки. Для прогнозных моделей ФНС из ZIP требуется отдельная подготовка исторических признаков.
