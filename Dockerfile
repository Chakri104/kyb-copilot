FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    MODEL_CACHE_DIR=/app/models
WORKDIR /app

COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --upgrade pip && pip install .

RUN useradd --create-home appuser && mkdir -p /app/models && chown appuser /app/models
USER appuser

# Bake the embedding and rerank models into the image, so a cold start (the demo
# machine sleeps when idle) loads them from disk instead of downloading ~200 MB.
RUN python -c "from kyb_copilot.config import Settings as S; \
from kyb_copilot.rag.embeddings import FastEmbedEmbedder as E; \
from kyb_copilot.rag.reranking import FastEmbedReranker as R; \
E(S.model_fields['embedding_model'].default, '/app/models'); \
R(S.model_fields['reranker_model'].default, '/app/models')"

EXPOSE 8000
# Apply pending migrations, then serve. Proxy headers: the app runs behind Fly's proxy.
CMD ["sh", "-c", "python -m kyb_copilot.db migrate && exec uvicorn kyb_copilot.api.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips='*'"]
