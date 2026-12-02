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
    && chown -R app:app /app

USER app
STOPSIGNAL SIGTERM

CMD ["python", "-m", "bot.main"]
