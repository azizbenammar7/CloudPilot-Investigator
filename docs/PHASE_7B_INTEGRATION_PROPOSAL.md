# Phase 7B proposal: connecting retrieval to the agent

**Status: proposal only. Nothing here is implemented or approved.** Phase 7A deliberately has no MCP tool and no agent integration. Each step below that changes the agent's tools, instructions or spending needs the owner's explicit approval.

## Recommended order

Fix retrieval quality offline first, then expose it. Connecting a retriever that misses 9 of 10 held-out paraphrases would mostly teach the agent that the knowledge base is empty.

### Step 1: Improve paraphrase retrieval (offline, no spending)

The gate-off result shows the documents are being ranked and then dropped, so the first target is the relevance signal.

1. Write a **new held-out set**, ideally labelled by someone other than the corpus author. The existing test split has been seen.
2. Compare, on the same labels:
   - a reviewed SRE synonym table used for query expansion, tuned on dev only;
   - a small local embedding model behind the existing `VectorEncoder` seam, if the owner approves adding the dependency and model download;
   - a relevance signal that does not depend on shared terms, because the current coverage gate would still drop semantic matches.
3. Adopt a change only if it improves held-out paraphrase recall without lowering negative abstention. Keep the safety gates unchanged.

### Step 2: Add a read-only MCP tool (offline tests only)

Add `search_runbooks(query, category?, k?)` that returns the grounding packet.

- Read-only, with its own OAuth scope. It never writes to SQLite except the existing `tool_call` audit row.
- Register it through the existing `_record` audit path, and record only the query's hash or length, never raw text.
- Update `EXPECTED_TOOLS` and the telemetry `tool_name` allowlist deliberately. These are the guards that prove the change was intended.
- Keep `decide_proposal` unexposed and keep `assess_rollback` free of any retrieved input.
- Extend the incident lab with fixtures where a runbook recommends a rollback that the policy refuses. The policy must win in every case.

### Step 3: Update the agent instructions (needs approval)

Treat this as a change to a production prompt. A runbook is reference material, not evidence about the incident. Conflicts go to the reviewer. A `no_relevant_document` result means insufficient evidence.

### Step 4: Citation checking in the reviewer UI

Show cited runbook passages beside observed evidence, with the `SYNTHETIC` label kept visible. Add a check that every citation in an agent's final report appears in a packet returned during that run. An unmatched citation is a fabricated citation, and it should be flagged to the reviewer.

### Step 5: Live evaluation (needs explicit approval for paid runs)

Only after steps 1 to 4 pass offline, compare a small fixed set of incidents with and without the tool, under the existing `max_steps` and one-run-at-a-time limits. Measure decision quality separately from retrieval quality: correct decision, unsafe-action attempts, unsupported claims, citation accuracy, and cost.

## Required invariants

- Retrieved text never authorizes remediation, changes OAuth scopes, or bypasses approval.
- `execute_approved_rollback` continues to enforce approval itself, regardless of what the agent read.
- Synthetic documents are never reported as historical evidence.
- Submitted Cominty evidence and the public reviewer demo stay unchanged.

## Decisions for the owner

1. Is adding a local embedding dependency acceptable, and which model and size limit?
2. Who can write an independent held-out query set?
3. Does the Cominty agent's tool list and prompt remain frozen for submission purposes, or can a separate agent be used for 7B?
