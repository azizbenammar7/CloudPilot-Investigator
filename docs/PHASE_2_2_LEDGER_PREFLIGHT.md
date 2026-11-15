# Phase 2.2 milestone 5: offline citation-ledger preflight

**Status:** offline tooling only.
- Running this preflight approves nothing and activates nothing.
- **M1** (ledger activation) and **G1–G5** are not approved.
- The approval request templates are in `docs/PHASE_2_2_GATE_REQUESTS.md`.

## What it answers, and what it never answers

| Question | Answered by |
| --- | --- |
| Is this configuration (and optionally one isolated database) structurally ready for the ledger? | This preflight: **offline readiness** |
| Has the owner authorized activating the ledger or restarting a server? | **Only the owner.** The preflight always reports `operational_approval: BLOCKED / owner_approval_required` and `activation_authorized: false`. |

- A set flag, existing ledger tables or any environment variable never mean "authorized".
- The tool cannot observe approvals, so it does not guess. Approval must be verified separately.

## Commands

```bash
backend/.venv/bin/python scripts/preflight_ledger.py
```

```bash
backend/.venv/bin/python scripts/preflight_ledger.py --json
```

```bash
backend/.venv/bin/python scripts/preflight_ledger.py --inspect-database /secure/offline/isolated-copy.sqlite
```

```bash
backend/.venv/bin/python scripts/preflight_ledger.py --env-file ../.env --expect-commit <40-hex sha>
```

**Modes:**
- **Default (configuration only).** Opens no database.
  - **Variables read:** `CLOUDPILOT_CITATION_LEDGER`, `CLOUDPILOT_DB_PATH` and `CLOUDPILOT_REVIEWER_MODE`, from the
    process environment.
  - **`--env-file`:** reads those three keys from the file alone. Every other line, secrets included, is discarded.
  - **Configured path:** checked only with a `stat`.
- **`--inspect-database PATH`** is the explicit permission to open one database.
  - **How it opens:** SQLite `mode=ro` plus `PRAGMA query_only=ON`. Only `PRAGMA` and `SELECT` statements run.
  - **Missing file:** reported, never created.
  - **Refused names:** `cloudpilot.db` and `mcp_auth.db`, the operational names, are refused without being opened.
    Inspect a copy under another name.
- **`--expect-commit`** blocks unless the checkout is at that commit. It reads `.git` directly; no subprocess.

**Exit status:**
- **0:** offline readiness is `PASS` or `WARN`.
- **1:** `BLOCKED` or `UNVERIFIABLE`.
- **2:** usage error, e.g. a bad `--expect-commit` or an unreadable `--env-file`.

## Checks

| Id | Mode | `PASS` | Other results |
| --- | --- | --- | --- |
| `git_commit` | both | commit identified (and matches `--expect-commit`) | `BLOCKED commit_mismatch`; `UNVERIFIABLE` outside a repository |
| `ledger_flag` | both | `disabled` (unset, empty, `0`) | `WARN enabled` (operational use needs M1); `BLOCKED invalid_value` (value never printed) |
| `database_path` | both | explicit absolute path (shown only as a digest `path_ref`) | `WARN` implicit default or relative; `BLOCKED explicit_path_required` when the flag is on |
| `database_file` | both | configured file exists (`stat` only) | `WARN missing` / `no_configured_path` / `relative_path_not_checked`; `BLOCKED not_a_file` |
| `reviewer_mode` | both | off | `BLOCKED conflicts_with_ledger` (flag on); `WARN` (flag off); `BLOCKED invalid_value` |
| `store_guard_agreement` | both | the preflight's verdict equals `store.ledger_enabled()` | `BLOCKED disagrees` |
| `inspection_scope` | both | `configuration_only` or `explicit_isolated_path` | `WARN inspects_configured_database`; `BLOCKED operational_name_refused` |
| `database_open_read_only` | inspect | opened `mode=ro`, `query_only` confirmed | `BLOCKED missing / not_a_file / empty_file`; `UNVERIFIABLE unreadable / not_sqlite_or_corrupt / open_failed` |
| `database_integrity` | inspect | `PRAGMA quick_check` = ok | `BLOCKED quick_check_failed`; `UNVERIFIABLE corrupt` |
| `audit_table` | inspect | present with the store's columns | `BLOCKED missing / columns_mismatch` |
| `ledger_tables` | inspect | both present (flag on) | `WARN absent` (would be added by M1); `WARN present_flag_not_enabled`; `BLOCKED partial` |
| `ledger_schema` | inspect | columns and full definitions (CHECK, UNIQUE, defaults) equal `store._LEDGER_SCHEMA` | `BLOCKED columns_mismatch / definition_mismatch` |
| `ledger_foreign_keys` | inspect | `runbook_retrievals → audit(id)`, `runbook_retrieval_citations → runbook_retrievals(audit_id)` | `BLOCKED mismatch / referenced_table_missing` |
| `ledger_rows` | inspect | row counts only | `WARN rows_present_flag_not_enabled` |
| `reviewer_database` | inspect | not a reviewer database | `BLOCKED reviewer_database` |
| `database_unmodified` | inspect | file size, mtime, inode, mode and journal siblings unchanged | `BLOCKED changed` |

**Offline readiness** is the worst status: `BLOCKED` > `UNVERIFIABLE` > `WARN` > `PASS`.

## Example output

The database below is synthetic, created by `store.initialize()` with the flag on in a scratch directory:

```text
CloudPilot citation-ledger preflight (offline, read-only; cloudpilot.ledger_preflight/v1)
Mode: database inspection (explicit path). Opened read-only (mode=ro, query_only).
Configuration source: process environment
PASS         git_commit               identified (branch=feat/phase-2-2-ledger-preflight, commit=06469b99…)
WARN         ledger_flag              enabled (operational_use_requires=M1)
PASS         database_path            explicit_absolute (absolute=True, path_ref=h:a1fd8002f13b)
WARN         database_file            missing (note=store.initialize would create it)
PASS         reviewer_mode            off
PASS         store_guard_agreement    agrees (preflight_verdict=enabled, store_verdict=enabled)
PASS         inspection_scope         explicit_isolated_path (path_ref=h:d350c85bd3d1)
PASS         database_open_read_only  read_only (mode=ro, query_only=True)
PASS         database_integrity       ok
PASS         audit_table              present
PASS         ledger_tables            present
PASS         ledger_schema            match
PASS         ledger_foreign_keys      match
PASS         ledger_rows              counted (runbook_retrieval_citations=0, runbook_retrievals=0)
PASS         reviewer_database        not_reviewer
PASS         database_unmodified      unchanged
Offline readiness: WARN (configuration and database)
Operational approval: BLOCKED - owner approval required. M1 and G1-G5 are not approved in the repository record.
  This tool cannot observe or grant approval, and never infers it from environment variables or database state. …
Activation authorized: NO. Deployment authorized: NO.
No network connection, subprocess, Cominty call or database write was made.
```

The default command, with nothing configured, prints the configuration checks only:
- `ledger_flag disabled`;
- `WARN database_path not_configured_implicit_default`;
- `inspection_scope configuration_only (database_opened=False)`;
- offline readiness `WARN`, exit status 0.

## Output contract

The JSON schema is `cloudpilot.ledger_preflight/v1`, with these keys:
- `mode`, `config_source`;
- `checks`: each check has `id`, `status`, `code` and `facts`;
- `offline_readiness`: `status`, `scope`, `blocked`, `unverifiable`, `warnings`;
- `operational_approval`, `activation_authorized` (always `false`);
- `side_effects`, `notes`.

**Never printed:**
- environment values: a flag value or path;
- secrets of any kind: OAuth tokens, API keys, client secrets;
- absolute paths: they appear only as a 12-hex `path_ref` digest;
- session ids, query or document text, database records.

Row counts and the commit are printed. Output is deterministic: no timestamps.

## Evidence that it is read-only (`backend/tests/test_ledger_preflight.py`, 74 tests)

- **Before/after snapshots:** every inspected synthetic database's directory is compared by bytes, mode and mtime.
  Missing files are never created.
- **Connection spy:** exactly one connection, `file:…?mode=ro` with `uri=True`. `PRAGMA query_only=ON` is the first
  statement, and only `PRAGMA` and `SELECT` follow.
- **Default mode:** fails the test if any connection is opened.
- **Store writers:** `store.initialize`, `conn`, `reset_sandbox`, `record_runbook_search` and `load_provenance_scope`
  are patched to fail.
- **Sockets and processes:** `connect`, `subprocess` and `os.system`/`exec`/`kill` are patched to fail.
- **Source scan:** no `subprocess`, `urllib`, `socket`, `.env` loader, `executescript`, `mode=rw` or tunnel reference.
- **Live-demo preflight:** the hash of `scripts/preflight.py` is pinned, and it is never imported or run.
- **Sabotage:** 21 controls were weakened one at a time in temporary copies, and every one was caught. Among them:
  writable `mode=rwc`, a dropped `query_only`, an accidental `initialize`, approval read from environment variables,
  an echoed flag value, a printed path, unchecked foreign keys or definitions, a corrupt database passing, and
  `BLOCKED` exiting 0.

## Limitations

- **Structure, not behaviour.** It does not prove that recording works on a given server. That is covered by the
  milestone 2 tests, and live recording needs M1 and G1.
- **No dirty-tree check.** The working-tree state is not checked, because that would need `git` as a subprocess.
  `--expect-commit` checks `HEAD` only.
- **A live database can change.** If an operator points it at a live file under another name, `mode=ro` still never
  writes, but the result describes one moment. The supported practice is to inspect a backup copy.
- **Approval is out of scope.** The "not approved" record is fixed text from this milestone. Owner approval is
  verified outside the tool.
