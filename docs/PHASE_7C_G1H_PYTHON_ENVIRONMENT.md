# G1-H: side-by-side Python environment and rollback procedure (P4)

> **Procedure only. This document authorizes nothing.** G1-H, G1-H.0, G1–G5 and M1 remain **not approved**. Nothing
> here was run against the operational machine: no operational venv was inspected, created, replaced or modified, and
> no server was stopped or restarted. Every step below runs only inside an approved G1-H.0 or G1-H window, by the owner
> or someone the owner names.

Related: `docs/PHASE_7C_G1H_SECURITY_GATE.md` (P1–P10, §8 verification, §9 rollback), `docs/PYTHON_DEPENDENCY_LOCK.md`
(the lock and its verifier), `docs/PHASE_2_2_GATE_REQUESTS.md` (G1-H request template).

## 1. Principles

1. **Never in place.** The new environment is a new directory. The existing venv is not upgraded, repaired, renamed or
   moved. A venv is not relocatable, so the new one is created at its final path.
2. **Never unconstrained.** The new venv is installed only from the reviewed lock at the target commit, with
   `--require-hashes --only-binary :all:`. No `pip install -r requirements.txt` and no `pip install <pkg>`, ever,
   in either direction.
3. **Rollback is a pointer change, not an install.** Returning to the previous runtime means starting the previous
   commit with the previous, untouched venv.
4. **Record before change.** Both manifests and the old venv's fingerprint are recorded before anything is started.
5. **Names, never values.** No step prints `.env` values, tokens, client ids, secrets or session ids.

## 2. Names used below

| Name | Meaning |
| --- | --- |
| `$REPO` | The operational checkout |
| `$OLD_VENV` | The venv the running servers use today (for example `backend/.venv`). **Read-only throughout** |
| `$OLD_COMMIT` | The commit the servers run today, recorded by G1-H.0 |
| `$TARGET` | The full 40-hex G1-H target commit (P1) |
| `$NEW_VENV` | `backend/.venv-g1h-<first 12 hex of $TARGET>`. A new path that must not exist yet |
| `$PY_OLD`, `$PY_NEW` | `$OLD_VENV/bin/python`, `$NEW_VENV/bin/python` |
| `$EVIDENCE` | A private directory outside the repository with the same access restrictions as `.env` |

## 3. G1-H.0 (read-only; needs its own approval)

Record, without changing anything:
- the interpreter: `$PY_OLD -c 'import sys, platform; print(sys.version); print(platform.platform())'`. **G1-H is NO-GO
  for P3** unless this is CPython 3.12 or 3.13 on a target tested or hash-verified in
  `docs/PYTHON_DEPENDENCY_LOCK.md` §3. Intel macOS is unsupported;
- the old manifest: `$PY_OLD -m pip freeze --all > $EVIDENCE/manifest-old.txt`, plus its SHA-256;
- the old venv's fingerprint: SHA-256 over the sorted per-file SHA-256 list of `$OLD_VENV`, excluding `__pycache__`
  and `*.pyc`, since running Python writes bytecode;
- `$PY_OLD -c 'import importlib.metadata as m; print(m.version("mcp"))'`. The reviewed target needs exactly 2.3.0.
  The old value is recorded, not changed;
- free disk space for a second venv (about 150 MB).

## 4. Build the new environment (inside the approved G1-H window, before stopping anything)

The servers keep running on `$OLD_VENV` throughout this section.

1. Check out `$TARGET` **without** touching `$OLD_VENV`. The owner chooses how: either a separate `git worktree` at
   `$TARGET`, or the existing checkout. The second choice changes the code the old processes would load on their
   next start, so it must happen only after §6 step 1 has recorded `$OLD_COMMIT`. **Only** the lock files and
   verifier of `$TARGET` are used below.
2. Confirm that `$NEW_VENV` does not exist. Create it with the **same interpreter family** the G1-H.0 record names:
   `python3.1x -m venv "$NEW_VENV"`.
3. Bootstrap pip from its lock: `$PY_NEW -m pip install --require-hashes --only-binary :all: -r
   backend/requirements-bootstrap.lock.txt`.
4. Install the **runtime** lock only: `$PY_NEW -m pip install --require-hashes --only-binary :all: -r
   backend/requirements.lock.txt`. Do not install the development lock into the operational venv.
5. Record `$PY_NEW -m pip freeze --all > $EVIDENCE/manifest-new.txt` and its SHA-256, and
   `diff $EVIDENCE/manifest-old.txt $EVIDENCE/manifest-new.txt > $EVIDENCE/manifest-diff.txt`. The diff goes into the
   G1-H record.

## 5. Verify the new environment offline (before it serves anything)

All from `$REPO` at `$TARGET`. None of these reads `.env`, opens a socket, writes a store or contacts Cominty:

| Check | Command | Pass |
| --- | --- | --- |
| Lock consistency | `$PY_NEW scripts/verify_python_env.py check-locks` | `check-locks: PASS` |
| Installed equals lock | `$PY_NEW scripts/verify_python_env.py installed --lock backend/requirements.lock.txt` | `installed: PASS` |
| Dependency graph | `$PY_NEW -m pip check` | `No broken requirements found.` |
| Served app builds | `$PY_NEW scripts/verify_python_env.py smoke-mcp` | `mcp: 2.3.0`, `tools: 11`, `unauthenticated_status: 401`, `PASS` |
| Advisories | `pip-audit --path <$NEW_VENV site-packages>`, from a separate audit venv built from `backend/requirements-audit.lock.txt` | no known vulnerabilities |
| Old venv untouched | fingerprint of `$OLD_VENV`, recomputed | equals the G1-H.0 value |

Any failure is a halt (§8). The old servers are still running, and nothing has to be undone except deleting
`$NEW_VENV` (owner's choice).

## 6. Switch (the G1-H restart itself; per the G1-H approval)

1. Record `$OLD_COMMIT`, the old process command lines (names only) and start times.
2. Stop both processes.
3. Start both from `$REPO` at `$TARGET` with **`$NEW_VENV` interpreters**, the existing `.env` and
   `CLOUDPILOT_CITATION_LEDGER` unset or `0`:
   `cd backend && $NEW_VENV/bin/uvicorn app.api:app --host 127.0.0.1 --port 8000 --env-file ../.env`, and
   `cd backend && $NEW_VENV/bin/python -m app.mcp_server --env-file ../.env`.
4. Run `docs/PHASE_7C_G1H_SECURITY_GATE.md` §8. Its OAuth action happens only if the G1-H approval names it.

## 7. Rollback

**Triggers:** `docs/PHASE_7C_G1H_SECURITY_GATE.md` §9, plus any §5 failure discovered late, or an `mcp` version other
than 2.3.0 in the new venv.

1. Stop both processes.
2. Return the code to `$OLD_COMMIT`. With a worktree, use the original checkout; otherwise run
   `git checkout $OLD_COMMIT`.
3. Start both from **`$OLD_VENV`**, with the same command lines as recorded in §6 step 1. **No install of any kind.**
4. Confirm that the `$OLD_VENV` fingerprint and `pip freeze --all` still equal the G1-H.0 record.
5. Re-run gate §8 checks 2, 4 and 6 against the old behaviour.
6. Keep `$NEW_VENV` for diagnosis. Deleting it is a separate owner decision.

If `$OLD_VENV` was damaged after all (fingerprint mismatch), **halt**: do not rebuild it from `requirements.txt`. An
unconstrained rebuild would not recreate the previous runtime (R-2). Recreating it from `manifest-old.txt` is a new,
separately approved action. Its pins carry no hashes, so it is weaker evidence.

## 8. Halt conditions (stop, do not start anything new, report to the owner)

- `$NEW_VENV` already exists, or there is not enough disk for it.
- The interpreter or platform is not a tested or hash-verified target (`docs/PYTHON_DEPENDENCY_LOCK.md` §3).
- Any install step needs a source build, an extra index, a URL, or a package or hash that is not in the lock.
- `check-locks`, `installed`, `pip check`, `smoke-mcp` or `pip-audit` fails, or `mcp` is not exactly 2.3.0.
- The `$OLD_VENV` fingerprint or manifest changed at any point.
- Anyone proposes an in-place upgrade, an unconstrained install or `--force-reinstall` into `$OLD_VENV`.
- Any G1-H NO-GO rule (`docs/PHASE_7C_G1H_SECURITY_GATE.md` §6.1) holds.

## 9. Offline rehearsal performed (disposable venvs only, 2026-11-16)

The mechanics of §3–§7 were rehearsed in a scratch directory on CPython 3.12.3 (Linux x86_64), never near an
operational path:
- "Previous" venv: built the legacy, unconstrained way from `backend/requirements.txt`. It resolved `httpx2` and
  `httpcore2` 2.16.1 and kept the bundled `pip 24.0`: a live example of R-2.
- Manifest and fingerprint recorded. New venv built beside it from the bootstrap and runtime locks.
- §5 checks all PASS. Manifest diff: exactly the three lines above.
- Rollback: `smoke-mcp` run from the previous venv with no install. Its fingerprint and `pip freeze --all` were
  unchanged.

This rehearses the procedure. It is **not** evidence about the operational machine. P4 still needs the G1-H.0
record of `$OLD_VENV`, and P7 needs its own backup and restore rehearsal.
