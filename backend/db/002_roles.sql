-- Two roles. hr_owner (the superuser running migrations) never runs generated SQL.
-- sql_agent is the ONLY role that executes LLM-generated queries.

-- Idempotent: a role with dependent privileges cannot be dropped.
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'sql_agent') THEN
    CREATE ROLE sql_agent LOGIN PASSWORD 'agent-sql-101';
  END IF;
END $$;

GRANT CONNECT ON DATABASE hrdb TO sql_agent;
GRANT USAGE  ON SCHEMA hr TO sql_agent;
GRANT SELECT ON ALL TABLES IN SCHEMA hr TO sql_agent;
ALTER DEFAULT PRIVILEGES IN SCHEMA hr GRANT SELECT ON TABLES TO sql_agent;

-- No write surface anywhere else.
REVOKE ALL ON SCHEMA public FROM sql_agent;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
REVOKE CREATE ON DATABASE hrdb FROM PUBLIC;

-- Layer 3: limits that hold even against a valid read-only query.
ALTER ROLE sql_agent SET statement_timeout = '10s';
ALTER ROLE sql_agent SET idle_in_transaction_session_timeout = '15s';
ALTER ROLE sql_agent SET default_transaction_read_only = on;
ALTER ROLE sql_agent SET search_path = hr, pg_catalog;
