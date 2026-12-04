FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080 \
    AUDIO_DIR=/tmp/muzakir-audio

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN mkdir -p static && mv index.html style.css app.js static/ \
    && chmod -R g+rwX /app && mkdir -p /tmp/muzakir-audio && chmod -R 777 /tmp/muzakir-audio

EXPOSE 8080
CMD ["sh", "-c", "uvicorn app:app --host 0.0.0.0 --port ${PORT}"]
