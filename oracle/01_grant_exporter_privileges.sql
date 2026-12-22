-- First create HA_ORACLE_EXPORT in Autonomous Database's Database Users UI.
-- Set its strong unique password in the UI so the secret is not saved in this SQL.
-- Then run once in the SQL worksheet as ADMIN.
-- Keep the quota modest because this database also hosts other playgrounds.
GRANT CREATE SESSION, CREATE TABLE, CREATE VIEW TO HA_ORACLE_EXPORT;
ALTER USER HA_ORACLE_EXPORT QUOTA 1G ON DATA;
