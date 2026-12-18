FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY scripts ./scripts
COPY main.py ./

# Single-run job: `docker run --rm -e API_KEY=... <image>` or
# `docker run --rm -e API_KEY=... <image> main.py` both run main.py once
# and exit with its status code (0 on success).
ENTRYPOINT ["python", "-u"]
CMD ["main.py"]
