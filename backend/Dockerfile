FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app/backend
COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/ /app/backend/
COPY data/ /app/data/
RUN useradd -m twiggy && chown -R twiggy /app
USER twiggy
EXPOSE 8000
# migrate -> ingest (idempotent) -> serve
CMD ["sh", "-c", "alembic upgrade head && python -m app.ingest ${TWIGGY_INGEST_FLAGS:-} && uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers"]
