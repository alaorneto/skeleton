-- Run as an authorized database operator against a NEW selected database.
-- Passwords are set separately with psql \password, never committed here.
-- This script does not create databases or overwrite existing data.
DO $roles$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='skeleton_owner') THEN
        CREATE ROLE skeleton_owner LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE BYPASSRLS;
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='skeleton_runtime') THEN
        CREATE ROLE skeleton_runtime LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='skeleton_audit_writer') THEN
        CREATE ROLE skeleton_audit_writer NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
    END IF;
    -- Followers of the deployment agent in a cluster (#678): only the coordination schema below.
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='skeleton_agent') THEN
        CREATE ROLE skeleton_agent LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
    END IF;
END
$roles$;
DO $db_privs$
DECLARE
    db_name text := current_database();
BEGIN
    EXECUTE format('REVOKE CONNECT, TEMP ON DATABASE %I FROM PUBLIC', db_name);
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO skeleton_owner, skeleton_runtime, skeleton_agent', db_name);
END
$db_privs$;
CREATE SCHEMA IF NOT EXISTS skeleton AUTHORIZATION skeleton_owner;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
REVOKE ALL ON SCHEMA skeleton FROM PUBLIC;
GRANT USAGE ON SCHEMA skeleton TO skeleton_runtime, skeleton_audit_writer;
-- Reviewed migrations transfer SECURITY DEFINER functions to the audit writer.
-- Runtime must NEVER be a member of either privileged role.
GRANT skeleton_audit_writer TO skeleton_owner;
ALTER ROLE skeleton_owner SET search_path TO skeleton, public, pg_temp;
ALTER ROLE skeleton_runtime SET search_path TO skeleton, public, pg_temp;
-- Coordination of the deployment agents of a cluster (#678): the primary's lock row, the nodes and
-- the rollout phases. Owned by the owner (the candidates create the tables); the followers read and
-- report through skeleton_agent; the runtime role never sees it.
CREATE SCHEMA IF NOT EXISTS skeleton_deploy AUTHORIZATION skeleton_owner;
REVOKE ALL ON SCHEMA skeleton_deploy FROM PUBLIC;
GRANT USAGE ON SCHEMA skeleton_deploy TO skeleton_agent;
ALTER ROLE skeleton_agent SET search_path TO skeleton_deploy, pg_temp;
-- Bounded waits for the application and follower agent roles (#318, #923): a stuck transaction no
-- longer blocks web, worker, scheduler or agent heartbeats without limit. The owner migrates and restores without them.
ALTER ROLE skeleton_runtime SET lock_timeout = '10s';
ALTER ROLE skeleton_runtime SET idle_in_transaction_session_timeout = '60s';
ALTER ROLE skeleton_agent SET lock_timeout = '10s';
ALTER ROLE skeleton_agent SET idle_in_transaction_session_timeout = '60s';
-- All table grants/policies are installed by reviewed migrations, not blanket DML.
-- With an external continuous backup (#683), let the owner mark restore points:
-- GRANT EXECUTE ON FUNCTION pg_create_restore_point(text) TO skeleton_owner;
-- Text search (#180, #181): pg_trgm makes the reference picker tolerate typos. It is optional
-- (a trusted contrib extension, absent from some builds); without it the picker matches
-- prefixes and the full-text search, which needs no extension, keeps working.
DO $trgm$
BEGIN
    IF EXISTS (SELECT FROM pg_available_extensions WHERE name = 'pg_trgm') THEN
        CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA public;
    END IF;
END
$trgm$;
