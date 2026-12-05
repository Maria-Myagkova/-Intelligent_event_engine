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
COPY ml/early-signals/PSB_early_signals.zip /tmp/early-signals.zip
RUN python -m zipfile -e /tmp/early-signals.zip /opt/psb-signals \
    && pip install --no-cache-dir -r backend/requirements.txt -r /opt/psb-signals/requirements.txt \
    && rm -f /tmp/early-signals.zip
COPY backend backend
COPY --from=ui /build/dist frontend/dist
ENV MVP_DATA_DIR=/app/data/mvp RADAR_SCORING_DIR=/opt/psb-signals PYTHONPATH=/opt/psb-signals
CMD ["python", "-m", "uvicorn", "backend.mvp.main:app", "--host", "0.0.0.0", "--port", "8000"]
