# Career Platform V2 — Guaranteed JIT 08:00 AM WAT Cron (`infra/cloudflare-cron`)

## Why This Exists
GitHub Actions' built-in `on: schedule` runs on a shared, best-effort queue that routinely experiences **8–13+ hour delays** around top-of-the-hour UTC windows (`06:00–07:00 UTC`), causing daily digests to miss the **08:00 AM WAT (UTC+1)** SLA.

By contrast, GitHub's `workflow_dispatch` REST endpoint starts a runner in **<5 seconds**. This zero-cost Cloudflare Worker fires `workflow_dispatch` on `.github/workflows/daily_dispatch.yml` at:
- **`06:48 UTC` (`07:48 AM WAT`)** — Primary trigger (pipeline completes and delivers email ~07:50–07:54 AM WAT).
- **`06:55 UTC` (`07:55 AM WAT`)** — Idempotent safety retry. If `07:48 WAT` already delivered today's digest, the pipeline's WAT-date idempotency check (`output/state/dispatch_log.json` on the orphan `state` branch) exits cleanly in `<10s` with **zero duplicate emails**.

---

## Step 1: Create a Least-Privilege GitHub Fine-Grained PAT (1 Minute)
1. Open **GitHub → Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token**.
2. Name: `career-platform-jit-cron`.
3. Expiration: **1 year** *(set a calendar reminder for annual rotation — see Rotation Policy below)*.
4. Repository access: **Only select repositories → `Nice-Major/Nice-Major`**.
5. Repository permissions:
   - **Actions:** `Read and write` *(required to trigger `workflow_dispatch`)*
   - All other permissions: **No access**.
6. Click **Generate token** and copy the token once (never commit it to git).

---

## Step 2A: Primary Deployment — Cloudflare Workers via Wrangler (3 Minutes, $0/mo)
Cloudflare Workers Free Tier includes **100,000 requests/day** and up to **5 Cron Triggers** with encrypted secret storage.

```powershell
# 1. Install Wrangler CLI (requires Node.js 18+)
npm install -g wrangler

# 2. Authenticate with your free Cloudflare account
wrangler login

# 3. Navigate to this worker directory
Set-Location "C:\Users\user\Downloads\Career Development\infra\cloudflare-cron"

# 4. Store your Fine-Grained PAT as an encrypted Cloudflare Worker secret
wrangler secret put GITHUB_PAT
# (Paste the Fine-Grained PAT when prompted)

# Optional: receive a webhook notification if both retry attempts ever fail
# wrangler secret put ALERT_WEBHOOK_URL

# 5. Deploy the Worker & activate the 06:48 UTC + 06:55 UTC cron triggers
wrangler deploy
```

### Verify Deployment
- In Cloudflare Dashboard → **Workers & Pages → `career-platform-jit-cron` → Triggers → Cron Triggers**, confirm `48 6 * * *` and `55 6 * * *` are active.
- Test immediately with Wrangler tail (`wrangler tail`) or trigger a manual check from GitHub Actions.

---

## Step 2B: Zero-CLI Day-1 Bridge — `cron-job.org` (3 Minutes, Browser Only)
If you want immediate `08:00 AM WAT` delivery today without installing Node/Wrangler first, configure two free jobs on [https://cron-job.org](https://cron-job.org) (switch to Cloudflare Workers when ready, then disable these jobs):

1. Create a free account on **cron-job.org** and click **Create Cronjob**.
2. **Job 1 (Primary — `07:48 AM WAT`):**
   - **Title:** `Career Platform Daily Dispatch (07:48 WAT)`
   - **URL:** `https://api.github.com/repos/Nice-Major/Nice-Major/actions/workflows/daily_dispatch.yml/dispatches`
   - **Schedule:** Every day at `06:48` (Timezone: `UTC`) — or `07:48` (`Africa/Lagos`)
   - **Request Method:** `POST`
   - **Headers:**
     - `Authorization`: `Bearer <YOUR_FINE_GRAINED_GITHUB_PAT>`
     - `Accept`: `application/vnd.github+json`
     - `X-GitHub-Api-Version`: `2022-11-28`
     - `Content-Type`: `application/json`
     - `User-Agent`: `career-platform-day1-cron/2.0`
   - **Request Body:**
     ```json
     {"ref":"main","inputs":{"dry_run":false,"force":false,"per_opportunity":false}}
     ```
3. **Job 2 (Safety Retry — `07:55 AM WAT`):** Duplicate Job 1 with schedule `06:55 UTC` (`07:55 Africa/Lagos`). WAT-date idempotency guarantees no duplicate mail.
4. Click **Test run** → expect **HTTP `204 No Content`** and verify the workflow starts immediately under `Nice-Major/Nice-Major` → **Actions**.

---

## Annual PAT Rotation & Disaster-Recovery Policy
- **Annual PAT Rotation:** Fine-Grained PATs expire at most every 365 days. Set an annual calendar reminder 7 days before expiration to generate a new `Actions: Read and write` token for `Nice-Major/Nice-Major` and run `wrangler secret put GITHUB_PAT`.
- **Built-in Disaster Recovery:** `.github/workflows/daily_dispatch.yml` retains fallback `on: schedule` triggers (`0 7 * * *` and `15 7 * * *`). Whenever Cloudflare Workers delivers on time at `07:48–07:55 WAT`, the fallback crons skip in `<10s` via WAT-date idempotency (`dispatch_log.json`).
- **Optional Local Windows Backup:** Run `powershell -ExecutionPolicy Bypass -File .\scripts\schedule_task.ps1 -Live` only if you want your local Windows PC to act as an offline secondary trigger.
