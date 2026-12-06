const SOURCE_NAMES = {
  reddit: "Reddit",
  hackernews: "Hacker News",
  polymarket: "Polymarket",
  github: "GitHub",
  youtube: "YouTube",
  x: "X",
  digg: "Digg",
  arxiv: "arXiv",
  techmeme: "Techmeme",
  yahoofinance: "Yahoo财经",
  web: "Web",
};

const ENGINE_LABELS = {
  last30days: "last30days 全网深挖",
  last30days_shallow: "last30days 浅扫",
  hackernews_fallback: "Hacker News 兜底",
};

const state = {
  report: null,
  section: "global",
  category: "ALL",
  query: "",
};

const el = {
  title: document.getElementById("site-title"),
  subtitle: document.getElementById("site-subtitle"),
  dateSelect: document.getElementById("date-select"),
  reportDate: document.getElementById("report-date"),
  visibleCount: document.getElementById("visible-count"),
  enginePill: document.getElementById("engine-pill"),
  globalEngine: document.getElementById("global-engine"),
  aiProviderPill: document.getElementById("ai-provider-pill"),
  aiProviders: document.getElementById("ai-providers"),
  countGlobal: document.getElementById("count-global"),
  countCn: document.getElementById("count-cn"),
  searchInput: document.getElementById("search-input"),
  categoryChips: document.getElementById("category-chips"),
  hotGrid: document.getElementById("hot-grid"),
  themeToggle: document.getElementById("theme-toggle"),
  tabButtons: Array.from(document.querySelectorAll(".tab-btn")),
};

function escapeHtml(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function initTheme() {
  const saved = localStorage.getItem("hot-radar-theme");
  const prefersDark = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
  const theme = saved || (prefersDark ? "dark" : "light");
  document.documentElement.setAttribute("data-theme", theme);

  el.themeToggle.addEventListener("click", () => {
    const cur = document.documentElement.getAttribute("data-theme");
    const next = cur === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    localStorage.setItem("hot-radar-theme", next);
  });
}

async function fetchJson(url) {
  const resp = await fetch(url, { cache: "no-store" });
  if (!resp.ok) {
    throw new Error(`HTTP ${resp.status}`);
  }
  return resp.json();
}

async function loadDatesIndex() {
  try {
    const data = await fetchJson("data/dates.json");
    const dates = Array.isArray(data.dates) ? data.dates : [];
    el.dateSelect.innerHTML = "";
    if (!dates.length) {
      el.dateSelect.innerHTML = `<option value="latest">最新</option>`;
      return;
    }
    dates.forEach((d, idx) => {
      const opt = document.createElement("option");
      opt.value = d;
      opt.textContent = idx === 0 ? `${d}（最新）` : d;
      el.dateSelect.appendChild(opt);
    });
  } catch {
    el.dateSelect.innerHTML = `<option value="latest">最新</option>`;
  }
}

async function loadReport(dateKey = "latest") {
  el.hotGrid.innerHTML = `<div class="state-box">正在加载全网热点数据...</div>`;
  const url = dateKey === "latest" ? "data/latest.json" : `data/history/${dateKey}.json`;
  try {
    const report = await fetchJson(url);
    state.report = report;
    state.category = "ALL";
    renderMeta();
    renderCategoryChips();
    renderGrid();
  } catch (err) {
    const isFileProtocol = window.location.protocol === "file:";
    const hint = isFileProtocol
      ? "检测到你直接用 file:// 双击打开网页，浏览器会拦截本地 JSON 读取。请在项目目录执行 <code>python -m http.server -d docs 8081</code> 后访问 http://localhost:8081 。"
      : `加载数据失败（${escapeHtml(err.message)}），请先运行 <code>python src/main.py --dry-run</code> 生成数据。`;
    el.hotGrid.innerHTML = `<div class="state-box">${hint}</div>`;
  }
}

function renderMeta() {
  const r = state.report;
  if (!r) return;
  if (r.site?.title) {
    el.title.textContent = r.site.title;
    document.title = r.site.title;
  }
  if (r.site?.subtitle) {
    el.subtitle.textContent = r.site.subtitle;
  }
  el.reportDate.textContent = r.date || "--";
  el.countGlobal.textContent = (r.sections?.global || []).length;
  el.countCn.textContent = (r.sections?.cn || []).length;

  const engine = r.meta?.global_engine || "";
  if (engine) {
    el.enginePill.hidden = false;
    el.globalEngine.textContent = ENGINE_LABELS[engine] || engine;
  } else {
    el.enginePill.hidden = true;
  }

  const providers = r.meta?.ai_providers_used || [];
  if (providers.length > 0) {
    el.aiProviderPill.hidden = false;
    el.aiProviders.textContent = providers.join(" / ");
  } else {
    el.aiProviderPill.hidden = true;
  }
}

function getCurrentList() {
  return state.report?.sections?.[state.section] || [];
}

function renderCategoryChips() {
  const list = getCurrentList();
  const counts = new Map();
  for (const item of list) {
    const cat = item.summary?.category || "综合热点";
    counts.set(cat, (counts.get(cat) || 0) + 1);
  }
  const sortedCats = Array.from(counts.entries()).sort((a, b) => b[1] - a[1]);

  const buttons = [
    `<button class="chip ${state.category === "ALL" ? "active" : ""}" data-cat="ALL">全部 (${list.length})</button>`,
    ...sortedCats.map(
      ([cat, cnt]) =>
        `<button class="chip ${state.category === cat ? "active" : ""}" data-cat="${escapeHtml(cat)}">${escapeHtml(cat)} (${cnt})</button>`
    ),
  ];
  el.categoryChips.innerHTML = buttons.join("");

  el.categoryChips.querySelectorAll(".chip").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.category = btn.dataset.cat;
      renderCategoryChips();
      renderGrid();
    });
  });
}

function formatSources(sources) {
  if (!Array.isArray(sources) || !sources.length) return "全网综合";
  return sources.map((s) => SOURCE_NAMES[String(s).toLowerCase()] || s).join(" · ");
}

function renderGrid() {
  const list = getCurrentList();
  const q = state.query.trim().toLowerCase();

  const filtered = list.filter((item) => {
    const s = item.summary || {};
    const cat = s.category || "综合热点";
    if (state.category !== "ALL" && cat !== state.category) {
      return false;
    }
    if (!q) return true;
    const haystack = [
      item.topic,
      item.title,
      item.platform,
      item.why_spiking,
      item.description,
      s.title_zh,
      s.category,
      s.one_liner,
      s.why_hot,
      s.top_comment_zh,
      ...(s.tags || []),
      ...(item.sources || []),
    ]
      .join(" ")
      .toLowerCase();
    return haystack.includes(q);
  });

  el.visibleCount.textContent = filtered.length;

  if (!filtered.length) {
    el.hotGrid.innerHTML = `<div class="state-box">当前筛选条件下没有匹配的热点，试试切换板块或清空搜索词。</div>`;
    return;
  }

  el.hotGrid.innerHTML = filtered
    .map((item) => {
      const s = item.summary || {};
      const titleZh = s.title_zh || item.topic || item.title || "暂无标题";
      const category = s.category || "综合热点";
      const oneLiner = s.one_liner || "";
      const whyHot = s.why_hot && s.why_hot !== oneLiner ? s.why_hot : "";
      const topComment = s.top_comment_zh || "";
      const tags = Array.isArray(s.tags) ? s.tags : [];
      const rankClass = item.rank <= 3 ? "rank-badge top3" : "rank-badge";

      const isGlobal = state.section === "global";
      const origTopic = isGlobal && item.topic && item.topic !== titleZh
        ? `<p class="orig-topic">原话题：${escapeHtml(item.topic)}</p>`
        : "";

      let statusPill = "";
      if (isGlobal) {
        const isNew = String(item.momentum || "").toLowerCase() === "new-this-week";
        statusPill = `<span class="momentum-pill">${isNew ? "🔥 本周新爆" : "📈 持续升温"}</span>`;
      } else {
        statusPill = `<span class="platform-pill">${escapeHtml(item.platform || "中文社区")}</span>`;
      }

      const commentHtml = topComment
        ? `<blockquote class="comment-quote"><strong>💬 网友神评：</strong>${escapeHtml(topComment)}</blockquote>`
        : "";

      const tagsHtml = tags.length
        ? `<div class="tag-row">${tags.map((t) => `<span class="tag"># ${escapeHtml(t)}</span>`).join("")}</div>`
        : "";

      let metaText = "";
      let linksHtml = "";
      if (isGlobal) {
        const sourcesText = formatSources(item.sources);
        const corrob = item.corroboration_count || (item.sources || []).length || 1;
        metaText = `🌐 ${escapeHtml(sourcesText)} · ${corrob} 平台印证`;
        const urls = Array.isArray(item.evidence_urls) && item.evidence_urls.length
          ? item.evidence_urls.slice(0, 3)
          : [item.url];
        linksHtml = urls
          .filter(Boolean)
          .map((u, idx) => `<a class="open-btn" href="${escapeHtml(u)}" target="_blank" rel="noopener noreferrer">来源 ${idx + 1} →</a>`)
          .join("");
      } else {
        metaText = `🔥 ${escapeHtml(item.heat_label || "热门讨论")}`;
        linksHtml = `<a class="open-btn" href="${escapeHtml(item.url)}" target="_blank" rel="noopener noreferrer">查看原文 →</a>`;
      }

      return `
        <article class="hot-card">
          <div class="card-header">
            <div class="title-wrap">
              <span class="${rankClass}">#${item.rank}</span>
              <a class="item-link" href="${escapeHtml(item.url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(titleZh)}</a>
            </div>
            <div class="badge-group">
              <span class="cat-pill">${escapeHtml(category)}</span>
              ${statusPill}
            </div>
          </div>

          ${origTopic}
          ${oneLiner ? `<p class="one-liner">${escapeHtml(oneLiner)}</p>` : ""}
          ${whyHot ? `<p class="why-hot">${escapeHtml(whyHot)}</p>` : ""}
          ${commentHtml}
          ${tagsHtml}

          <div class="card-footer">
            <span>${metaText}</span>
            <div class="links-row">${linksHtml}</div>
          </div>
        </article>
      `;
    })
    .join("");
}

function bindEvents() {
  el.tabButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      state.section = btn.dataset.section;
      state.category = "ALL";
      el.tabButtons.forEach((b) => {
        const active = b === btn;
        b.classList.toggle("active", active);
        b.setAttribute("aria-selected", String(active));
      });
      renderCategoryChips();
      renderGrid();
    });
  });

  el.searchInput.addEventListener("input", (e) => {
    state.query = e.target.value;
    renderGrid();
  });

  el.dateSelect.addEventListener("change", (e) => {
    loadReport(e.target.value);
  });
}

(async function bootstrap() {
  initTheme();
  bindEvents();
  await loadDatesIndex();
  await loadReport("latest");
})();
