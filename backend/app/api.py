"""CloudPilot HTTP API. Real agent execution exclusively through Cominty."""
import asyncio
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Header, Depends
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from . import store

log = logging.getLogger("cloudpilot")
# One agent run at a time: protects Cominty credits from double clicks and keeps runs ordered.
_agent_lock = asyncio.Lock()


@asynccontextmanager
async def lifespan(_: FastAPI):
    store.initialize()
    yield


app = FastAPI(title="CloudPilot AI", version="0.1.0", lifespan=lifespan)
origins = [s.strip() for s in os.getenv("CLOUDPILOT_CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",") if s.strip()]
app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["GET", "POST"], allow_headers=["X-Demo-Token", "Content-Type"])


def require_admin(x_demo_token: str | None = Header(default=None)):
    import secrets
    configured = os.getenv("CLOUDPILOT_ADMIN_TOKEN")
    if not configured:
        raise HTTPException(503, "Administrator action token not configured")
    if not x_demo_token or not secrets.compare_digest(x_demo_token, configured):
        raise HTTPException(403, "Administrator token required")


class Decision(BaseModel):
    approve: bool


class ProposalInput(BaseModel):
    incident_id: str = "INC-1042"
    target_release: str = "v2.4.0"
    reason: str = Field(min_length=1, max_length=2000)


@app.get("/api/health")
def health():
    return {"status":"ok", "agent_configured": bool(os.getenv("COMINTY_API_KEY") and os.getenv("COMINTY_USER_ID") and os.getenv("COMINTY_AGENT_ID"))}


@app.get("/api/dashboard")
def dashboard():
    return {"incident":store.get_incident(), "service":store.get_service(), "metrics":store.get_metrics(),
            "logs":store.get_logs(), "deployments":store.get_deployments(),
            "proposals":store.get_proposals(), "audit":store.audit_log(),
            "latest_run":store.latest_agent_run()}


@app.post("/api/proposals/{proposal_id}/decision", dependencies=[Depends(require_admin)])
def decision(proposal_id: str, payload: Decision):
    response = store.decide_proposal(proposal_id, payload.approve)
    if "error" in response:
        raise HTTPException(409, response["error"])
    return response


@app.post("/api/reset", dependencies=[Depends(require_admin)])
def reset():
    return store.reset_sandbox()


# This endpoint is for deterministic HTTP-level tests, not an agent action. Protected.
# Agents must use the MCP version of propose_rollback for the challenge.
@app.post("/api/test/proposal", dependencies=[Depends(require_admin)])
def test_proposal(payload: ProposalInput):
    response = store.propose_rollback(payload.incident_id,payload.target_release,payload.reason,actor="local-test")
    if "error" in response:
        raise HTTPException(409,response["error"])
    return response


def _trace_entry(event, events) -> dict | None:
    if isinstance(event,events.ToolCall):
        detail = event.data.error if event.status == "error" else event.data.message
        return {"kind":"tool","name":event.data.name,"status":str(event.status),
                "description":event.data.description,"detail":(detail or "")[:500]}
    if isinstance(event,events.LlmStep):
        return {"kind":"thinking_step","description":event.data.description}
    return None


async def _run_agent(thread_id: str | None):
    api_key = os.getenv("COMINTY_API_KEY")
    user_id = os.getenv("COMINTY_USER_ID")
    agent_id = os.getenv("COMINTY_AGENT_ID")
    if not all((api_key,user_id,agent_id)):
        raise HTTPException(503,"Missing COMINTY_API_KEY, COMINTY_USER_ID or COMINTY_AGENT_ID")
    try:
        from cominty_sdk import AsyncCominty, ComintyError, MessageStatus, events
    except ImportError as exc:
        raise HTTPException(503,"Install backend/requirements.txt for cominty-sdk") from exc
    kind = "continue" if thread_id else "investigate"
    if thread_id:
        prompt = (
            "The human reviewer has made a decision about the pending rollback proposal for incident INC-1042. "
            "Use the tools to check proposal status, execute the approved rollback ONLY if approved, "
            "then verify service health. If rejected, do not execute anything. Report the observed tool results."
        )
    else:
        prompt = (
            "Investigate incident INC-1042 for checkout-api. Use the connected MCP tools to read the incident, metrics, "
            "recent logs and deployment history. Cite actual findings. If a safe rollback to a previously stable release "
            "is justified, call propose_rollback with a concise evidence-based reason. "
            "Do not claim an operation occurred unless its MCP tool returned success. Do not execute rollback before human approval."
        )
    try:
        client = AsyncCominty(api_token=api_key,user_id=user_id)
    except ValueError as exc:  # raised locally for a malformed user id; never reaches Cominty
        raise HTTPException(503,"COMINTY_USER_ID is not a valid Cominty user id") from exc
    trace: list[dict] = []
    run_thread = thread_id
    try:
        async with client:
            if thread_id:
                run = await client.chat.send(thread_id, agent_id=agent_id, message=prompt, max_steps=8)
            else:
                run = await client.chat.start(agent_id=agent_id, message=prompt, name="CloudPilot INC-1042", max_steps=8)
                run_thread = str(run.thread.id)
            async for event in run:
                entry = _trace_entry(event, events)
                if entry:
                    trace.append(entry)
            message = await run.result()
    except ComintyError as exc:
        # Avoid exposing any sensitive provider details, auth tokens or request internals.
        log.warning("Cominty %s run failed: %s", kind, type(exc).__name__)
        store.record_agent_run(run_thread, kind, "failed", trace=trace, error=type(exc).__name__)
        raise HTTPException(502, f"Cominty request failed ({type(exc).__name__}). Check server logs.") from exc
    status = message.status.value if isinstance(message.status, MessageStatus) else str(message.status)
    if status != MessageStatus.success.value:
        error = message.error_code or status
        store.record_agent_run(run_thread, kind, "failed", summary=message.content, trace=trace, error=error)
        raise HTTPException(502, f"Cominty run ended with status {status} ({error})")
    store.record_agent_run(run_thread, kind, "success", summary=message.content, trace=trace)
    return {"thread_id":run_thread, "summary":message.content, "trace":trace,
            "dashboard":dashboard(),"source":"cominty-managed-agent"}


async def _exclusive_run(thread_id: str | None):
    if _agent_lock.locked():
        raise HTTPException(409,"An agent run is already in progress")
    async with _agent_lock:
        return await _run_agent(thread_id)


@app.post("/api/investigations", dependencies=[Depends(require_admin)])
async def start_investigation():
    if store.get_incident()["status"] != "open":
        raise HTTPException(409,"Reset sandbox before starting another investigation")
    return await _exclusive_run(None)


@app.post("/api/investigations/{thread_id}/continue", dependencies=[Depends(require_admin)])
async def continue_investigation(thread_id: str):
    # Only threads this backend started may be continued. Single-tenant demo: add per-user
    # ownership before any multi-user deployment.
    if not store.known_thread(thread_id):
        raise HTTPException(404,"Unknown investigation thread")
    return await _exclusive_run(thread_id)
