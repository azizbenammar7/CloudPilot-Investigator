"""R-2 / G1-H prerequisite P3: the frozen Python dependency set and its offline verifier.

Everything here is offline. No package index, Cominty endpoint or operational server is contacted; the smoke test
builds the served MCP app with synthetic settings in a temporary directory, in a subprocess.
"""
import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
SCRIPT = ROOT / "scripts" / "verify_python_env.py"

spec = importlib.util.spec_from_file_location("verify_python_env", SCRIPT)
venv_check = importlib.util.module_from_spec(spec)
sys.modules.setdefault("verify_python_env", venv_check)  # dataclasses resolve their module through sys.modules
spec.loader.exec_module(venv_check)

LINUX = {"sys_platform": "linux", "platform_system": "Linux", "platform_python_implementation": "CPython",
         "implementation_name": "cpython", "python_version": "3.12", "python_full_version": "3.12.3",
         "os_name": "posix", "platform_machine": "x86_64", "platform_release": "", "platform_version": "",
         "implementation_version": "3.12.3", "extra": ""}
H1, H2 = "a" * 64, "b" * 64


def _copy_locks(tmp_path):
    for name in ("requirements.lock.txt", "requirements-dev.lock.txt", "requirements-audit.lock.txt",
                 "requirements-bootstrap.lock.txt", "requirements.txt", "requirements-dev.txt",
                 "requirements-audit.txt", "requirements-bootstrap.txt"):
        shutil.copy(BACKEND / name, tmp_path / name)
    shutil.copy(BACKEND / "app" / "mcp_server.py", tmp_path / "mcp_server.py")
    return tmp_path


def _check(tmp_path):
    return venv_check.check_locks(
        tmp_path / "requirements.lock.txt", tmp_path / "requirements-dev.lock.txt",
        tmp_path / "requirements-audit.lock.txt", tmp_path / "requirements-bootstrap.lock.txt",
        inputs={tmp_path / "requirements.txt": tmp_path / "requirements.lock.txt",
                tmp_path / "requirements-dev.txt": tmp_path / "requirements-dev.lock.txt",
                tmp_path / "requirements-audit.txt": tmp_path / "requirements-audit.lock.txt",
                tmp_path / "requirements-bootstrap.txt": tmp_path / "requirements-bootstrap.lock.txt"},
        server_source=tmp_path / "mcp_server.py")


def _rewrite(path, old, new):
    text = path.read_text()
    assert old in text
    path.write_text(text.replace(old, new, 1))


# --- the checked-in locks --------------------------------------------------------------------------------------

def test_checked_in_locks_are_consistent():
    errors, summary = venv_check.check_locks()
    assert errors == []
    assert summary["critical"] == {"mcp": "2.3.0", "mcp-types": "2.3.0", "cominty-sdk": "1.1.0"}
    # 48 packages on Linux/macOS CPython: the set CI installed and the release review tested (2026-11-15)
    assert summary["development_on_linux_cpython"] == 48
    assert summary["runtime_on_linux_cpython"] == 43


def test_test_tooling_stays_out_of_the_runtime_lock():
    runtime = venv_check.parse_lock(venv_check.RUNTIME_LOCK).entries
    dev = venv_check.parse_lock(venv_check.DEV_LOCK).entries
    assert {"pytest", "pluggy", "iniconfig"} <= set(dev)
    assert not {"pytest", "pluggy", "iniconfig", "pip-audit"} & set(runtime)
    assert "pip-audit" not in dev
    assert "pip-audit" in venv_check.parse_lock(venv_check.AUDIT_LOCK).entries


def test_server_sdk_guards_match_the_locked_mcp_version():
    guards = venv_check.sdk_guard_versions()
    assert guards == {"RAW_ARGUMENT_SDK_VERSIONS": ("2.3.0",), "TOOL_POLICY_SDK_VERSIONS": ("2.3.0",)}


def test_every_lock_entry_is_hash_pinned():
    for path in (venv_check.RUNTIME_LOCK, venv_check.DEV_LOCK, venv_check.AUDIT_LOCK, venv_check.BOOTSTRAP_LOCK):
        lock = venv_check.parse_lock(path)
        assert lock.errors == []
        assert all(entry.hashes for entry in lock.entries.values())


# --- tampering is detected -------------------------------------------------------------------------------------

def test_copied_locks_pass_before_tampering(tmp_path):
    assert _check(_copy_locks(tmp_path))[0] == []


@pytest.mark.parametrize("line, message", [
    ("--extra-index-url https://packages.example.invalid/simple\n", "option lines are not allowed"),
    ("--index-url https://packages.example.invalid/simple\n", "option lines are not allowed"),
    ("-e ./somewhere\n", "option lines are not allowed"),
    (f"left-pad @ https://example.invalid/left_pad-1.0.tar.gz --hash=sha256:{H1}\n", "not an exact"),
    (f"left-pad>=1.0 --hash=sha256:{H1}\n", "not an exact"),
    ("left-pad==1.0\n", "needs one or more --hash"),
    ("left-pad==1.0 --hash=md5:abc\n", "needs one or more --hash"),
])
def test_unsafe_lock_lines_are_refused(tmp_path, line, message):
    _copy_locks(tmp_path)
    with open(tmp_path / "requirements-dev.lock.txt", "a") as handle:
        handle.write(line)
    errors, _ = _check(tmp_path)
    assert any(message in error for error in errors), errors


def test_duplicate_entries_are_refused(tmp_path):
    _copy_locks(tmp_path)
    with open(tmp_path / "requirements-dev.lock.txt", "a") as handle:
        handle.write(f"anyio==4.16.0 --hash=sha256:{H1}\n")
    assert any("duplicate entry for anyio" in e for e in _check(tmp_path)[0])


def test_runtime_and_development_pins_must_agree(tmp_path):
    _copy_locks(tmp_path)
    _rewrite(tmp_path / "requirements.lock.txt", "starlette==1.10.0", "starlette==1.10.1")
    errors, _ = _check(tmp_path)
    assert any("starlette: runtime and development locks disagree" in e for e in errors)


def test_a_silent_mcp_upgrade_is_refused(tmp_path):
    _copy_locks(tmp_path)
    for name in ("requirements.lock.txt", "requirements-dev.lock.txt"):
        _rewrite(tmp_path / name, "\nmcp==2.3.0", "\nmcp==2.4.0")
    errors, _ = _check(tmp_path)
    assert any("mcp: the runtime lock must pin exactly 2.3.0" in e for e in errors)
    assert any("mcp: the development lock must pin exactly 2.3.0" in e for e in errors)


def test_an_sdk_guard_change_without_a_lock_change_is_refused(tmp_path):
    _copy_locks(tmp_path)
    _rewrite(tmp_path / "mcp_server.py", 'TOOL_POLICY_SDK_VERSIONS = ("2.3.0",)', 'TOOL_POLICY_SDK_VERSIONS = ("2.4.0",)')
    assert any("TOOL_POLICY_SDK_VERSIONS" in e for e in _check(tmp_path)[0])


def test_a_new_top_level_requirement_must_be_locked(tmp_path):
    _copy_locks(tmp_path)
    with open(tmp_path / "requirements.txt", "a") as handle:
        handle.write("left-pad>=1\n")
    assert any("left-pad: declared in requirements.txt but missing" in e for e in _check(tmp_path)[0])


def test_a_lock_outside_the_declared_range_is_refused(tmp_path):
    _copy_locks(tmp_path)
    _rewrite(tmp_path / "requirements.txt", "fastapi>=0.115,<1", "fastapi>=0.200,<1")
    assert any("fastapi: requirements.lock.txt pins 0.163.1, outside" in e for e in _check(tmp_path)[0])


def test_ci_tooling_in_the_application_lock_is_refused(tmp_path):
    _copy_locks(tmp_path)
    with open(tmp_path / "requirements-dev.lock.txt", "a") as handle:
        handle.write(f"pip-audit==2.10.1 --hash=sha256:{H1}\n")
    assert any("pip-audit: tooling must stay out" in e for e in _check(tmp_path)[0])


def test_bootstrap_lock_pins_only_a_patched_pip(tmp_path):
    _, summary = venv_check.check_locks()
    assert summary["bootstrap"] == {"pip": "26.3"}  # ensurepip in Ubuntu 3.12.3 ships 24.0 (PYSEC-2026-3721)
    _copy_locks(tmp_path)
    with open(tmp_path / "requirements-bootstrap.lock.txt", "a") as handle:
        handle.write(f"setuptools==80.0 --hash=sha256:{H1}\n")
    assert any("must pin pip and nothing else" in e for e in _check(tmp_path)[0])


# --- installed environment ------------------------------------------------------------------------------------

def _tiny_lock(tmp_path):
    path = tmp_path / "tiny.lock.txt"
    path.write_text(
        "# comment\n"
        f"alpha==1.0 \\\n    --hash=sha256:{H1} \\\n    --hash=sha256:{H2}\n"
        f"beta==2.0 ; sys_platform == 'win32' --hash=sha256:{H1}\n"
        f"gamma==3.0 ; sys_platform != 'win32' --hash=sha256:{H2}\n")
    return path


def test_installed_environment_must_equal_the_applicable_lock_entries(tmp_path):
    lock = _tiny_lock(tmp_path)
    ok, summary = venv_check.check_installed(lock, {"alpha": "1.0", "gamma": "3.0", "pip": "26.3"}, LINUX)
    assert ok == [] and summary["expected_here"] == 2
    errors, _ = venv_check.check_installed(lock, {"alpha": "1.1", "delta": "0.1"}, LINUX)
    assert "version mismatch: alpha installed 1.1, locked 1.0" in errors
    assert "missing: gamma==3.0" in errors
    assert "not in lock: delta==0.1" in errors
    windows = {**LINUX, "sys_platform": "win32"}
    assert venv_check.check_installed(lock, {"alpha": "1.0", "beta": "2.0"}, windows)[0] == []


def test_this_test_environment_matches_the_development_lock():
    """CI and the documented local setup install from the development lock; anything else is drift."""
    if os.environ.get("CLOUDPILOT_REQUIRE_LOCKED_ENV") != "1":
        pytest.skip("set CLOUDPILOT_REQUIRE_LOCKED_ENV=1 in an environment installed from requirements-dev.lock.txt")
    errors, _ = venv_check.check_installed(venv_check.DEV_LOCK)
    assert errors == []


# --- served app smoke test (synthetic settings, subprocess) --------------------------------------------------

def test_served_mcp_app_builds_with_synthetic_settings(tmp_path):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("COMINTY_", "CLOUDPILOT_", "OTEL_"))}
    result = subprocess.run([sys.executable, str(SCRIPT), "smoke-mcp", "--json"], cwd=tmp_path, env=env,
                            capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
    assert '"tools": 11' in result.stdout and '"unauthenticated_status": 401' in result.stdout
    assert list(tmp_path.iterdir()) == []
