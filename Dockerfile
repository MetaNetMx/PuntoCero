FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app

COPY requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt
COPY app.py auth.py private_mcp.py ratelimit.py supabase-ca.crt ./
COPY static ./static
COPY start-hosted.sh .

# El proceso no necesita privilegios de root; si una dependencia se ve comprometida, el daño queda acotado.
RUN sed -i 's/\r$//' start-hosted.sh && useradd --system --no-create-home puntocero
USER puntocero

CMD ["sh", "./start-hosted.sh"]
