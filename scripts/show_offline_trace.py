"""Print a sanitized local trace for a fully mocked investigation. No network call."""
import json
import asyncio
import os
import sys
import tempfile
import types
import uuid
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

import cominty_sdk
from opentelemetry import context as otel_context
from cominty_sdk import Message, MessageStatus, events
from fastapi.testclient import TestClient
from app import api, store, telemetry, trace_correlation
from app.mcp_server import mcp


def event(name, status, data, number):
    return events.parse_event({"id": f"{number}-0", "correlation_id": number, "at": "2026-10-29T12:00:00Z",
                               "status": status, "name": name, "data": data})


class MockRun:
    thread = types.SimpleNamespace(id="mock-thread")
    message_id = uuid.UUID("6f1c2d3e-0000-4000-8000-000000000001")

    def __aiter__(self):
        async def generate():
            calls = [("get_incident", {"incident_id": "INC-1042"}),
                     ("assess_remediation", {"incident_id": "INC-1042", "target_release": "v2.4.0"}),
                     ("propose_rollback", {"incident_id": "INC-1042", "target_release": "v2.4.0",
                                           "reason": "synthetic timeout evidence"})]
            for number, (name, arguments) in enumerate(calls, 1):
                yield event("tool_call", "running", {"name": name, "description": "mocked local tool"}, number)
                # Emulate an inbound MCP request with no propagated W3C context.
                token = otel_context.attach(otel_context.Context())
                try:
                    await mcp.call_tool(name, arguments)
                finally:
                    otel_context.detach(token)
                yield event("tool_call", "success", {"name": name, "description": "mocked local tool"}, number)
            yield event("result", "success", {"reply": "synthetic result", "cost": {
                "failed": False, "input_tokens": 1200, "cached_tokens": 0, "output_tokens": 300,
                "input_cost": "0.0090", "output_cost": "0.0033", "total": "0.0123"}}, 4)
        return generate()

    async def result(self):
        return Message.model_validate({"id": str(self.message_id), "thread_id": str(uuid.uuid4()),
                                       "role": "assistant", "content": "fake model body excluded from telemetry",
                                       "error_code": None, "questions": None, "live": False,
                                       "status": MessageStatus.success, "events": None,
                                       "structured_output": None, "files": [], "agent": None})


class MockClient:
    def __init__(self, **_):
        self.chat = types.SimpleNamespace(start=self.start)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return None

    async def start(self, **_):
        return MockRun()


def capture_mocked():
    with tempfile.TemporaryDirectory(prefix="cloudpilot-offline-trace-") as directory:
        env = {"CLOUDPILOT_DB_PATH": str(Path(directory) / "incident.sqlite"),
               "CLOUDPILOT_ADMIN_TOKEN": "mock-owner-token", "COMINTY_API_KEY": "mock-api-key",
               "COMINTY_USER_ID": "user_31HPTBuBvX20xlQNAbvxjOxPbKB", "COMINTY_AGENT_ID": "mock-agent"}
        with patch.dict(os.environ, env), patch.object(cominty_sdk, "AsyncCominty", MockClient):
            exporter = telemetry.configure(enabled=True)
            with TestClient(api.app) as client:
                response = client.post("/api/investigations", headers={"X-Demo-Token": "mock-owner-token"})
                response.raise_for_status()
            # A separate, explicitly synthetic human decision follows the run.
            # The run-end outcome remains a historical observation, not a rewrite.
            proposal_id = store.get_proposals("INC-1042")[0]["id"]
            assert store.decide_proposal(proposal_id, True)["status"] == "approved"
            asyncio.run(mcp.call_tool("execute_approved_rollback", {"proposal_id": proposal_id}))
            asyncio.run(mcp.call_tool("verify_service_health", {}))
            assert store.get_service()["status"] == "healthy"
            projection = trace_correlation.build_projection(exporter.snapshot(), env["CLOUDPILOT_DB_PATH"])
            result = {"mode": "mocked-offline", "outcome": response.json()["outcome"],
                      "spans": exporter.snapshot(), "projection": projection}
            telemetry.disable_for_tests()
            return result


def main():
    print(json.dumps(capture_mocked(), indent=2))


if __name__ == "__main__":
    main()
