FROM node:22-slim AS ui
WORKDIR /build
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 && rm -rf /var/lib/apt/lists/*
COPY backend/requirements.txt backend/requirements.txt
COPY ml/compact-signals ml/compact-signals
COPY ml/early-signals/PSB_early_signals.zip ml/early-signals/PSB_early_signals.zip
COPY scripts/prepare_scoring.py scripts/prepare_scoring.py
RUN python scripts/prepare_scoring.py --out /opt/psb-signals \
    && pip install --no-cache-dir -r backend/requirements.txt -r /opt/psb-signals/requirements.txt \
    && rm -rf ml
COPY backend backend
COPY ml/final/runtime ml/final/runtime
COPY ml/final/radar_ml ml/final/radar_ml
COPY ml/final/data/market_text_examples.csv ml/final/data/market_text_examples.csv
COPY --from=ui /build/dist frontend/dist
ENV MVP_DATA_DIR=/app/data/mvp RADAR_SCORING_DIR=/opt/psb-signals \
    RADAR_TRIGGER_REGISTRY=/app/data/mvp/manual_triggers.json PYTHONPATH=/opt/psb-signals
CMD ["python", "-m", "uvicorn", "backend.mvp.main:app", "--host", "0.0.0.0", "--port", "8000"]
