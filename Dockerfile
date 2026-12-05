FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080 \
    AUDIO_DIR=/tmp/muzakir-audio \
    MUZAKIR_VIDEO_DIR=/tmp/muzakir-video \
    MUZAKIR_MOTION=none \
    MUZAKIR_FPS=15 \
    MUZAKIR_MAX_SECTIONS=5

RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg libraqm0 curl ca-certificates \
    tesseract-ocr tesseract-ocr-ara tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Cairo font for the video module: fetch the variable font and cut static weights
RUN mkdir -p assets/fonts && curl -sSL -o /tmp/cv.ttf "https://raw.githubusercontent.com/google/fonts/main/ofl/cairo/Cairo%5Bslnt%2Cwght%5D.ttf" \
    && for w in 400:Regular 600:SemiBold 700:Bold; do python -m fontTools.varLib.instancer /tmp/cv.ttf wght=${w%%:*} slnt=0 -o assets/fonts/Cairo-${w##*:}.ttf -q; done \
    && rm /tmp/cv.ttf

COPY . .
RUN mkdir -p static && (mv static/static/video.js static/video.js 2>/dev/null; mv static/static/slides.js static/slides.js 2>/dev/null; rm -rf static/static; true) && mv index.html style.css app.js static/ \
    && chmod -R g+rwX /app && mkdir -p /tmp/muzakir-audio /tmp/muzakir-video && chmod -R 777 /tmp/muzakir-audio /tmp/muzakir-video

EXPOSE 8080
CMD ["sh", "-c", "uvicorn app:app --host 0.0.0.0 --port ${PORT}"]
