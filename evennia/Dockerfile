FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        build-essential \
        gettext \
        libffi-dev \
        libjpeg-dev \
        libssl-dev \
        procps \
        zlib1g-dev \
    && pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir "evennia[extra]" psycopg2-binary \
    && apt-get purge -y --auto-remove build-essential \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /usr/src/game

COPY entrypoint.sh /usr/local/bin/llm-mud-entrypoint.sh
RUN chmod +x /usr/local/bin/llm-mud-entrypoint.sh

EXPOSE 4000 4001 4002

ENTRYPOINT ["/usr/local/bin/llm-mud-entrypoint.sh"]
