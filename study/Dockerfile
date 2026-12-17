FROM node:22-alpine AS web
WORKDIR /workspace/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/index.html frontend/vite.config.ts frontend/tsconfig*.json ./
COPY frontend/src ./src
RUN npm run build

FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /workspace
COPY backend/pyproject.toml backend/
COPY backend/app backend/app
RUN python -m pip install --no-cache-dir '/workspace/backend[whisper]'
COPY --from=web /workspace/frontend/dist /workspace/web
COPY study/server.py ./
CMD ["python", "-m", "uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8000"]
