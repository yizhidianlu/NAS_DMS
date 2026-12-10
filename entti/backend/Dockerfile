FROM python:3.12-slim

# ffmpeg/ffprobe 用于视频质检与缩略图
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg \
 && rm -rf /var/lib/apt/lists/*

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    TZ=Asia/Shanghai \
    ENTTI_INBOX_DIR=/inbox \
    ENTTI_VIDEOS_DIR=/videos \
    ENTTI_DATA_DIR=/data \
    ENTTI_EXPORT_DIR=/export \
    ENTTI_FORM_SCHEMA=/app/form-schema/form_v9.16.json

WORKDIR /app

COPY backend/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/app ./app
COPY form-schema ./form-schema

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
