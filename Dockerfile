# Raise API.
#
# Slim rather than alpine: psycopg builds against glibc, and the binary wheel we
# pin (`psycopg[binary]`) has no musl build, so alpine would fall back to
# compiling from source.
FROM python:3.13-slim AS base

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TZ=UTC

WORKDIR /app

# Dependencies first, so a code change does not reinstall them.
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY alembic.ini ./
COPY alembic ./alembic
COPY app ./app
COPY scripts ./scripts

# Runs unprivileged. The app writes nothing to disk: attachments go to S3 and
# logs go to stdout.
RUN useradd --create-home --uid 10001 raise && chown -R raise:raise /app
USER raise

EXPOSE 8000

# Migrations run at start rather than in the image build, because the database
# is not reachable at build time. `alembic upgrade head` is idempotent, so a
# restart or a second replica is harmless.
# chmod here as well as in git: Git on Windows does not reliably carry the
# executable bit, and without it the container dies with "permission denied"
# before a single line of the entrypoint runs.
COPY --chown=raise:raise docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
USER root
RUN chmod 755 /usr/local/bin/docker-entrypoint.sh
USER raise
ENTRYPOINT ["/usr/local/bin/docker-entrypoint.sh"]
CMD ["uvicorn", "app.main:create_app", "--factory", \
     "--host", "0.0.0.0", "--port", "8000", \
     "--proxy-headers", "--forwarded-allow-ips", "*"]
