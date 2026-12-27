FROM node:22-bookworm-slim AS ui
WORKDIR /ui
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
WORKDIR /app
ENV PYTHONPATH=/app/src PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN pip install --no-cache-dir fastapi 'pydantic>=2' uvicorn websockets pyyaml numpy psutil opencv-python-headless \
    && useradd --create-home demo && mkdir -p results/raw && chown demo results/raw
COPY src/ src/
COPY configs/ configs/
COPY results/v2_verified/ results/v2_verified/
COPY --from=ui /ui/dist frontend/dist
USER demo
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "src.queuesense.api.server:app", "--host", "0.0.0.0", "--port", "8000"]
