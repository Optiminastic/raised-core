#!/bin/sh
# Applies migrations, then hands over to the command.
#
# Migrations run here rather than in the image build because the database is
# not reachable at build time. `alembic upgrade head` is idempotent, so a
# restart is harmless. A failure stops the container rather than starting an
# API against a schema it does not match.
set -e

echo "Applying database migrations..."
alembic upgrade head

exec "$@"
