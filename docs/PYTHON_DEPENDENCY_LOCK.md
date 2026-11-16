# Frozen Python dependencies (R-2; G1-H prerequisite P3)

> **This document authorizes nothing.** It describes lock files, CI checks and an offline verification. G1-H, G1–G5
> and M1 remain **not approved**. No operational environment was inspected, installed into or restarted to produce it.

## 1. Why

Review finding R-2 (`docs/PHASE_2_2_RELEASE_READINESS_REVIEW.md`): only `cominty-sdk` and `mcp` were exact, and every
other backend dependency was a range. An install resolved whatever was newest that day, not the set that was tested.
This is not hypothetical. On 2026-11-16 an unconstrained resolve of `backend/requirements-dev.txt` picked
`httpx2==2.16.1` and `httpcore2==2.16.1`, which are not the tested `2.16.0`. A venv created by Ubuntu's Python 3.12.3
also brings `pip==24.0`, which is affected by PYSEC-2026-3721.

## 2. Files

| File | Role | Entries |
| --- | --- | --- |
| `backend/requirements.txt` | Top-level **runtime** specification, hand-edited (unchanged by this work) | 5 |
| `backend/requirements-dev.txt` | Runtime + test tools (`pytest`, `httpx`), hand-edited (unchanged) | 2 + `-r` |
| `backend/requirements.lock.txt` | **Runtime lock**: what the API and the MCP server need. G1-H installs this one | 45 (43 on Linux/macOS CPython) |
| `backend/requirements-dev.lock.txt` | **Development lock**: runtime + tests and offline evaluations. CI installs this one | 51 (48 on Linux/macOS CPython) |
| `backend/requirements-audit.txt` / `.lock.txt` | `pip-audit==2.10.1` and its dependencies, for CI. Installed into **its own** venv, never into the application environment | 1 / 29 |
| `backend/requirements-bootstrap.txt` / `.lock.txt` | `pip==26.3` only. Installed first into every new venv, because `ensurepip` can ship an outdated, vulnerable pip | 1 / 1 |
| `scripts/lock_python_deps.sh` | Regenerates the four locks (keeping existing pins), or `--check`s that they reproduce | — |
| `scripts/verify_python_env.py` | Offline verifier: `check-locks`, `installed --lock`, `smoke-mcp` (§4) | — |
| `backend/tests/test_python_dependency_lock.py` | Tests for the verifier, including tamper cases, and the served-app smoke test | 23 tests |

`backend/requirements-embed.txt` (the optional offline neural runtime) is unchanged. It was already hash-pinned, and it
stays out of every lock.

Every lock entry is `name==version` with one or more `--hash=sha256:` values. Only the default index (PyPI) is used:
no URLs, no `-e`, no extra index. The universal resolution keeps environment markers, so **one lock serves Python 3.12
and 3.13** (§3).

### What is locked and how it was derived

The pins are not a `pip freeze` of a working environment. They were derived from evidence, then checked against it:

1. **Evidence:** the GitHub Actions `python-tests` job for PR #40 (2026-11-15, CPython 3.12.16, job 132972837613)
   logged its `Successfully installed …` line: **48 packages**. Every key version equals the independent review's
   tested set (`mcp 2.3.0`, `mcp-types 2.3.0`, `cominty-sdk 1.1.0`, `fastapi 0.163.1`, `starlette 1.10.0`,
   `uvicorn 0.54.0`, `pydantic 2.14.3`, `opentelemetry-sdk 1.45.2`, `httpx 0.28.1`, `pytest 9.2.0`). The review's own
   48-package manifest was kept in its workspace and is **not** in the repository, so it could not be compared line by
   line. The CI log is the recoverable record.
2. **Resolution:** `uv 0.11.32`, `uv pip compile --universal --python-version 3.12 --generate-hashes`, with those 48
   pins as **constraints**. The resolver had to reproduce them. It did, for Python 3.12 and 3.13 (the two outputs differ
   only in one annotation comment).
3. **Platform-gated additions:** the universal resolution also lists three entries that never install on Linux or
   macOS. They are not part of the tested set: `colorama==0.4.6` and `pywin32==312` (`sys_platform == 'win32'`), and
   `httpx2-jsfetch==1.0` (`sys_platform == 'emscripten'`). Windows and emscripten are **unsupported and untested**.
4. **Runtime split:** the runtime lock was resolved from `requirements.txt` with the development lock as a constraint,
   so shared packages are identical (checked by `check-locks`). The runtime lock leaves out `pytest`, `pluggy`,
   `iniconfig`, `packaging` and `pygments` (and `colorama`).
5. **Audit tool:** `pip-audit==2.10.1` was resolved with the 29 versions the same CI job installed for it as
   constraints.
6. **Reproducibility:** with the generated files in place and no constraint file, `scripts/lock_python_deps.sh --check`
   re-resolves all four locks from the index and gets **byte-identical** files.

## 3. Portability and its limits

| Target | Status (2026-11-16) |
| --- | --- |
| CPython 3.12.3 and 3.13.18, Linux x86_64 (glibc) | **Installed and tested**: hash-checked, wheels-only install; full backend suite; evaluations (§5) |
| CPython 3.12 and 3.13, GitHub `ubuntu-latest` / `ubuntu-24.04` | Exercised by CI on this PR (`python-tests`, `python-lock (3.12)`, `python-lock (3.13)`, `trace-explorer-browser`) |
| CPython 3.12 and 3.13, macOS arm64 (11+) | All 48 wheels **downloaded and hash-verified** (`pip download --require-hashes --only-binary :all: --platform macosx_14_0_arm64`). **Not installed or executed** |
| CPython 3.12 and 3.13, Linux aarch64 (manylinux) | All 48 wheels downloaded and hash-verified. **Not installed or executed** |
| macOS x86_64 (Intel) | **Not supported.** `cryptography==50.0.2` has no wheel for uv's default Intel-macOS target, so a wheels-only install fails closed |
| Windows, emscripten, PyPy, free-threaded CPython, Python ≤ 3.11 or ≥ 3.14 | **Not supported, not tested** |

Further limits:
- **The operational machine's OS, architecture and Python version are unknown** (G1-H P5). Until the approved
  read-only pre-check (G1-H.0) records them, the lock is not known to install there. If it is not one of the tested or
  hash-verified targets above, G1-H is NO-GO for P3.
- **Wheels only.** Installs use `--only-binary :all:`, so no package build code runs at install time. A missing wheel
  fails the install. Nothing silently compiles.
- **Hashes cover all files of each pinned version that the index served on 2026-11-16.** Should the index later add a
  wheel to an existing version, `--check` would show a new hash. Existing hashes never change.
- **The installer is not locked by the application locks.** `pip==26.3` comes from the bootstrap lock. Whichever
  installer runs, `--require-hashes` makes it install exactly the locked files or fail.
- **The Python interpreter and system libraries are not locked.** Wheels bundle their native code (for example,
  `cryptography` bundles OpenSSL), but the interpreter's own `ssl` and `sqlite3` come from the host. The review recorded
  SQLite library 3.45.1.

## 4. Verification commands

From the repository root, with the target venv's own interpreter (`$PY`):

```bash
"$PY" -m pip install --require-hashes --only-binary :all: -r backend/requirements-bootstrap.lock.txt
```

```bash
"$PY" -m pip install --require-hashes --only-binary :all: -r backend/requirements.lock.txt   # or requirements-dev.lock.txt
```

```bash
"$PY" scripts/verify_python_env.py check-locks
```

```bash
"$PY" scripts/verify_python_env.py installed --lock backend/requirements.lock.txt
```

```bash
"$PY" -m pip check
```

```bash
"$PY" scripts/verify_python_env.py smoke-mcp
```

- `check-locks` covers every lock. Each entry is exact and hashed, with no options or URLs. The runtime lock is a
  subset of the development lock, with identical versions, hashes and markers. `mcp` and `mcp-types` are exactly 2.3.0
  and `cominty-sdk` exactly 1.1.0, for every platform. `RAW_ARGUMENT_SDK_VERSIONS` and `TOOL_POLICY_SDK_VERSIONS` in
  `app/mcp_server.py` equal the locked `mcp`. Every top-level requirement is locked at a version inside its declared
  range. Tooling (`pip`, `pip-audit`) stays out of the application locks. The bootstrap lock pins only pip, identical
  to the audit lock's pip.
- `installed` requires the interpreter's installed distributions to **equal** the lock entries whose markers apply to
  it: nothing missing, nothing extra, no other version. The only exception is the venv's own `pip`.
- `smoke-mcp` clears `COMINTY_*`, `CLOUDPILOT_*` and `OTEL_*` in its own process and works in a temporary directory.
  It builds the served OAuth MCP app with synthetic settings, imports the FastAPI app, checks for 11 tools without
  `decide_proposal`, and sends one in-process unauthenticated `POST /mcp`, which must return 401. No socket is opened
  and no store is written. It never reads `.env`.
- Security audit: `pip-audit` from its own venv (CI step "Audit Python dependencies"). It audits all four lock files
  with `--disable-pip --require-hashes -r`, and the installed environments with `--path`.

## 5. Results (2026-11-16, clean clone of this branch)

See the PR description for the run record. Summary:

| Check | CPython 3.12.3 | CPython 3.13.18 |
| --- | --- | --- |
| Runtime lock, hash-checked, wheels-only install | PASS (43 + pip) | PASS (43 + pip) |
| `installed` / `pip check` / `smoke-mcp` (runtime-only venv) | PASS / PASS / PASS (11 tools, 401) | PASS / PASS / PASS |
| Development lock install, `installed`, `pip check` | PASS (48 + pip) | PASS (48 + pip) |
| `pip-audit` (four locks, both installed venvs, audit venv) | no known vulnerabilities | no known vulnerabilities |

## 6. Changing a dependency

1. Edit the input (`requirements*.txt`). Never hand-edit a `.lock.txt`.
2. Run `scripts/lock_python_deps.sh` (needs uv 0.11.32 and index access). Existing pins are kept, so only what the
   input change requires moves.
3. Review the lock diff package by package, especially new packages, removed packages and new hashes.
4. An `mcp` change also needs the SDK review named in `app/mcp_server.py` (`RAW_ARGUMENT_SDK_VERSIONS`,
   `TOOL_POLICY_SDK_VERSIONS`). `check-locks` fails until both agree. A `cominty-sdk` change needs the vendor-fact check
   in `docs/COMINTY_SETUP.md`.
5. Re-run §4 and the full verification on Python 3.12 and 3.13.
6. A lock change moves the G1-H target commit (P1). P2 must then be re-run on the new target.

## 7. Security review

| # | Topic | Assessment |
| --- | --- | --- |
| 1 | Reproducibility across Python versions | One universal lock. The 3.12 and 3.13 resolutions are pin-identical. Both versions were installed and fully tested on Linux x86_64. CI covers both (`python-lock` matrix) |
| 2 | Supply-chain integrity | SHA-256 hashes for every distribution; `--require-hashes`; wheels only (no build code at install); PyPI only; option lines and URLs refused by `check-locks`. Not covered: PyPI account compromise **before** 2026-11-16 (the hashes pin whatever was published then); no signature or attestation verification |
| 3 | MCP SDK compatibility | `mcp==2.3.0` and `mcp-types==2.3.0` are exact for all platforms. `check-locks` ties them to the server's SDK guards, and the served server still refuses any other version at start-up |
| 4 | Runtime vs test isolation | The runtime lock has no test tools. A runtime-only venv builds both apps (`smoke-mcp`) on 3.12 and 3.13, so nothing the servers need is missing. `pip-audit` lives in its own venv |
| 5 | Accidental upgrades | Hash-checked installs cannot pick another version. `lock_python_deps.sh` keeps existing pins. `check-locks` catches runtime/dev drift and out-of-range pins. `installed` catches extra or missing packages |
| 6 | Advisories | `pip-audit` 2.10.1: no known vulnerabilities in the four locks or the installed venvs (2026-11-16). The vulnerable `pip 24.0` from `ensurepip` is replaced by the bootstrap lock's `pip 26.3`. Advisory databases change, and CI re-audits on every push |
| 7 | Rollback reliability | The previous venv is kept untouched and its manifest recorded. Rollback runs it, with no install (`docs/PHASE_7C_G1H_PYTHON_ENVIRONMENT.md`). Rehearsed on disposable venvs |
| 8 | CI/local consistency | CI and the documented local setup use the same install commands and the same verifier. `CLOUDPILOT_REQUIRE_LOCKED_ENV=1` makes the suite fail if its own environment differs from the development lock |
| 9 | Dependency-graph changes | Versus the tested set: none on Linux/macOS (48 = 48). New top-level pins: none. The three win32/emscripten entries are platform-gated additions only |
| 10 | Portability | §3. Intel macOS and Windows are unsupported. macOS arm64 and Linux aarch64 are hash-verified but not executed. The operational platform is unknown until G1-H.0 |

CI does **not** re-resolve against the live index: that would make builds depend on index changes. Installs cannot
drift, because hashes are required. `scripts/lock_python_deps.sh --check` is the manual re-resolution check for
PRs that change a lock.
