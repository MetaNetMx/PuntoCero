FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PUNTOCERO_DB_PATH=/data/puntocero.sqlite3
WORKDIR /app

COPY requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt
COPY app.py .
COPY static ./static
COPY start-hosted.sh .

CMD ["sh", "./start-hosted.sh"]
