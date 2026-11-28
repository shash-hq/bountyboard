# Development and test image: the dev lockfile, hash-checked. Production runs on Render (render.yaml).
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1
RUN apt-get update && apt-get install --yes --no-install-recommends make && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.lock requirements-dev.lock ./
RUN pip install --require-hashes -r requirements-dev.lock
COPY . .

RUN useradd --create-home app && chown -R app /app
USER app
CMD ["python", "manage.py", "runserver", "0.0.0.0:8000"]
