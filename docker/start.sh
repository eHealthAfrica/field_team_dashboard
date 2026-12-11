#!/bin/sh
# Refresh the data every hour in the background, then start the server.
# refresh.py tries Kobo (needs KOBO_TOKEN or kobo_token) with a time limit,
# falls back to the public dashboard's copy, and records the outcome in
# $DATA_DIR/fetch_status.json (readable at /api/fetch-status).
(
  while true; do
    python3 /app/docker/refresh.py || echo "data refresh failed - keeping the last data"
    sleep 3600
  done
) &
exec node /app/server/index.js
