FROM python:3.12-slim

ARG APP_UID=1000
ARG APP_GID=1000

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HOME=/home/bondagent

WORKDIR /app

COPY pyproject.toml README.md ./
COPY bond_agent ./bond_agent
COPY certs ./certs
COPY scripts ./scripts
# Список эмитентов радара: API подписывает им архив новостей в «Мониторинге».
COPY radar/manifest.json ./radar/manifest.json
COPY mobile_api.py ./

RUN python -m pip install --upgrade pip \
    && python -m pip install . \
    && mkdir -p /app/data /app/radar-state /home/bondagent/.cache \
    && chown -R "${APP_UID}:${APP_GID}" /app /home/bondagent

USER ${APP_UID}:${APP_GID}

EXPOSE 8090

HEALTHCHECK --interval=15s --timeout=5s --start-period=30s --retries=5 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8090/v1/health', timeout=3)"

CMD ["uvicorn", "mobile_api:app", "--host", "0.0.0.0", "--port", "8090"]
