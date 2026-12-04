FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64 AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && groupadd --system bot \
    && useradd --system --gid bot --home-dir /app --no-create-home bot

COPY SongLinkBot.py config.py clients.py handlers.py resolver.py cache.py scheduling.py log_setup.py ./
COPY WelcomeMessage.md WelcomeMessageShort.md ./
USER bot

FROM base AS test
COPY tests ./tests
RUN python -m unittest discover -s tests -q

FROM base AS runtime
ENTRYPOINT ["python", "/app/SongLinkBot.py"]
