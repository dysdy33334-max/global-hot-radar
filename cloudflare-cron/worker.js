const JOBS = {
  star: {
    cron: "15 0 * * *", // 北京时间 08:15 准点触发 GitHub 星标雷达
    owner: "dysdy33334-max",
    repo: "github-star-radar",
    workflow: "daily_radar.yml",
  },
  hot: {
    cron: "30 0 * * *", // 北京时间 08:30 准点触发 全网热点情报雷达
    owner: "dysdy33334-max",
    repo: "global-hot-radar",
    workflow: "daily_hot_radar.yml",
  },
};

async function dispatchWorkflow(job, env, force = false) {
  if (!env.GH_PAT) {
    throw new Error("Missing Worker secret GH_PAT");
  }
  const url = `https://api.github.com/repos/${job.owner}/${job.repo}/actions/workflows/${job.workflow}/dispatches`;
  const resp = await fetch(url, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${env.GH_PAT}`,
      Accept: "application/vnd.github+json",
      "User-Agent": "cloudflare-radar-cron",
      "X-GitHub-Api-Version": "2022-11-28",
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      ref: "main",
      inputs: { force: force ? "true" : "false" },
    }),
  });

  if (!resp.ok) {
    const errText = await resp.text();
    throw new Error(`Dispatch ${job.repo} failed (${resp.status}): ${errText}`);
  }
  return { repo: `${job.owner}/${job.repo}`, workflow: job.workflow, status: resp.status };
}

export default {
  async scheduled(event, env, ctx) {
    const targets = Object.values(JOBS).filter((job) => job.cron === event.cron);
    const toRun = targets.length > 0 ? targets : Object.values(JOBS);

    ctx.waitUntil(
      Promise.all(toRun.map((job) => dispatchWorkflow(job, env, false)))
    );
  },

  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname !== "/trigger") {
      return new Response("Radar Cron Worker is running.", { status: 200 });
    }

    if (!env.TRIGGER_SECRET) {
      return new Response("Manual HTTP trigger disabled (TRIGGER_SECRET not configured).", { status: 403 });
    }

    const authHeader = request.headers.get("Authorization") || "";
    const bearer = authHeader.startsWith("Bearer ") ? authHeader.slice(7).trim() : "";
    const provided = bearer || url.searchParams.get("secret") || "";
    if (provided !== env.TRIGGER_SECRET) {
      return new Response("Unauthorized", { status: 401 });
    }

    const target = (url.searchParams.get("target") || "both").toLowerCase();
    const force = url.searchParams.get("force") === "true";
    const selected =
      target === "star" ? [JOBS.star] : target === "hot" ? [JOBS.hot] : [JOBS.star, JOBS.hot];

    const results = await Promise.all(selected.map((job) => dispatchWorkflow(job, env, force)));
    return Response.json({ ok: true, triggered: results });
  },
};
