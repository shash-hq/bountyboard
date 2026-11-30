# Development and test image: the dev lockfile, hash-checked. Production runs on Render (render.yaml).
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1
# git: every report file records the commit it was produced from, and repro-before uses a worktree.
RUN apt-get update && apt-get install --yes --no-install-recommends make git && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements-dev.lock ./
RUN pip install --require-hashes -r requirements-dev.lock
# /app itself must be writable too (coverage writes its data file there).
RUN useradd --create-home app && chown app /app
COPY --chown=app . .
USER app
CMD ["python", "manage.py", "runserver", "0.0.0.0:8000"]
