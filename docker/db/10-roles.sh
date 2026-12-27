#!/bin/sh
# Runs once, when the data directory is empty.
set -eu
psql -v ON_ERROR_STOP=1 -v loader_pw="$LOADER_PASSWORD" -v api_pw="$API_DB_PASSWORD" \
  -U "$POSTGRES_USER" -d "$POSTGRES_DB" <<'SQL'
CREATE ROLE loader   LOGIN PASSWORD :'loader_pw' NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
CREATE ROLE api_user LOGIN PASSWORD :'api_pw'    NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
SQL
psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -f /bootstrap/schemas.sql
