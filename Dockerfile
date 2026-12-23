FROM node:22-slim AS web
WORKDIR /web
COPY frontend/package*.json ./
RUN npm ci
COPY frontend .
RUN npm run build

FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends build-essential cmake pkg-config libtesseract-dev libleptonica-dev libglib2.0-0 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
# rapidocr also installs the desktop build of OpenCV, which needs a display library. Keep only the headless one.
RUN grep -v '^pgserver' requirements.txt > r.txt && pip install --no-cache-dir -r r.txt \
 && pip uninstall -y opencv-python opencv-python-headless \
 && pip install --no-cache-dir --no-deps $(grep '^opencv-python-headless' requirements.txt) && python -c "import cv2, rapidocr_onnxruntime"
COPY backend backend
COPY scripts scripts
COPY --from=web /web/dist frontend/dist
RUN useradd -m app && mkdir -p data models && chown -R app data models
USER app
ENV PYTHONPATH=/app/backend
CMD ["uvicorn", "app.api:app", "--host", "0.0.0.0", "--port", "8000"]
