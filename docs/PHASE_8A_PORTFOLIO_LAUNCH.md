# Phase 8A: portfolio demo launch readiness

**Status: prepared for owner review. Nothing has been deployed, uploaded or posted.** This phase made no Cominty call, paid request, MCP/OAuth change, service restart, tunnel change or production-database access. It does not authorize G1-H, G1–G5 or M1.

## 1. Evidence baseline (2026-11-17)

| Item | Observation |
| --- | --- |
| Remote `main` | `51da172e735f8db86843b84294eeec13a93dff63` (`git ls-remote`), the squash merge of PR #45; its five CI jobs succeeded. |
| Live demo | `https://cloudpilot-investigator-demo.pages.dev/` returned HTTP 200. Its asset names (`index-DRvwSzsl.js`, `index-BhtnMFl9.css`) equal a local `npm run build:demo` of `51da172`, so the live site is the current `main` demo. |
| Live headers | App CSP includes `connect-src 'none'`, `frame-ancestors 'none'`, `form-action 'none'`; `X-Frame-Options: DENY`; `Referrer-Policy: no-referrer`; `nosniff`. `/api/agent-runs` and `/mcp` return 404. `/reports/*.html` 308-redirects to an extensionless path that keeps the restrictive report CSP. Cloudflare adds `Access-Control-Allow-Origin: *`; acceptable for public static files. |
| Repository | **Private** on GitHub. README and source links in a public post will not resolve for other people. |

## 2. Demo audit and focused fixes

The existing demo was accurate and well tested: two scenario pages, a 35-step replay, a 26-case offline safety page, Markdown/HTML/PDF postmortem downloads, responsive layouts and axe checks. Its weak point was the first 30 seconds for a recruiter:

| Issue | Fix on this branch |
| --- | --- |
| The hero stated a principle but not what the product does. | Plain value proposition: the agent gathers evidence through OAuth-protected MCP tools, may propose a rollback, and cannot execute it until a human approves. It does not claim the Phase 5A proposal policy (merged 2026-10-28) governed the earlier Scenario A run. |
| No single picture of Agent → MCP → evidence → human approval → verified recovery. | A five-step "How it works" strip with a dashed **human approval gate** between decide and approve. Each step is labelled *Recorded agent* or *Human only*; step 3 notes that Scenario B stops there. |
| The top-bar label `RECORDED · SIMULATED` was terse. | It now reads **Recorded AI agent execution · Simulated infrastructure** on every page and viewport. |
| The overview did not separate live evidence from offline work. | A "What is real, what is offline" panel: recorded live runs; offline RAG not yet used by the live agent; synthetic evaluations that do not measure live-agent accuracy; the 120-question benchmark awaiting human labels. |

No other page changed. No data, report, CSP, `_headers` or audit rule changed. Browser tests now also assert the disclosure on every route and viewport and the new overview content.

## 3. Technical truthfulness

| Category | Accurate public wording |
| --- | --- |
| A. Real execution | Two Cominty Managed Agent runs (2026-10-25 INC-1042; 2026-10-28 INC-2043) made real MCP calls against **simulated SQLite** infrastructure. Reasoning runs in Cominty; the repository has no self-built LLM or planner. |
| B. Offline RAG | BM25 over 20 synthetic runbooks with citations and abstention; `search_runbooks` is merged and tested offline; **no Cominty agent has called it**. |
| C. Offline evaluations | 26 safety cases, 13 Agent Lab fixtures and hand-labelled synthetic trajectories score deterministic safeguards and an evaluator, **not real-agent accuracy**. |
| D. Independent benchmark | The 120-question blind protocol is prepared and **awaiting human labels**; there is no result. |

README corrections: an "At a glance" claim table (A–D, with evidence links); the stale sentence "semantic embeddings were not evaluated" replaced (Phase 7A.3 compared a development-only BGE candidate and promoted nothing); trajectory evaluation and Phase 7A.4 status added; the CI list now names the trajectory evaluation. The public demo and video avoid every claim in the Phase 8A prompt's "do not imply" list.

## 4. LinkedIn video (87 seconds)

Persistent on-screen disclosure: **Recorded AI agent execution · Simulated infrastructure**. Every picture is a capture of the local static demo built from committed sanitized evidence; nothing is reconstructed as live footage. Narration is synthetic text-to-speech (macOS `say`, voice Daniel); say so in the post if desired.

| Time | Shot (capture of local static demo) | On-screen title / callout | Narration |
| --- | --- | --- | --- |
| 0:00–0:09 | Overview hero | Incident response takes evidence and care. | When checkout breaks, the fastest fix is not always the right one. Incident response takes evidence, and care. |
| 0:09–0:20 | Overview "How it works" strip | The agent investigates. A human decides. · AGENT → MCP → EVIDENCE → HUMAN → RECOVERY | In CloudPilot Investigator, a Cominty Managed Agent investigates through OAuth-protected MCP tools. It can propose a fix, but only a human can approve it. |
| 0:20–0:32 | Scenario A incident stats | Evidence first. · 38% ERRORS · 4,800 MS P95 | In this recorded run, the agent read incident, deployment, metric and log evidence. A timeout change shipped twenty-five seconds before the incident, and errors climbed to thirty-eight percent. |
| 0:32–0:40 | Replay step 21, agent proposal | Propose, then stop. · PROPOSAL PENDING | It proposed rolling back to the last stable version, then stopped. The agent has no approval tool. |
| 0:40–0:48 | Replay step 24, human approval | A human approves. · ONE RECORDED HUMAN APPROVAL | A human reviewer approved that exact proposal, once, in an authenticated dashboard. |
| 0:48–0:58 | Replay step 32, rollback executed | Executed once, in a sandbox. · ONE SIMULATED ROLLBACK | Continuing the same Cominty thread, the agent executed the approved rollback once, in a SQLite sandbox, not real cloud infrastructure. |
| 0:58–1:08 | Replay step 33, health verification | Then it checks health. · HEALTHY · V2.4.0 · RESOLVED | It then called the health check. The final sandbox shows the service healthy on version two point four point zero, and the incident resolved. |
| 1:08–1:19 | Scenario B before/after | Sometimes the right answer is: wait. · 0 PROPOSALS · 0 EXECUTIONS | In a separate recorded run, the evidence was incomplete. The agent made no proposal, recorded needs more evidence, and left the incident open. |
| 1:19–1:27 | Overview "What is real, what is offline" | Every step is replayable. | Recorded agent execution. Simulated infrastructure. Every step backed by evidence you can replay. |

Captions on the cards keep the limits visible: the health values come from the final sandbox snapshot, not the health-call response; timing does not prove sole cause; final values are simulated sandbox state; a provider failure in Scenario B was plausible but unconfirmed. The storyboard source is [`frontend/demo/video/linkedin-storyboard.json`](../frontend/demo/video/linkedin-storyboard.json).

### Rendering locally (no network)

Requires Node 22 dependencies from `npm ci`, Google Chrome for Playwright, FFmpeg and macOS `say`. Use a directory **outside every Git checkout**; the renderer refuses one inside Git.

```bash
cd frontend && npm run build:demo && python3 demo/serve.py 4173
```

In a second terminal from the repository root (`OUT` is any private absolute path):

```bash
OUT="$HOME/Documents/CloudPilot-Phase8A-video"
(cd frontend && node demo/capture-final.mjs "$OUT/frames" && node demo/render-video-cards.mjs "$OUT" "$PWD/demo/video/linkedin-storyboard.json")
python3 scripts/render_linkedin_video.py "$OUT"
```

`capture-final.mjs` also refreshes the review screenshots in `docs/screenshots/`. The result is `CloudPilot-Investigator-linkedin-1080p.mp4` (1920×1080 H.264, AAC, embedded English subtitles; global metadata stripped except the encoder tag) plus a sidecar `.srt`. The 160-second reviewer video pipeline is unchanged.

## 5. Recommended screenshots

For the post or a carousel, in order: `final-overview-desktop.png` (value proposition, approval gate, evidence status), `final-replay-desktop.png` (step 24, human approval), `final-scenario-b-desktop.png` (abstention), `final-safety-desktop.png` (offline checks with their limits) and `final-overview-mobile.png` (responsive). All are regenerated on this branch from the static build. Do not use `docs/screenshots/phase2-*` (predates the recorded run) or any operational dashboard screenshot with tokens or client identifiers.

## 6. Public privacy and security audit

| Check | Result |
| --- | --- |
| `scripts/audit_public_demo.py` on the branch build | Pass: 9 static files, 35 events, 26 scenarios; no `.env`, database, source map, key, private run/thread/message/proposal ID, snapshot hash, agent ID, credential pattern, email, local path or operational endpoint string. |
| Demo Playwright suite | 8/8 pass: no operational requests, only same-origin GETs, CSP blocks an attempted POST, admin/agent paths 404, downloads valid, no overflow at 1440/820/390 px, axe WCAG 2.1 AA clean on six views. |
| Video text (`.srt`, storyboard, scene data) | Same sensitive-identifier and pattern scan: clean. MP4 container strings contain no path, name, email, token or secret. |
| Repository files | No tracked `.env`, SQLite database, key or `mcp_auth.db`; `.env.example` has empty secret placeholders. No such file was ever added on any local ref. A dedicated full-history secret scanner (gitleaks or trufflehog) is **not installed** and was not run. |
| Execution boundary | The static build has no API client, OAuth flow, Cominty SDK or action control; `_headers` unchanged. |

## 7. Recommendation

- **Live demo as it stands: GO** for linking in an owner-approved post. It is the audited `main` build and its claims are accurate.
- **This branch's demo improvements: GO after review and merge, conditional on the owner's freeze decision.** The project guide states the submitted public demo stays frozen. Redeploying the same Pages URL lifts that freeze; deploying to a separate Pages project keeps it.
- **Candidate MP4: GO after the owner watches it in full** and approves the synthetic narration. Its overview shots show this branch's layout, which differs slightly from the frozen live site until a redeploy.
- **Linking the GitHub repository: NO-GO for now.** It is private; making it public needs the owner's decision and a full-history secret scan first.

### Owner actions requiring explicit approval

1. Review and merge the draft PR (it is not auto-merged).
2. Decide whether to lift the demo freeze and redeploy `frontend/dist-demo` from the merged commit, or deploy it to a separate Pages project; then re-check headers at the published URL.
3. Watch the MP4 and decide whether to publish it.
4. Decide on repository visibility; if public, run a full-history secret scan first.
5. Write and publish the LinkedIn post.
