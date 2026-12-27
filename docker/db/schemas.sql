-- Per-database setup, needs a superuser. Also used by the test fixtures.
REVOKE ALL ON SCHEMA public FROM PUBLIC;
CREATE SCHEMA ops AUTHORIZATION loader;
CREATE SCHEMA warehouse AUTHORIZATION loader;
GRANT USAGE ON SCHEMA ops, warehouse TO api_user;
