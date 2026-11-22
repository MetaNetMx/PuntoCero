FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app

COPY requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt
COPY app.py auth.py private_mcp.py supabase-ca.crt ./
COPY static ./static
COPY start-hosted.sh .

CMD ["sh", "./start-hosted.sh"]
