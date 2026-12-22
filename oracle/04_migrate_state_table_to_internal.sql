-- Run once as HA_ORACLE_EXPORT on an existing installation of the original schema.
-- This preserves the table data, indexes, and constraints while freeing the public
-- name HA_STATE_EVENT for a view. Check row count and dependencies before running.
ALTER TABLE HA_STATE_EVENT RENAME TO HA_STATE_EVENT_INTERNAL;

CREATE OR REPLACE VIEW HA_STATE_EVENT AS
SELECT EVENT_ID,
       EVENT_TIME,
       ENTITY_ID,
       OLD_STATE,
       NEW_STATE,
       NUMERIC_STATE,
       ATTRIBUTES,
       ATTRIBUTES_TRUNCATED
FROM HA_STATE_EVENT_INTERNAL;
