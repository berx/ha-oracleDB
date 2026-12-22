-- After HA_ORACLE_EXPORT has created HA_STATE_EVENT, connect as ADMIN and run.
-- The account owns its internal table and can continue writing without these grants.
REVOKE CREATE TABLE FROM HA_ORACLE_EXPORT;
REVOKE CREATE VIEW FROM HA_ORACLE_EXPORT;
