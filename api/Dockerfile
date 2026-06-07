FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir psycopg2-binary

WORKDIR /app
COPY server.py /app/server.py

EXPOSE 8080

CMD ["python", "/app/server.py"]
