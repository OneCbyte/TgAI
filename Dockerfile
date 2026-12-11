FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
COPY config-example.py ./config.py

RUN useradd --create-home --uid 10001 app \
    && chmod +x scripts/run_bot.sh scripts/run_worker.sh scripts/run_migrate.sh \
    && chown -R app:app /app

USER app
STOPSIGNAL SIGTERM

CMD ["python", "-m", "bot.main"]
