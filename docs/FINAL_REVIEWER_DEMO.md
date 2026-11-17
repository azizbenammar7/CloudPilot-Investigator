# Final two-scenario reviewer demo

The public reviewer bundle in `frontend/dist-demo` is a static, read-only projection of committed sanitized evidence. It contains no API client, OAuth login, Cominty execution, database, credentials, or public backend. Do not publish it or the video without separate approval.

## Decision pair

| View | Real agent result | Simulated service result | Primary committed source |
| --- | --- | --- | --- |
| Scenario A — INC-1042 | Cominty proposed rollback; one human approved; same-thread continuation executed after approval. | `v2.4.0`, healthy, incident resolved. | `docs/evidence/live-execution.json`; 35-event projection in `frontend/demo/src/data/replay.json`. |
| Scenario B — INC-2043 | Cominty made seven audited MCP calls, assessed `insufficient_evidence`, and persisted `needs_more_evidence`. | `v2.4.2`, degraded, incident open; zero proposals and executions. | `docs/evidence/SCENARIO_B_LIVE_EVALUATION.md`. |

The Scenario B server audit establishes call order and arguments. The persisted SQLite decision and read-only deterministic policy reproduction establish the outcome and final state. The SDK parent trace contains one successful subagent step and two thinking steps, not every child MCP response body. The pre-run state is from the contemporaneous private check described in the committed evaluation. No response body, new execution event, or independent provider measurement was reconstructed for the website or video.

The safety page compares the human approval gate with the evidence policy. Its 26 offline cases use synthetic fixtures and are distinct from the two real agent results. The Scenario A discrepancy panel retains the verified 24.8-second deployment-to-incident gap and identifies the historical four-second and 13-minute statements as wrong.

## Local review

```sh
cd frontend
npm ci
npm test
npm run build
npm run build:demo
cd ..
python3 scripts/audit_public_demo.py
cd frontend
npx playwright test --config demo/playwright.config.ts
python3 demo/serve.py 4173
```

Open `http://127.0.0.1:4173/#/overview` locally. The Scenario A and B deep links are `#/scenario-a` and `#/scenario-b`; `#/replay?step=24` remains a direct link to the recorded approval event. The A postmortem is available as Markdown, HTML and PDF. The static server applies the same `_headers` CSP used for the Cloudflare Pages bundle, including `connect-src 'none'`.

The final video is rendered only from local static-demo captures and recorded evidence. `frontend/demo/capture-final.mjs` writes review screenshots, `frontend/demo/render-video-cards.mjs` builds the 11-scene storyboard, and `frontend/demo/record-final-clips.mjs` captures browser motion for the A replay and B evidence sections. `scripts/render_final_video.py` produces a 160-second, 1920×1080 H.264 MP4 with narration and an English subtitle track in a caller-provided directory outside Git. The prior Scenario A video remains separately archived outside Git. The shorter 87-second LinkedIn cut, its narration and shot list are in [Phase 8A](PHASE_8A_PORTFOLIO_LAUNCH.md); it reuses the same local capture path and renders with `scripts/render_linkedin_video.py`.

## Review screenshots

- [Two-scenario overview](screenshots/final-overview-desktop.png)
- [Scenario A](screenshots/final-scenario-a-desktop.png) and [approval replay](screenshots/final-replay-desktop.png)
- [Scenario B desktop](screenshots/final-scenario-b-desktop.png) and [mobile](screenshots/final-scenario-b-mobile.png)
- [Safety comparison](screenshots/final-safety-desktop.png)

## Deployment boundary

Before any public Cloudflare Pages deployment, review the built `frontend/dist-demo` bytes and screenshots again, verify the video for private identifiers, run the browser and secret audits against the exact candidate commit, confirm the target Pages project and access policy, and obtain explicit publication approval. Deploy only the static bundle. Never deploy the FastAPI backend, MCP server, `.env`, private databases, or restricted evidence archive.
