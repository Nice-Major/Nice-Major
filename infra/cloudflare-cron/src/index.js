/**
 * Career Platform V2 — JIT 08:00 AM WAT Cloudflare Workers Cron Trigger (G6)
 *
 * Fires GitHub Actions `workflow_dispatch` on `daily_dispatch.yml` at:
 *   - 06:48 UTC (07:48 AM WAT) primary trigger
 *   - 06:55 UTC (07:55 AM WAT) idempotent retry (WAT-date guard prevents duplicates)
 *
 * Required encrypted secret: `GITHUB_PAT` (Fine-Grained PAT scoped ONLY to
 * `Nice-Major/Nice-Major` -> `Actions: Read and write`).
 * Optional encrypted secret: `ALERT_WEBHOOK_URL` (receives JSON alert on failure).
 */

async function triggerWorkflow(env, cronLabel) {
  const owner = env.GITHUB_OWNER || "Nice-Major";
  const repo = env.GITHUB_REPO || "Nice-Major";
  const workflow = env.WORKFLOW_FILE || "daily_dispatch.yml";
  const ref = env.GIT_REF || "main";

  if (!env.GITHUB_PAT) {
    throw new Error("Missing encrypted secret GITHUB_PAT.");
  }

  const endpoint = `https://api.github.com/repos/${owner}/${repo}/actions/workflows/${workflow}/dispatches`;
  const payload = JSON.stringify({
    ref,
    inputs: { dry_run: false, force: false, per_opportunity: false },
  });

  let lastErr = "unknown error";
  for (let attempt = 1; attempt <= 2; attempt += 1) {
    try {
      const resp = await fetch(endpoint, {
        method: "POST",
        headers: {
          Authorization: `Bearer ${env.GITHUB_PAT}`,
          Accept: "application/vnd.github+json",
          "X-GitHub-Api-Version": "2022-11-28",
          "Content-Type": "application/json",
          "User-Agent": "career-platform-jit-cron/2.0",
        },
        body: payload,
      });

      if (resp.status === 204 || resp.ok) {
        console.log(`[OK] Dispatched ${workflow}@${ref} (cron="${cronLabel}", attempt=${attempt}).`);
        return { ok: true, status: resp.status, attempt };
      }

      const body = await resp.text();
      lastErr = `HTTP ${resp.status}: ${body.slice(0, 240)}`;
      if (resp.status < 500 || attempt === 2) break;
    } catch (err) {
      lastErr = err instanceof Error ? err.message : String(err);
      if (attempt === 2) break;
    }
    await new Promise((resolve) => setTimeout(resolve, 2500));
  }

  console.error(`[FAIL] Dispatch failed for ${workflow}: ${lastErr}`);
  if (env.ALERT_WEBHOOK_URL) {
    await fetch(env.ALERT_WEBHOOK_URL, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        text: `Career Platform JIT Cron failed (${cronLabel}): ${lastErr}`,
        workflow,
        timestamp: new Date().toISOString(),
      }),
    }).catch(() => {});
  }
  throw new Error(lastErr);
}

export default {
  async scheduled(event, env, ctx) {
    ctx.waitUntil(triggerWorkflow(env, event.cron || "manual-cron"));
  },
  async fetch() {
    return new Response(
      JSON.stringify({ service: "career-platform-jit-cron", status: "ready" }),
      { status: 200, headers: { "Content-Type": "application/json" } }
    );
  },
};
