# WarEra Trade Tracker — productie-image
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Dependencies eerst (betere build-cache)
COPY requirements.txt .
RUN pip install -r requirements.txt

# App-code (layout: /app/backend + /app/frontend, zoals lokaal)
COPY backend/ ./backend/
COPY frontend/ ./frontend/

# De app importeert modules top-level (config, api.*, ...) en verwacht ../frontend,
# dus draaien vanuit de backend-map.
WORKDIR /app/backend

# SQLite-database staat op een persistent volume (zie DATABASE_PATH).
ENV DATABASE_PATH=/data/warera.db

EXPOSE 8080
# $PORT wordt door het platform (Railway/Fly) gezet; lokaal valt 'ie terug op 8080.
CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port ${PORT:-8080} --proxy-headers --forwarded-allow-ips='*'"]
