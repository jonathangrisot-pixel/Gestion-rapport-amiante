# Worker de traitement PDF en continu (PyMuPDF + OCR Tesseract + Claude optionnel).
# Optionnel : par défaut le traitement tourne directement sur Vercel (apps/web/api/pipeline_tick.py).
# À construire depuis la racine du dépôt :
#   docker build -f apps/worker/Dockerfile -t amiante-worker .
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TESSDATA_PREFIX=/usr/share/tesseract-ocr/5/tessdata

RUN apt-get update \
 && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-fra \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY apps/worker/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY apps/web/worker ./worker

CMD ["python", "-m", "worker.main"]
