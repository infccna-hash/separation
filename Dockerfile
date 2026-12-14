FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 SEPARATION_MODE=server
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY static ./static

# data/ (database, uploads, exports, settings) lives in a volume
RUN useradd --create-home --uid 1000 sep && mkdir -p /app/data && chown -R sep /app
USER sep
VOLUME ["/app/data"]
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
