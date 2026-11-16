#!/usr/bin/env python3
"""Offline checks for the frozen Python dependency set (R-2, G1-H prerequisite P3).

Three subcommands, none of which contacts a package index, Cominty or an operational server:

  check-locks   Static consistency of backend/requirements*.lock.txt: every entry is an exact, hash-pinned
                index requirement; the bootstrap lock pins only pip; the runtime lock is a subset of the development lock with identical pins and
                hashes; every top-level requirement is locked at a version that satisfies its specifier; and the
                reviewed MCP SDK version is the one the server code accepts.
  installed     The distributions installed in THIS interpreter equal the lock entries whose environment markers
                apply to it (installer tooling such as pip excepted). Run it with the venv's own python.
  smoke-mcp     Builds the served (OAuth) MCP app and the FastAPI app with synthetic settings inside a temporary
                directory, checks the tool list, and sends one unauthenticated request in-process (expects 401).

Uses only the standard library plus `packaging` (or pip's vendored copy), so it runs inside a runtime-only venv.
Prints package names and versions only; never prints environment values, tokens or secrets.
"""
from __future__ import annotations

import argparse
import ast
import json
import os
import re
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
RUNTIME_LOCK = BACKEND / "requirements.lock.txt"
DEV_LOCK = BACKEND / "requirements-dev.lock.txt"
AUDIT_LOCK = BACKEND / "requirements-audit.lock.txt"
BOOTSTRAP_LOCK = BACKEND / "requirements-bootstrap.lock.txt"
# top-level input -> its lock
INPUTS = {
    BACKEND / "requirements.txt": RUNTIME_LOCK,
    BACKEND / "requirements-dev.txt": DEV_LOCK,
    BACKEND / "requirements-audit.txt": AUDIT_LOCK,
    BACKEND / "requirements-bootstrap.txt": BOOTSTRAP_LOCK,
}
# Versions that must never move without a reviewed code change (docs/PYTHON_DEPENDENCY_LOCK.md).
CRITICAL = {"mcp": "2.3.0", "mcp-types": "2.3.0", "cominty-sdk": "1.1.0"}
SDK_GUARDS = ("RAW_ARGUMENT_SDK_VERSIONS", "TOOL_POLICY_SDK_VERSIONS")
# Installer tooling that a fresh venv brings with it; not part of the application lock.
INSTALLER_TOOLS = {"pip"}
EXPECTED_TOOLS = 11

try:  # pragma: no cover - which copy is available depends on the environment
    from packaging.markers import Marker
    from packaging.requirements import Requirement
    from packaging.specifiers import SpecifierSet
    from packaging.version import Version
except ImportError:  # a runtime-only venv has no `packaging`; pip vendors it
    from pip._vendor.packaging.markers import Marker
    from pip._vendor.packaging.requirements import Requirement
    from pip._vendor.packaging.specifiers import SpecifierSet
    from pip._vendor.packaging.version import Version


def normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


@dataclass
class Entry:
    name: str
    version: str
    marker: str | None
    hashes: tuple[str, ...]
    line: int

    def applies(self, environment: dict | None = None) -> bool:
        return self.marker is None or Marker(self.marker).evaluate(environment)


@dataclass
class Lock:
    path: Path
    entries: dict[str, Entry] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)


_PIN = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==([A-Za-z0-9.+!_-]+)\s*(?:;\s*(.+?))?\s*$")
_HASH = re.compile(r"^--hash=sha256:([0-9a-f]{64})$")


def _logical_lines(text: str):
    """Join backslash continuations; drop comments. Yields (first line number, content)."""
    buffer, start = "", 0
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.split(" #", 1)[0].rstrip() if not raw.lstrip().startswith("#") else ""
        if not buffer:
            start = number
        if line.endswith("\\"):
            buffer += line[:-1] + " "
            continue
        buffer += line
        if buffer.strip():
            yield start, buffer.strip()
        buffer = ""
    if buffer.strip():
        yield start, buffer.strip()


def parse_lock(path: Path) -> Lock:
    lock = Lock(path)
    if not path.is_file():
        lock.errors.append(f"{path.name}: missing")
        return lock
    for number, content in _logical_lines(path.read_text(encoding="utf-8")):
        tokens = content.split()
        if tokens[0].startswith("-"):
            # -r, -c, -e, --index-url, --extra-index-url, --find-links, --trusted-host, ... are all refused
            lock.errors.append(f"{path.name}:{number}: option lines are not allowed ({tokens[0].split('=')[0]})")
            continue
        hashes = [t for t in tokens if t.startswith("--hash=")]
        spec = " ".join(t for t in tokens if not t.startswith("--hash="))
        match = _PIN.match(spec)
        if not match:
            lock.errors.append(f"{path.name}:{number}: not an exact 'name==version' index requirement")
            continue
        bad = [h for h in hashes if not _HASH.match(h)]
        if not hashes or bad:
            lock.errors.append(f"{path.name}:{number}: {match[1]} needs one or more --hash=sha256:<64 hex> values")
            continue
        name = normalize(match[1])
        if name in lock.entries:
            lock.errors.append(f"{path.name}:{number}: duplicate entry for {name}")
            continue
        if match[3]:
            try:
                Marker(match[3])
            except Exception:
                lock.errors.append(f"{path.name}:{number}: invalid environment marker for {name}")
                continue
        lock.entries[name] = Entry(name, match[2], match[3], tuple(sorted(h.split(":", 1)[1] for h in hashes)), number)
    if not lock.entries and not lock.errors:
        lock.errors.append(f"{path.name}: no requirements")
    return lock


def top_level_requirements(path: Path) -> list[Requirement]:
    """Requirements declared in an input file, following -r includes."""
    found: list[Requirement] = []
    for _, content in _logical_lines(path.read_text(encoding="utf-8")):
        if content.startswith("-r "):
            found += top_level_requirements(path.parent / content[3:].strip())
        elif not content.startswith("-"):
            found.append(Requirement(content))
    return found


def sdk_guard_versions(source: Path = BACKEND / "app" / "mcp_server.py") -> dict[str, tuple[str, ...]]:
    """Read the reviewed-SDK tuples from the server source without importing it."""
    guards = {}
    for node in ast.parse(source.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            if node.targets[0].id in SDK_GUARDS:
                guards[node.targets[0].id] = tuple(ast.literal_eval(node.value))
    return guards


def check_locks(runtime: Path = RUNTIME_LOCK, dev: Path = DEV_LOCK, audit: Path = AUDIT_LOCK,
                bootstrap: Path = BOOTSTRAP_LOCK,
                inputs: dict[Path, Path] | None = None, server_source: Path = BACKEND / "app" / "mcp_server.py"
                ) -> tuple[list[str], dict]:
    locks = {p: parse_lock(p) for p in (runtime, dev, audit, bootstrap)}
    errors = [e for lock in locks.values() for e in lock.errors]
    rt, dv, au = locks[runtime].entries, locks[dev].entries, locks[audit].entries
    boot = locks[bootstrap].entries

    for name, entry in rt.items():
        other = dv.get(name)
        if other is None:
            errors.append(f"{name}: in the runtime lock but not the development lock")
        elif (other.version, other.hashes, other.marker) != (entry.version, entry.hashes, entry.marker):
            errors.append(f"{name}: runtime and development locks disagree (version, hashes or marker)")

    for name, version in CRITICAL.items():
        for label, entries in (("runtime", rt), ("development", dv)):
            got = entries.get(name)
            if got is None or got.version != version or got.marker is not None:
                errors.append(f"{name}: the {label} lock must pin exactly {version} for every platform")
    guards = sdk_guard_versions(server_source)
    for guard in SDK_GUARDS:
        if guards.get(guard) != (CRITICAL["mcp"],):
            errors.append(f"mcp: {guard} in app/mcp_server.py does not equal the locked version {CRITICAL['mcp']}")

    mapping = inputs if inputs is not None else {k: v for k, v in INPUTS.items() if v in locks}
    for source, lock_path in mapping.items():
        entries = locks[lock_path].entries if lock_path in locks else parse_lock(lock_path).entries
        for requirement in top_level_requirements(source):
            name = normalize(requirement.name)
            if requirement.marker is not None and not requirement.marker.evaluate():
                continue
            got = entries.get(name)
            if got is None:
                errors.append(f"{name}: declared in {source.name} but missing from {lock_path.name}")
            elif not SpecifierSet(str(requirement.specifier)).contains(Version(got.version), prereleases=True):
                errors.append(f"{name}: {lock_path.name} pins {got.version}, outside '{requirement.specifier}' "
                              f"declared in {source.name}")
    for name in ("pip-audit", "pip"):
        if name in rt or name in dv:
            errors.append(f"{name}: tooling must stay out of the application locks")
    if set(boot) != {"pip"}:
        errors.append(f"{bootstrap.name}: must pin pip and nothing else")
    elif "pip" in au and (au["pip"].version, au["pip"].hashes) != (boot["pip"].version, boot["pip"].hashes):
        errors.append("pip: the bootstrap and audit-tool locks disagree")

    linux = {"sys_platform": "linux", "platform_system": "Linux", "platform_python_implementation": "CPython",
             "implementation_name": "cpython", "python_version": "3.12", "python_full_version": "3.12.0"}
    summary = {
        "runtime_entries": len(rt), "development_entries": len(dv), "audit_tool_entries": len(au),
        "bootstrap": {n: e.version for n, e in boot.items()},
        "runtime_on_linux_cpython": sum(e.applies(linux) for e in rt.values()),
        "development_on_linux_cpython": sum(e.applies(linux) for e in dv.values()),
        "platform_gated": sorted(f"{e.name}=={e.version}; {e.marker}" for e in dv.values()
                                 if e.marker and not e.applies(linux)),
        "critical": {name: dv[name].version for name in CRITICAL if name in dv},
    }
    return errors, summary


def installed_distributions() -> dict[str, str]:
    import importlib.metadata as metadata
    found: dict[str, str] = {}
    for dist in metadata.distributions():
        name = dist.metadata.get("Name")
        if name:
            found[normalize(name)] = dist.version
    return found


def check_installed(lock_path: Path, installed: dict[str, str] | None = None,
                    environment: dict | None = None) -> tuple[list[str], dict]:
    lock = parse_lock(lock_path)
    errors = list(lock.errors)
    expected = {n: e.version for n, e in lock.entries.items() if e.applies(environment)}
    actual = installed_distributions() if installed is None else dict(installed)
    for name in INSTALLER_TOOLS:
        if name not in expected:
            actual.pop(name, None)
    for name, version in sorted(expected.items()):
        if name not in actual:
            errors.append(f"missing: {name}=={version}")
        elif actual[name] != version:
            errors.append(f"version mismatch: {name} installed {actual[name]}, locked {version}")
    for name in sorted(set(actual) - set(expected)):
        errors.append(f"not in lock: {name}=={actual[name]}")
    return errors, {"lock": lock_path.name, "expected_here": len(expected), "installed": len(actual),
                    "python": ".".join(map(str, sys.version_info[:3]))}


_SYNTHETIC_CLEARED = ("COMINTY_", "CLOUDPILOT_", "OTEL_")


def smoke_mcp() -> tuple[list[str], dict]:
    """Build the served app with synthetic settings. Every path is inside a fresh temporary directory."""
    import importlib.metadata as metadata
    import secrets

    for key in [k for k in os.environ if k.startswith(_SYNTHETIC_CLEARED)]:
        del os.environ[key]  # never read or echo real settings; this process only
    errors: list[str] = []
    with tempfile.TemporaryDirectory(prefix="cloudpilot-env-smoke-") as tmp:
        os.environ["CLOUDPILOT_DB_PATH"] = str(Path(tmp) / "synthetic.db")
        env = {
            "CLOUDPILOT_MCP_PUBLIC_URL": "http://127.0.0.1:8001",
            "CLOUDPILOT_MCP_OAUTH_CLIENT_ID": "synthetic-operator",
            "CLOUDPILOT_MCP_OAUTH_CLIENT_SECRET": secrets.token_urlsafe(48),
            "CLOUDPILOT_ADMIN_TOKEN": secrets.token_urlsafe(48),
            "CLOUDPILOT_MCP_OAUTH_REDIRECT_URIS": "http://127.0.0.1:9/callback",
            "CLOUDPILOT_MCP_AUTH_DB_PATH": str(Path(tmp) / "synthetic_auth.db"),
        }
        sys.path.insert(0, str(BACKEND))
        cwd = os.getcwd()
        os.chdir(tmp)  # any relative default path lands in the temporary directory
        try:
            import anyio
            from app import api, mcp_server  # noqa: F401  (importing the API proves its dependencies resolve)
            from app.mcp_auth import load_config

            config = load_config(env)
            server = mcp_server.build_server(config)
            tools = sorted(server._tool_manager._tools)
            app = mcp_server.create_http_app(config)
            status = anyio.run(_unauthenticated_post, app)
        finally:
            os.chdir(cwd)
        if len(tools) != EXPECTED_TOOLS:
            errors.append(f"served MCP server registers {len(tools)} tools, expected {EXPECTED_TOOLS}")
        if "decide_proposal" in tools:
            errors.append("decide_proposal must never be an MCP tool")
        if status != 401:
            errors.append(f"unauthenticated POST /mcp returned {status}, expected 401")
        if Path(tmp, "synthetic.db").exists():
            errors.append("building the apps wrote the sandbox database; expected no store writes")
    mcp_version = metadata.version("mcp")
    if mcp_version != CRITICAL["mcp"]:
        errors.append(f"mcp {mcp_version} installed, expected {CRITICAL['mcp']}")
    return errors, {"mcp": mcp_version, "tools": len(tools), "unauthenticated_status": status}


async def _unauthenticated_post(app) -> int:
    """One in-process ASGI request; no socket is opened."""
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).encode()
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "scheme": "http",
             "path": "/mcp", "raw_path": b"/mcp", "query_string": b"", "root_path": "",
             "headers": [(b"host", b"127.0.0.1:8001"), (b"content-type", b"application/json"),
                         (b"accept", b"application/json, text/event-stream"),
                         (b"content-length", str(len(body)).encode())],
             "client": ("127.0.0.1", 50000), "server": ("127.0.0.1", 8001)}
    sent = False
    status: list[int] = []

    async def receive():
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.disconnect"}

    async def send(message):
        if message["type"] == "http.response.start":
            status.append(message["status"])

    await app(scope, receive, send)
    return status[0] if status else 0


def main(argv: list[str] | None = None) -> int:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", help="machine-readable output")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check-locks", parents=[common], help="static consistency of the lock files")
    installed = sub.add_parser("installed", parents=[common], help="installed distributions equal the lock")
    installed.add_argument("--lock", type=Path, required=True)
    sub.add_parser("smoke-mcp", parents=[common], help="build the served MCP app with synthetic settings")
    args = parser.parse_args(argv)

    if args.command == "check-locks":
        errors, summary = check_locks()
    elif args.command == "installed":
        errors, summary = check_installed(args.lock)
    else:
        errors, summary = smoke_mcp()
    result = {"command": args.command, "ok": not errors, "errors": errors, **summary}
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        for key, value in summary.items():
            print(f"{key}: {value}")
        for error in errors:
            print(f"FAIL {error}")
        print(f"{args.command}: {'PASS' if not errors else 'FAIL'}")
    return 0 if not errors else 1


if __name__ == "__main__":
    sys.exit(main())
