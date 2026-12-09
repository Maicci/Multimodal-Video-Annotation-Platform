FROM python:3.12-slim AS media-base

RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /workspace

FROM media-base AS processing
RUN apt-get update && apt-get install -y --no-install-recommends libegl1 libgles2 \
    && rm -rf /var/lib/apt/lists/*
COPY requirements-ml.txt .
COPY examples/backend examples/backend
RUN python -m pip install --no-cache-dir -r requirements-ml.txt
COPY app/services/multimodal_processing.py app/services/
COPY examples/frontend/src/assets examples/frontend/src/assets
CMD ["python", "-m", "uvicorn", "examples.backend.app.main:app", "--host", "0.0.0.0"]

FROM media-base AS backend
COPY backend/pyproject.toml /workspace/backend/pyproject.toml
COPY backend/app /workspace/backend/app
RUN python -m pip install --no-cache-dir -e '/workspace/backend[test,whisper]'
