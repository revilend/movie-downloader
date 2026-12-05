FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

WORKDIR /app

# libatomic1 kerak: Playwright ichidagi node drayveri usiz ishga tushmaydi
# (xato: error while loading shared libraries: libatomic.so.1)
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        libatomic1 \
        ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./
RUN pip install -r requirements.txt \
    && python -m playwright install --with-deps chromium \
    && rm -rf /var/lib/apt/lists/*

COPY bot ./bot
COPY tests ./tests
COPY run.py ./

RUN mkdir -p /app/data/jobs

CMD ["python", "run.py"]
