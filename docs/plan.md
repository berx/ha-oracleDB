# Work plan and handoff

## Current status

- [x] Inspect repository and applicable parent `AGENTS.md`.
- [x] Choose v1 boundaries, schema, privacy defaults, delivery behavior, and initial Oracle tier.
- [x] Implement the first custom integration slice and account/schema provisioning notes.
- [x] Review Home Assistant event and config-flow patterns and confirm the pinned python-oracledb release supports current Python and Linux architectures.
- [x] Separate the end-user README from developer/architecture notes and add private-repository installation guidance.
- [x] Add an HA diagnostics download with persisted aggregate delivery counters; no event payloads are persisted for diagnostics.
- [x] Add pure exporter, diagnostics, and public-view SQL tests; seven pass in the isolated Windows test environment with the Home Assistant pytest plugin disabled.
- [x] Set the integration release version to `0.1.0`; expose it in Home Assistant logs and diagnostics, add a changelog, and define an Oracle release/schema status view.
- [x] Register integration release `0.1.0` and schema version `1` as `READY` in the user's Oracle database; verified through `HA_ORACLE_EXPORT_STATUS`.
- [ ] Run the Home Assistant fixture/lifecycle test on Linux/WSL or Linux CI. The official pytest plugin currently fails on Windows because `fcntl` is unavailable, and WSL launch still fails in this session.
- [x] Inspect the user-provisioned database through the saved exporter connection. It reports Oracle AI Database 26ai (`23.26.4.1.0`); `HA_STATE_EVENT` is a valid, insertable view over `HA_STATE_EVENT_INTERNAL`. A rollback-only `MERGE` smoke check succeeded through the view and left no row behind.
- [ ] Revoke `CREATE TABLE` and `CREATE VIEW` from `HA_ORACLE_EXPORT` after setup. The integration requires only `CREATE SESSION` after provisioning. No smoke-test rows remain in the database.
- [ ] Before any Home Assistant Green change, get the user's explicit request and prepare a current backup and rollback plan. Database creation is user-operated through the OCI web frontend.

## Work packages

| Package      | Files                                                                      | Status              | Handoff                                                                                                                                                                 |
| ------------ | -------------------------------------------------------------------------- | ------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Architecture | `README.md`, `docs/architecture.md`, `docs/development.md`, `docs/plan.md` | Complete for v1     | Public setup guide separated from maintainer notes; ATP preference, shared database, dedicated user, quota boundary, and data policy documented.                        |
| Integration  | `custom_components/oracle_state_exporter/`                                 | First slice written | Config flow checks connection and the public view; writer batches bounded events through the view; diagnostics provide safe persisted counters. The isolated HA load check remains. |
| Oracle setup | `oracle/`                                                                  | First slice written | Dedicated schema-user setup, native JSON table DDL, bounded quota, and privilege revocation.                                                                            |
| Deployment   | `docs/deployment.md`                                                       | Draft complete      | Manual setup and rollback; production use only by explicit request.                                                                                                     |

## Small iterations

1. Build the first integration slice and schema scripts.
2. Review sources and API/version assumptions without connecting to production.
3. Add deployment steps for the selected Oracle connection mode when the database has been provisioned.
4. Any validation on the production Green is a separately authorized activity; prepare the exact files, backup, and rollback first.

The system Python has no pytest, so an ignored project-local `.venv` was built with `uv`; seven pure tests pass there. The Home Assistant test plugin needs Linux/WSL because its import fails on Windows. A second WSL launch attempt returned “A specified logon session does not exist.” The local SQLcl executable also cannot read its configured GraalVM security file, but the connected SQLcl tool works. See [development.md](development.md) for the non-production validation route. Never use the production Green for disruptive checks without the user's explicit request and a prepared backup/rollback plan.
