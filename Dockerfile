# STAR WARS on Fly.io (or any Docker host): the dashboard, the scheduler and
# the runs - collecting, reading PDFs, rendering card news with Chromium - in
# one always-on container.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

WORKDIR /app

# libatomic1: Playwright's driver needs it; Noto fonts: Korean and emoji the
# cards' own fonts do not cover.
RUN apt-get update \
 && apt-get install -y --no-install-recommends libatomic1 fonts-noto-cjk fonts-noto-color-emoji \
 && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install -r requirements.txt \
 && python -m playwright install --with-deps chromium \
 && rm -rf /var/lib/apt/lists/*

COPY . .

EXPOSE 8080
# One process, so exactly one scheduler; runs happen in its threads.
CMD ["gunicorn", "-w", "1", "--threads", "8", "--timeout", "120", "--graceful-timeout", "30", "-b", "0.0.0.0:8080", "wsgi:app"]
