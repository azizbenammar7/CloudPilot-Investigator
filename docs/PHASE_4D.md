# Phase 4D — secure public reviewer demo

## Reviewer experience

`frontend/demo` is a separate, browser-only entry point. It presents four views from pre-generated files:

1. **Incident Overview:** checkout-api release history, degraded simulated telemetry, the Cominty investigation, human decision and final sandbox comparison.
2. **Incident Replay:** all 35 source-backed historical steps with UTC timestamps, selectable details, provenance, evidence references, navigation, MCP audit, approval and execution. Some milestones are documented reconstructions anchored to persisted records, as labeled in the view.
3. **Safety & Evaluations:** the 24.8-second timestamp correction and 22 isolated synthetic regression scenarios, with category totals, case results and limitations. The score does not measure live-agent accuracy.
4. **Postmortem:** report preview and direct downloads in sanitized Markdown, HTML and PDF.

The interface identifies itself throughout as a **recorded real Cominty execution against simulated SQLite infrastructure**. Playback never runs an agent, performs a rollback or measures a live service. The root cause remains a supported hypothesis. The original execution evidence in `docs/evidence/live-execution.json` and the completed private sandbox were not edited for this phase.

The demo uses hash routes such as `/#/replay?step=15`, so direct links and refresh work on a basic static host without rewrite rules. A top-level `404.html` prevents Cloudflare Pages from rewriting unknown paths such as `/api` to the application shell. The public Vite root imports only reviewed JSON. It does not bundle the operational `frontend/src` application, the FastAPI backend or the MCP service. See [security disclosure](PHASE_4D_SECURITY.md).

## Build and local review

From the repository root:

```sh
python3 scripts/build_public_demo.py
python3 scripts/render_public_demo_pdf.py
cd frontend
npm ci
npm run test:demo
cd ..
python3 scripts/audit_public_demo.py
```

`render_public_demo_pdf.py` requires local Chrome/Chromium. The built asset directory is `frontend/dist-demo/`; it is ignored by Git and is the **only directory to upload**. For a production-like local preview with the same `_headers` policy as Cloudflare Pages, run `python3 demo/serve.py 4173` from `frontend/`, then open `http://127.0.0.1:4173/#/overview`. `npm run preview:demo` is a convenience Vite preview and does not apply `_headers`.

The eight desktop/mobile captures of the static build are in `docs/screenshots/phase4d-*.png`. Browser tests cover the four views at desktop, tablet and mobile widths, replay selection and refresh, report downloads, network boundaries and accessibility. The PDF is a four-page A4 document rendered from the same reviewed HTML.

## Cloudflare Pages publication plan — approval required

Use **Direct Upload**, with no Git integration. Cloudflare's Git integration can automatically publish branch previews when this PR is pushed; Direct Upload avoids a deployment before explicit authorization. After separate approval to publish:

1. Merge this PR only after separate merge approval, then check out the approved `main` commit.
2. Regenerate and review the static files with the commands above. Confirm `git status` is clean and `python3 scripts/audit_public_demo.py` passes.
3. In a Cloudflare account, create a Pages **Direct Upload** project named `cloudpilot-investigator-demo` (or another approved name), with `main` as its production branch. Do not add Functions, Workers, secrets or backend routes.
4. Upload **only** `frontend/dist-demo/`, using the Pages dashboard's folder upload or `npx wrangler pages deploy frontend/dist-demo --project-name cloudpilot-investigator-demo --branch main` after reviewing the Wrangler version and authenticating locally.
5. Open the resulting `pages.dev` URL, test `/#/replay?step=35` and refresh, inspect all four views, downloads and response security headers, then share the URL with reviewers.

Cloudflare states that static Pages asset requests are free and unlimited, while the Free plan allows 500 builds per month, 20,000 files per site and 25 MiB per asset. This output contains nine files and has no Functions or paid Cominty calls, so expected hosting cost is **$0 on the Free plan within its limits**. Verify the account's current plan and any custom-domain charges before publication. Sources: [Pages pricing](https://developers.cloudflare.com/pages/functions/pricing/), [Pages limits](https://developers.cloudflare.com/pages/platform/limits/), [Direct Upload](https://developers.cloudflare.com/pages/get-started/direct-upload/), [_headers rules](https://developers.cloudflare.com/pages/configuration/headers/), and [404/SPA routing](https://developers.cloudflare.com/pages/configuration/serving-pages/).

## Original challenge interpretation

I reviewed the original October 23 Cominty invitation in the connected mailbox, rather than relying only on the repository checklist. It asks for a 2–3 minute video showing the application in action, a **link to a working demo (“deployed if possible”)**, and a brief account of the use case, Cominty integration and agent capabilities. All AI-agent functionality must be powered by Cominty. It asks for a functional proof of concept, not production readiness, and gives a November 7, 2026 deadline.

The invitation does **not explicitly require a fully hosted operational application** or unrestricted live agent execution. A published interactive static replay, combined with the existing real Cominty execution evidence and an honest recorded video, can satisfy the literal working-demo-link request. The invitation does emphasize agent-native actions, so a reviewer could still prefer to operate a live agent; the static demo alone cannot demonstrate a new agent decision or run. The submission should link the working replay and video together, and explain that the replay shows a completed Cominty-powered workflow on simulated infrastructure. No claim should be made that the public site runs Cominty live.
