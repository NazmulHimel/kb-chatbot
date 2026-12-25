#!/bin/sh
# Bring the database up to date, then serve. A failed migration stops the container.
set -eu

python -m alembic upgrade head

# One process only: locks, jobs, the scheduler and the rate limits live in its memory.
# Open answer streams get 10 seconds to end when the container stops.
exec python -m uvicorn kbbot.main:create_app --factory \
    --host 0.0.0.0 --port 8000 --workers 1 --timeout-graceful-shutdown 10
