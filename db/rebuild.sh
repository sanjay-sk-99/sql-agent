#!/usr/bin/env bash
# Rebuild hrdb from nothing. Safe to run repeatedly.
set -euo pipefail
cd "$(dirname "$0")/.."
psql -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname='hrdb'" | grep -q 1 || createdb hrdb
for f in db/001_schema.sql db/002_roles.sql db/003_seed.sql; do
  echo "  applying $f"
  psql -d hrdb -v ON_ERROR_STOP=1 -q -f "$f"
done
echo "hrdb rebuilt."
