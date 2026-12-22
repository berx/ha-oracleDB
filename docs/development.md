# Developer and maintainer notes

This document is for contributors. End-user setup instructions are in the repository [README](../README.md); architecture and product decisions are in [architecture.md](architecture.md), the delivery plan is in [plan.md](plan.md), and deployment/rollback details are in [deployment.md](deployment.md).

## Repository layout

- `custom_components/oracle_state_exporter/` — Home Assistant custom integration source.
- `oracle/` — one-time schema-user grants, table DDL, and privilege revocation.
- `docs/` — architecture, implementation plan, deployment notes, and this maintainer guide.
- `hacs.json` and `custom_components/oracle_state_exporter/manifest.json` — Marketplace package metadata. Marketplace publication requires a public GitHub repository; the current private repository is installed manually.

## Development environment

Target Home Assistant 2026.12 and Python 3.14.2 or newer. Use a disposable Linux/WSL2 environment or CI for Home Assistant Core development. Do not use the production Green as a test runner. Keep its Recorder on its existing database.

The system Python does not have pytest or Home Assistant installed. A project-local `.venv` was created with `uv`, containing Home Assistant 2026.12.0, `pytest-homeassistant` 2026.12.0, and `python-oracledb` 26.2.0. The official HA pytest plugin cannot run under native Windows because it imports the Linux-only `fcntl` module. WSL is present but failed to start in this session with “A specified logon session does not exist,” so HA fixture tests still need Linux/WSL or CI. The local SQLcl executable also fails at launch because Java cannot read the configured GraalVM security properties file; the connected SQLcl tool is available separately. Do not work around these issues by changing machine-wide permissions without diagnosing the local installations first.

## Validation levels

1. **Static checks:** compile the integration source, parse its JSON metadata/translations, and run `git diff --check`.
2. **Automated integration checks:** add unit tests for event conversion, filtering, queue behavior, diagnostics redaction, and retry accounting. Use `pytest-homeassistant` at the same version as Home Assistant 2026.12 and mock `write_batch`; these tests must not require an Oracle instance. The tests can run in GitHub Actions for this private repository if Actions is enabled, or in a repaired local Linux/WSL2 environment.
3. **Isolated Home Assistant load check:** install the integration into a temporary Home Assistant Core configuration under Linux/WSL2 or CI. Confirm the config flow and lifecycle while keeping Recorder on the temporary instance's default SQLite database.
4. **Database smoke check:** after the user provisions a non-production Autonomous Database, use the saved SQLcl connection for schema inspection and, only when authorized, a small write/read check. Never use the production Green for an unapproved test.
5. **Production rollout:** only after the user explicitly requests it, prepare a current backup, the exact files and actions, and a rollback plan before changing the Green.

The current suite covers entity filtering, attribute policies, timestamp/state conversion, numeric parsing, diagnostics privacy, and the public database-view SQL contract. The config-entry lifecycle test still needs the Home Assistant pytest plugin on Linux/WSL or CI. Keep verification results and any failure diagnostics in the plan or handoff notes; do not include passwords, wallet files, entity states, attributes, or database connection strings in repository artifacts.

## Running static checks

From the repository root in PowerShell:

```powershell
python -m compileall -q custom_components/oracle_state_exporter
python -m json.tool custom_components/oracle_state_exporter/manifest.json
python -m json.tool custom_components/oracle_state_exporter/translations/en.json
python -m json.tool hacs.json
git diff --check
```

These commands check Python syntax, JSON formatting, and whitespace. They do not prove Home Assistant API compatibility or database connectivity.

## Running tests with uv

The test dependencies are pinned in `requirements_test.txt`. On Linux or WSL, from the repository root:

```bash
uv venv --python 3.14 .venv
uv pip install --python .venv/bin/python -r requirements_test.txt
uv run --python .venv/bin/python pytest
```

On Windows, the pure exporter and diagnostics tests can be run with the HA plugin auto-load disabled:

```powershell
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = '1'
.\.venv\Scripts\python.exe -m pytest -p pytest_asyncio.plugin tests\test_exporter.py tests\test_diagnostics.py tests\test_db.py
```

This Windows command does not run `tests/test_integration.py`; that uses Home Assistant's fixture plugin and must run on Linux/WSL or CI.

## Release versioning

The Home Assistant manifest and `const.py` both declare the integration version; keep them aligned. The version appears in the startup log and downloadable diagnostics. Record user-visible changes in the root [CHANGELOG](../CHANGELOG.md). The Oracle status row tracks the integration release separately from its integer database schema version. Update its release value in a database migration/release script whenever a release is rolled out; increment the schema number only when the database contract or objects change.

## Licensing and reuse

The repository is Apache License 2.0. Home Assistant Core code is Apache 2.0 and may be adapted if the applicable copyright and attribution notices are preserved, the derivative is marked as modified, and the reuse is recorded in [architecture.md](architecture.md). Prefer using the `python-oracledb` driver rather than retaining unused third-party clients. Check each dependency's license separately. Link to Home Assistant documentation instead of copying its CC BY-NC-SA prose.
