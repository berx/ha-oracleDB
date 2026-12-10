-- After HA_ORACLE_EXPORT has created HA_STATE_EVENT, connect as ADMIN and run.
-- The account owns its table and can continue inserting rows without this grant.
REVOKE CREATE TABLE FROM HA_ORACLE_EXPORT;
-- CREATE VIEW is also unnecessary for the exporter. If you granted it to this
-- account separately, revoke it with the following statement:
-- REVOKE CREATE VIEW FROM HA_ORACLE_EXPORT;
