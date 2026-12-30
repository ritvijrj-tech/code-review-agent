FROM python:3.11-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential git \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Pre-download model weights at build time so the first request isn't slow.
RUN python -c "\
from src.models.review_generator import get_review_generator; get_review_generator(); \
from src.models.code_embedder import get_code_embedder; get_code_embedder()"

EXPOSE 8010
CMD ["uvicorn", "src.api.main:app", "--host", "0.0.0.0", "--port", "8010"]
