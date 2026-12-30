FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

RUN apt-get update && apt-get install -y --no-install-recommends \
      ffmpeg \
      libpq5 \
      curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY pyproject.toml ./
COPY migrations ./migrations
COPY mehfil ./mehfil

RUN pip install --upgrade pip && pip install .

RUN mkdir -p /data/media /watch_inbox

EXPOSE 8000

CMD ["uvicorn", "mehfil.api.app:app", "--host", "0.0.0.0", "--port", "8000"]
