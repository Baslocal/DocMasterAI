/* DocMaster SPA. Vanilla JS, zero external dependencies, served statically
   from /opt/docmaster/www. Talks to the /dm/ API via window.DM. */
(function () {
  "use strict";
  const DM = window.DM;

  // ---- tiny helpers ------------------------------------------------------
  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));
  const view = () => $("#view");
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  function toast(msg, kind) {
    const host = $("#toast-host");
    const t = document.createElement("div");
    t.className = "toast " + (kind === "err" ? "err" : "ok");
    t.textContent = msg;
    host.appendChild(t);
    setTimeout(() => t.remove(), 4200);
  }
  function errToast(e) { toast((e && (e.message || e.error_code)) || "Request failed", "err"); }

  function fmtDate(iso) {
    if (!iso) return "—";
    const d = new Date(iso);
    return d.toLocaleString(undefined, { year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
  }
  const STATUS_LABEL = { queued: "Queued", processing: "Processing", complete: "Complete", review: "Needs Review", failed: "Failed" };
  function statusPill(s) {
    return `<span class="status-pill sp-${esc(s)}"><span class="dot"></span>${esc(STATUS_LABEL[s] || s)}</span>`;
  }
  function typeBadge(t) { return `<span class="type-badge tb-${esc(t)}">${esc(cap(t))}</span>`; }
  function cap(s) { return s ? s.charAt(0).toUpperCase() + s.slice(1) : s; }
  function confBand(c) { if (c == null) return null; return c >= 90 ? "high" : c >= 75 ? "med" : "low"; }
  function confCell(c) {
    if (c == null) return `<div class="conf-cell"><span class="conf-text">—</span></div>`;
    const b = confBand(c);
    return `<div class="conf-cell"><div class="conf-bar"><div class="conf-fill ${b}" style="width:${Math.min(100, c)}%"></div></div><span class="conf-text">${c.toFixed(1)}%</span></div>`;
  }

  function sparkline(points, color) {
    color = color || "#38bdf8";
    if (!points.length) return '<div class="empty">No data yet</div>';
    const w = 560, h = 160, pad = 24;
    const max = Math.max(1, ...points.map((p) => p.count));
    const step = points.length > 1 ? (w - pad * 2) / (points.length - 1) : 0;
    const xy = points.map((p, i) => [pad + i * step, h - pad - (p.count / max) * (h - pad * 2)]);
    const line = xy.map((p, i) => (i ? "L" : "M") + p[0].toFixed(1) + "," + p[1].toFixed(1)).join(" ");
    const area = line + ` L${xy[xy.length - 1][0].toFixed(1)},${h - pad} L${xy[0][0].toFixed(1)},${h - pad} Z`;
    const dots = xy.map((p) => `<circle cx="${p[0].toFixed(1)}" cy="${p[1].toFixed(1)}" r="3.5" fill="${color}"/>`).join("");
    return `<svg viewBox="0 0 ${w} ${h}" style="width:100%;height:160px;">
      <defs><linearGradient id="g1" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" stop-color="${color}" stop-opacity="0.25"/><stop offset="100%" stop-color="${color}" stop-opacity="0"/>
      </linearGradient></defs>
      <path d="${area}" fill="url(#g1)"/>
      <path d="${line}" fill="none" stroke="${color}" stroke-width="2.5" stroke-linejoin="round"/>
      ${dots}
    </svg>`;
  }

  // ---- Markdown rendering (hand-rolled, zero deps, escape-first) ---------
  function mdInline(s) {
    s = esc(s);
    s = s.replace(/\*\*([^*]+?)\*\*/g, "<strong>$1</strong>");
    s = s.replace(/`([^`]+?)`/g, "<code>$1</code>");
    return s;
  }
  function mdToHtml(md) {
    const lines = String(md == null ? "" : md).replace(/\r\n/g, "\n").split("\n");
    const out = [];
    let i = 0;
    const n = lines.length;
    const isSpecial = (l) => /^(#{1,6}\s|[-*]\s|>\s|\|)/.test(l) || /^---+$/.test(l);
    while (i < n) {
      const line = lines[i].trim();
      if (!line) { i++; continue; }
      if (/^---+$/.test(line)) { out.push("<hr class='md-hr'>"); i++; continue; }
      let m = line.match(/^(#{1,6})\s+(.*)$/);
      if (m) { const lvl = Math.min(4, m[1].length + 1); out.push(`<h${lvl} class="md-h">${mdInline(m[2])}</h${lvl}>`); i++; continue; }
      if (line.startsWith("> ")) { out.push(`<blockquote class="md-bq">${mdInline(line.slice(2))}</blockquote>`); i++; continue; }
      if (/^\|.*\|$/.test(line) && i + 1 < n && /^\|?\s*:?-{2,}/.test(lines[i + 1].trim())) {
        const split = (l) => l.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
        const rows = [split(line)]; i += 2;
        while (i < n && /^\|.*\|$/.test(lines[i].trim())) { rows.push(split(lines[i].trim())); i++; }
        let t = '<table class="md-table"><thead><tr>' + rows[0].map((c) => "<th>" + mdInline(c) + "</th>").join("") + "</tr></thead><tbody>";
        for (let r = 1; r < rows.length; r++) t += "<tr>" + rows[r].map((c) => "<td>" + mdInline(c) + "</td>").join("") + "</tr>";
        out.push(t + "</tbody></table>"); continue;
      }
      if (/^[-*]\s+/.test(line)) {
        const items = [];
        while (i < n && /^[-*]\s+/.test(lines[i].trim())) { items.push(lines[i].trim().replace(/^[-*]\s+/, "")); i++; }
        out.push('<ul class="md-ul">' + items.map((x) => "<li>" + mdInline(x) + "</li>").join("") + "</ul>");
        continue;
      }
      const para = [];
      while (i < n && lines[i].trim() && !isSpecial(lines[i].trim())) { para.push(lines[i].trim()); i++; }
      out.push('<p class="md-p">' + para.map(mdInline).join("<br>") + "</p>");
    }
    return out.join("\n");
  }

  // ---- shared markdown editor (edit/preview tabs + AI assist) ------------
  const AI_ACTIONS = [
    ["Summarize", "Summarize this document concisely, preserving key facts, names, dates and amounts."],
    ["Clean up", "Clean up the formatting and fix obvious OCR artifacts without changing any facts or wording of data values."],
    ["Fix grammar", "Fix spelling and grammar only. Do not change meaning, names, numbers or dates."],
    ["Key points", "Extract the key points as a concise bulleted list."],
  ];

  function editorPanelHtml(idPrefix, markdown) {
    return `
      <div class="editor-tabs" data-ed="${idPrefix}">
        <div class="editor-tab active" data-tab="edit">✎ Edit</div>
        <div class="editor-tab" data-tab="preview">👁 Preview</div>
      </div>
      <div class="ai-assist" id="${idPrefix}-ai">
        <input class="form-input ai-instr" id="${idPrefix}-instr" placeholder="Ask the local model to edit — e.g. summarize, reformat as a table…">
        <button class="btn btn-secondary btn-sm" id="${idPrefix}-apply">✨ Apply</button>
        ${AI_ACTIONS.map(([lbl, instr]) => `<button class="ai-chip" data-instr="${esc(instr)}">${esc(lbl)}</button>`).join("")}
      </div>
      <textarea class="md-editor mono" id="${idPrefix}-ta" spellcheck="false">${esc(markdown || "")}</textarea>
      <div class="md-preview" id="${idPrefix}-pv" style="display:none"></div>`;
  }

  function wireEditorPanel(idPrefix, mindAvailable) {
    const ta = $(`#${idPrefix}-ta`), pv = $(`#${idPrefix}-pv`);
    const tabs = $$(`.editor-tab`, $(`.editor-tabs[data-ed="${idPrefix}"]`));
    tabs.forEach((t) => (t.onclick = () => {
      tabs.forEach((x) => x.classList.toggle("active", x === t));
      const preview = t.dataset.tab === "preview";
      pv.style.display = preview ? "block" : "none";
      ta.style.display = preview ? "none" : "block";
      if (preview) pv.innerHTML = mdToHtml(ta.value);
    }));
    const aiBar = $(`#${idPrefix}-ai`);
    if (!mindAvailable) {
      aiBar.classList.add("disabled");
      aiBar.title = "Local model offline — AI assist unavailable";
      $$(`#${idPrefix}-ai button, #${idPrefix}-ai input`).forEach((el) => (el.disabled = true));
      return () => ta.value;
    }
    async function apply(instruction) {
      if (!instruction) return;
      const btn = $(`#${idPrefix}-apply`);
      const prev = btn.textContent; btn.disabled = true; btn.textContent = "Thinking…";
      try {
        const r = await DM.transform(ta.value, instruction);
        if (r && r.result) { ta.value = r.result; toast("AI assist applied"); }
        else toast("No change returned", "err");
      } catch (e) { errToast(e); }
      finally { btn.disabled = false; btn.textContent = prev; }
    }
    $(`#${idPrefix}-apply`).onclick = () => apply($(`#${idPrefix}-instr`).value.trim());
    $$(`#${idPrefix}-ai .ai-chip`).forEach((c) => (c.onclick = () => apply(c.dataset.instr)));
    return () => ta.value;
  }

  async function exportMarkdown(getBlobPromise, fallbackName) {
    try { const resp = await getBlobPromise; downloadBlob(await resp.blob(), fallbackName); }
    catch (e) { errToast(e); }
  }

  // ---- bootstrap ---------------------------------------------------------
  async function boot() {
    try {
      const [health, setup] = await Promise.all([
        DM.health().catch(() => null),
        DM.setupStatus().catch(() => ({ setup_complete: false })),
      ]);
      if (health) $("#side-version") && ($("#side-version").textContent = "v" + health.version + " — " + health.node);
      if (!setup.setup_complete) return renderWizard();
      return renderLogin();
    } catch (e) {
      renderLogin();
    }
  }

  window.addEventListener("dm:unauthorized", () => {
    stopStatsPolling();
    $("#app-root").classList.add("hidden");
    renderLogin();
  });

  // ---- login -------------------------------------------------------------
  function renderLogin() {
    $("#app-root").classList.add("hidden");
    const root = $("#auth-root");
    root.innerHTML = `
      <div class="auth-screen"><div class="auth-card">
        <div class="auth-logo"><div class="logo-mark">DM</div>
          <div><div class="auth-title">DocMaster</div><div class="auth-sub">Document Intelligence Appliance</div></div></div>
        <form id="login-form">
          <div class="form-group"><label class="form-label">Username</label>
            <input class="form-input" id="li-user" autocomplete="username" required></div>
          <div class="form-group"><label class="form-label">Password</label>
            <input class="form-input" id="li-pass" type="password" autocomplete="current-password" required></div>
          <button class="btn btn-primary" style="width:100%;justify-content:center" type="submit">Sign in</button>
          <div class="muted" id="li-err" style="margin-top:12px;color:var(--color-error)"></div>
        </form>
      </div></div>`;
    $("#login-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const res = await DM.login($("#li-user").value.trim(), $("#li-pass").value);
        DM.setSession(res.access_token, res.operator);
        startApp();
      } catch (err) { $("#li-err").textContent = err.message || "Login failed"; }
    });
  }

  // ---- first-boot wizard -------------------------------------------------
  function renderWizard() {
    $("#app-root").classList.add("hidden");
    const root = $("#auth-root");
    const data = {};
    let step = 0;
    const steps = ["License", "Fingerprint", "Admin Account", "Settings", "Finish"];

    function draw() {
      const bars = steps.map((_, i) => `<div class="wizard-step ${i < step ? "done" : i === step ? "active" : ""}"></div>`).join("");
      root.innerHTML = `<div class="auth-screen"><div class="auth-card wizard-card">
        <div class="auth-logo"><div class="logo-mark">DM</div>
          <div><div class="auth-title">Setup — ${esc(steps[step])}</div>
          <div class="auth-sub">Step ${step + 1} of ${steps.length}</div></div></div>
        <div class="wizard-steps">${bars}</div>
        <div id="wiz-body"></div></div></div>`;
      body();
    }
    function body() {
      const b = $("#wiz-body");
      if (step === 0) {
        b.innerHTML = `<div class="form-group"><label class="form-label">License key (optional)</label>
          <textarea class="form-textarea mono" id="w-license" rows="3" placeholder="Paste license key, or skip for a trial"></textarea>
          <div class="form-helper">Offline activation: scan the vendor QR to obtain license.key.</div></div>
          <div style="display:flex;justify-content:flex-end;gap:10px"><button class="btn btn-primary" id="w-next">Continue</button></div>`;
        $("#w-next").onclick = () => { data.license_key = $("#w-license").value.trim() || null; step = 1; draw(); };
      } else if (step === 1) {
        b.innerHTML = `<div id="fp"><div class="empty">Reading hardware fingerprint…</div></div>
          <div style="display:flex;justify-content:space-between;gap:10px;margin-top:8px">
            <button class="btn btn-secondary" id="w-back">Back</button>
            <button class="btn btn-primary" id="w-next">Continue</button></div>`;
        DM.license().then((l) => {
          const fp = l.fingerprint || {};
          $("#fp").innerHTML = `<div class="card"><div class="section-label">Node Hardware Fingerprint</div>
            <div class="mono" style="font-size:16px;font-weight:700">${esc(fp.display || "—")}</div>
            <div class="muted" style="margin-top:8px">${(fp.source_count || 0)} hardware source(s): ${esc((fp.sources || []).join(", "))}</div></div>`;
        }).catch(() => { $("#fp").innerHTML = '<div class="alert-banner alert-warn">Fingerprint unavailable</div>'; });
        $("#w-back").onclick = () => { step = 0; draw(); };
        $("#w-next").onclick = () => { step = 2; draw(); };
      } else if (step === 2) {
        b.innerHTML = `
          <div class="form-row-2col">
            <div class="form-group"><label class="form-label">Admin username</label><input class="form-input" id="w-user" value="admin"></div>
            <div class="form-group"><label class="form-label">Display name</label><input class="form-input" id="w-name" value="Administrator"></div>
          </div>
          <div class="form-group"><label class="form-label">Password</label><input class="form-input" type="password" id="w-pass" placeholder="At least 8 characters"></div>
          <div class="form-group"><label class="form-label">Confirm password</label><input class="form-input" type="password" id="w-pass2"></div>
          <div class="muted" id="w-err" style="color:var(--color-error)"></div>
          <div style="display:flex;justify-content:space-between;gap:10px;margin-top:8px">
            <button class="btn btn-secondary" id="w-back">Back</button><button class="btn btn-primary" id="w-next">Continue</button></div>`;
        $("#w-back").onclick = () => { step = 1; draw(); };
        $("#w-next").onclick = () => {
          const p = $("#w-pass").value;
          if (p.length < 8) return ($("#w-err").textContent = "Password must be at least 8 characters");
          if (p !== $("#w-pass2").value) return ($("#w-err").textContent = "Passwords do not match");
          data.admin_username = $("#w-user").value.trim();
          data.admin_display_name = $("#w-name").value.trim();
          data.admin_password = p;
          step = 3; draw();
        };
      } else if (step === 3) {
        b.innerHTML = `
          <div class="form-group"><label class="form-label">Appliance name</label><input class="form-input" id="w-appliance" value="docmaster-node-01"></div>
          <div class="form-group"><label class="form-label">Admin email (alerts)</label><input class="form-input" id="w-email" placeholder="admin@example.org"></div>
          <div class="form-group"><label class="form-label">Confidence threshold (%)</label><input class="form-input" type="number" id="w-conf" value="85" min="1" max="100"></div>
          <div style="display:flex;justify-content:space-between;gap:10px;margin-top:8px">
            <button class="btn btn-secondary" id="w-back">Back</button><button class="btn btn-primary" id="w-next">Continue</button></div>`;
        $("#w-back").onclick = () => { step = 2; draw(); };
        $("#w-next").onclick = () => {
          data.appliance_name = $("#w-appliance").value.trim();
          data.admin_email = $("#w-email").value.trim();
          data.settings = { confidence_threshold: String($("#w-conf").value || "85") };
          step = 4; draw();
        };
      } else {
        b.innerHTML = `<div class="card"><div class="card-title">Ready to finish</div>
          <p class="muted">Admin <strong>${esc(data.admin_username)}</strong> will be created and the appliance activated. This can only be run once.</p></div>
          <div style="display:flex;justify-content:space-between;gap:10px;margin-top:16px">
            <button class="btn btn-secondary" id="w-back">Back</button>
            <button class="btn btn-primary" id="w-finish">Complete setup</button></div>
          <div class="muted" id="w-err" style="color:var(--color-error);margin-top:8px"></div>`;
        $("#w-back").onclick = () => { step = 3; draw(); };
        $("#w-finish").onclick = async () => {
          $("#w-finish").disabled = true;
          try {
            const res = await DM.setup(data);
            DM.setSession(res.access_token, res.operator);
            toast("Setup complete");
            startApp();
          } catch (err) { $("#w-err").textContent = err.message || "Setup failed"; $("#w-finish").disabled = false; }
        };
      }
    }
    draw();
  }

  // ---- app shell ---------------------------------------------------------
  let statsTimer = null;
  function startApp() {
    $("#auth-root").innerHTML = "";
    $("#app-root").classList.remove("hidden");
    const op = DM.operator();
    if (op) {
      $("#user-avatar").textContent = (op.display_name || op.username || "A").slice(0, 2).toUpperCase();
      $("#user-avatar").title = (op.display_name || op.username) + " · " + op.role;
    }
    $$(".nav-item").forEach((n) => (n.onclick = () => navigate(n.dataset.route)));
    $("#logout-btn").onclick = async () => { try { await DM.post("/dm/vault/auth/logout", {}); } catch (e) {} DM.clearSession(); stopStatsPolling(); $("#app-root").classList.add("hidden"); renderLogin(); };
    const gs = $("#global-search");
    gs.onkeydown = (e) => { if (e.key === "Enter" && gs.value.trim()) { navigate("search"); setTimeout(() => runSearch(gs.value.trim()), 50); } };
    refreshLicenseBadge();
    startStatsPolling();
    installGlobalDropzone();
    navigate("dashboard");
  }

  function startStatsPolling() {
    const tick = async () => {
      try {
        const h = await DM.health();
        const s = h.stats || {};
        $("#stat-today").textContent = s.processed_today ?? 0;
        $("#stat-queue").textContent = s.queue_depth ?? 0;
        $("#stat-review").textContent = s.needs_review ?? 0;
        $("#stat-conf").textContent = s.avg_confidence != null ? s.avg_confidence + "%" : "—";
        $("#nav-queue").textContent = s.queue_depth ?? 0;
        $("#nav-docs").textContent = s.documents_indexed ?? 0;
      } catch (e) { /* ignore transient */ }
    };
    tick();
    statsTimer = setInterval(tick, 30000);
  }
  function stopStatsPolling() { if (statsTimer) clearInterval(statsTimer); statsTimer = null; }

  async function refreshLicenseBadge() {
    try {
      const l = await DM.license();
      const dot = $("#lic-dot"), title = $("#lic-title"), sub = $("#lic-sub");
      if (!l.licensed) { dot.className = "license-dot err"; title.textContent = "Unlicensed"; sub.textContent = "Activate in Settings"; return; }
      dot.className = "license-dot" + (l.status === "active" ? "" : " warn");
      title.textContent = l.status === "active" ? "Licensed" : cap(l.status.replace(/_/g, " "));
      sub.textContent = (l.days_remaining != null ? l.days_remaining + "d remaining" : "");
    } catch (e) { /* ignore */ }
  }

  const ROUTES = {
    dashboard: renderDashboard, documents: renderDocuments, queue: renderQueue,
    search: renderSearchPage, insights: renderInsights, integrations: renderIntegrations,
    health: renderHealth, settings: renderSettings,
  };
  let current = null;
  function navigate(route) {
    current = route;
    $$(".nav-item").forEach((n) => n.classList.toggle("active", n.dataset.route === route));
    view().innerHTML = '<div class="empty">Loading…</div>';
    (ROUTES[route] || renderDashboard)();
  }

  function header(title, sub, actionsHtml) {
    return `<div class="page-header"><div><h1 class="page-title">${esc(title)}</h1>
      <p class="page-sub">${esc(sub || "")}</p></div>
      <div class="page-actions">${actionsHtml || ""}</div></div>`;
  }

  // ---- Dashboard ---------------------------------------------------------
  async function renderDashboard() {
    try {
      const [stats, mind] = await Promise.all([DM.stats(), DM.mindStatus().catch(() => ({}))]);
      const sc = stats.status_counts || {};
      const types = stats.type_breakdown || {};
      const typeRow = Object.keys(types).map((t) =>
        `<div style="text-align:center"><div style="font-size:18px;font-weight:700">${types[t]}</div><div class="muted">${esc(cap(t))}</div></div>`).join("");
      const recent = await DM.documents("?limit=6");
      const activity = (recent.items || []).map((d) =>
        `<div class="activity-item"><div class="activity-dot ${esc(d.status)}"></div>
          <div class="activity-text"><strong>${esc(d.original_name)}</strong> — ${esc(STATUS_LABEL[d.status] || d.status)}${d.confidence_score != null ? " · " + d.confidence_score + "%" : ""}</div>
          <div class="activity-time">${fmtDate(d.processed_at || d.ingested_at)}</div></div>`).join("") || '<div class="empty">No documents yet</div>';

      view().innerHTML =
        header("Dashboard", (new Date()).toDateString(),
          `<button class="btn btn-secondary" id="dash-upload">📤 Upload</button><button class="btn btn-primary" id="dash-refresh">↻ Refresh</button>`) +
        `<div class="kpi-grid">
          <div class="kpi-card"><div class="kpi-icon green">📁</div><div><div class="kpi-val">${stats.total_documents || 0}</div><div class="kpi-label">Total Documents</div></div></div>
          <div class="kpi-card"><div class="kpi-icon teal">⚡</div><div><div class="kpi-val">${(sc.queued||0)+(sc.processing||0)}</div><div class="kpi-label">In Pipeline</div></div></div>
          <div class="kpi-card"><div class="kpi-icon orange">⚠️</div><div><div class="kpi-val">${sc.review || 0}</div><div class="kpi-label">Needs Review</div></div></div>
          <div class="kpi-card"><div class="kpi-icon green">📈</div><div><div class="kpi-val">${stats.avg_confidence != null ? stats.avg_confidence + "%" : "—"}</div><div class="kpi-label">Avg. Confidence</div></div></div>
        </div>
        <div class="grid-2">
          <div class="card"><div class="card-title">Processing Volume — last 7 days</div>${sparkline(stats.volume_7d || [])}
            <div style="display:flex;gap:20px;margin-top:16px;padding-top:16px;border-top:1px solid var(--color-border);flex-wrap:wrap">${typeRow || '<span class="muted">No type data yet</span>'}</div></div>
          <div class="card"><div class="card-title">Recent Activity</div>${activity}</div>
        </div>
        <div class="grid-3">
          <div class="card"><div class="section-label">OCR Engine</div><div style="font-size:20px;font-weight:700">Tesseract 5 + cascade</div><div class="muted" style="margin-top:4px">PaddleOCR · Kraken · olmOCR fallback</div></div>
          <div class="card"><div class="section-label">LLM Runtime</div><div style="font-size:20px;font-weight:700">${mind.available ? "Online" : "Offline"}</div><div class="muted" style="margin-top:4px">${esc((mind.primary_model) || "llama3.1:8b")}${mind.latency_ms ? " · " + mind.latency_ms + "ms" : ""}</div></div>
          <div class="card"><div class="section-label">Failed</div><div style="font-size:20px;font-weight:700;color:var(--color-error)">${sc.failed || 0}</div><div class="muted" style="margin-top:4px">documents need attention</div></div>
        </div>`;
      $("#dash-upload").onclick = openUploadModal;
      $("#dash-refresh").onclick = renderDashboard;
    } catch (e) { errToast(e); view().innerHTML = errorPanel(e); }
  }

  // ---- Documents ---------------------------------------------------------
  let docFilter = "all", docPage = 1;
  async function renderDocuments() {
    try {
      const qs = `?page=${docPage}&limit=25` + (docFilter !== "all" ? `&status=${docFilter}` : "");
      const data = await DM.documents(qs);
      const fc = data.filter_counts || {};
      const pills = ["all", "complete", "review", "failed", "processing", "queued"].map((f) =>
        `<div class="filter-pill ${docFilter === f ? "active" : ""}" data-f="${f}">${f === "all" ? "All" : (STATUS_LABEL[f] || cap(f))}<span class="filter-count">${fc[f] ?? 0}</span></div>`).join("");
      const rows = (data.items || []).map((d) => `
        <tr data-id="${esc(d.id)}">
          <td>${statusPill(d.status)}</td>
          <td><div class="doc-name">${esc(d.original_name)}</div><div class="doc-sub">${esc(d.source_channel)} · ${fmtBytes(d.file_size_bytes)}</div></td>
          <td>${typeBadge(d.doc_type)}</td>
          <td>${confCell(d.confidence_score)}</td>
          <td class="muted">${fmtDate(d.processed_at || d.ingested_at)}</td>
        </tr>`).join("") || `<tr><td colspan="5"><div class="empty">No documents</div></td></tr>`;

      view().innerHTML =
        header("Documents", `${data.total} total documents`,
          `<button class="btn btn-primary" id="docs-upload">📤 Upload</button>`) +
        `<div class="filters">${pills}</div>
        <div class="table-wrap"><div class="table-inner"><table>
          <thead><tr><th>Status</th><th>Document</th><th>Type</th><th>Confidence</th><th>Date</th></tr></thead>
          <tbody>${rows}</tbody></table></div>
          <div class="table-footer"><div class="muted">Page ${data.page} of ${Math.max(1, data.pages)}</div>
            <div class="pagination">
              <button class="page-btn" id="pg-prev" ${data.page <= 1 ? "disabled" : ""}>‹</button>
              <button class="page-btn active">${data.page}</button>
              <button class="page-btn" id="pg-next" ${data.page >= data.pages ? "disabled" : ""}>›</button>
            </div></div></div>`;
      $("#docs-upload").onclick = openUploadModal;
      $$(".filter-pill").forEach((p) => (p.onclick = () => { docFilter = p.dataset.f; docPage = 1; renderDocuments(); }));
      $$("tbody tr[data-id]").forEach((tr) => (tr.onclick = () => openDocModal(tr.dataset.id)));
      const prev = $("#pg-prev"), next = $("#pg-next");
      if (prev) prev.onclick = () => { if (docPage > 1) { docPage--; renderDocuments(); } };
      if (next) next.onclick = () => { docPage++; renderDocuments(); };
    } catch (e) { errToast(e); view().innerHTML = errorPanel(e); }
  }

  function fmtBytes(n) { if (!n) return "0 B"; const u = ["B", "KB", "MB", "GB"]; let i = 0; while (n >= 1024 && i < 3) { n /= 1024; i++; } return n.toFixed(i ? 1 : 0) + " " + u[i]; }

  // ---- Document detail modal --------------------------------------------
  async function openDocModal(id) {
    try {
      const [d, mind] = await Promise.all([DM.document(id), DM.mindStatus().catch(() => ({}))]);
      const mindAvailable = !!(mind && mind.available);
      const fields = (d.extractions || []).map((f, i) => {
        const band = f.confidence_band || "low";
        const low = band !== "high";
        const safeVal = esc(f.field_value == null ? "" : f.field_value);
        return `<div class="field-item">
          <div class="field-header"><span class="field-name">${esc(f.field_name)}</span>
            <span class="field-conf fc-${band}">${f.confidence != null ? f.confidence + "%" : "—"}</span></div>
          <input class="form-input" data-field="${esc(f.field_name)}" value="${safeVal}" ${low ? "" : "readonly"}>
        </div>`;
      }).join("") || '<div class="empty">No fields extracted</div>';

      const stages = ["ingested", "ocr_complete", "extraction_complete", "marked_complete"];
      const done = new Set((d.timeline || []).map((e) => e.event_type));
      const tl = ["Ingested", "OCR", "Extracted", "Reviewed"].map((label, i) =>
        `<div class="tl-step ${done.has(stages[i]) ? "done" : ""}"><div class="tl-dot ${done.has(stages[i]) ? "done" : "pending"}">${done.has(stages[i]) ? "✓" : i + 1}</div><div class="tl-label">${label}</div></div>`).join("");

      const base = "docmaster_" + id.slice(0, 8);
      openModal(`
        <div class="modal-header"><div><div class="modal-title">${esc(d.original_name)}</div>
          <div class="modal-subtitle">${typeBadge(d.doc_type)} ${statusPill(d.status)} · ${d.page_count} page(s) · ${d.confidence_score != null ? d.confidence_score + "% confidence" : ""}</div></div>
          <div class="modal-close" id="dm-x">✕</div></div>
        <div class="modal-body"><div class="modal-split">
          <div>
            <div class="doc-preview-box"><div style="font-size:48px">📄</div>
              <div>Page 1 of ${d.page_count}</div><div class="muted">${esc(d.mime_type)}</div>
              <div class="mono" style="margin-top:8px;font-size:11px">${esc((d.hash_sha256 || "").slice(0, 32))}…</div></div>
            <div class="timeline" style="margin-top:20px">${tl}</div>
          </div>
          <div>
            <div class="editor-tabs" data-ed="docright">
              <div class="editor-tab active" data-tab="fields">🏷 Fields</div>
              <div class="editor-tab" data-tab="markdown">📝 Markdown</div>
            </div>
            <div id="dm-fields-pane">${fields}</div>
            <div id="dm-md-pane" style="display:none"><div class="empty">Loading…</div></div>
          </div>
        </div></div>
        <div class="modal-footer">
          <div class="export-menu">
            <button class="btn btn-secondary" id="dm-export">⬇ Export ▾</button>
            <div class="export-pop hidden" id="dm-export-pop">
              <button data-fmt="json">JSON</button><button data-fmt="md">Markdown</button>
              <button data-fmt="docx">Word (.docx)</button><button data-fmt="pdf">PDF</button>
              <button data-fmt="xlsx">Excel</button><button data-fmt="csv">CSV</button>
            </div>
          </div>
          <button class="btn btn-secondary" id="dm-save">💾 Save Corrections</button>
          <button class="btn btn-secondary hidden" id="dm-savebody">💾 Save Markdown</button>
          ${d.status === "review" ? '<button class="btn btn-primary" id="dm-review">✓ Mark Reviewed</button>' : ""}
        </div>`);

      $("#dm-x").onclick = closeModal;

      // Right-column tab switching (Fields ↔ Markdown). Markdown loads lazily.
      let mdLoaded = false, getBodyText = null;
      const rtabs = $$(".editor-tab", $('.editor-tabs[data-ed="docright"]'));
      rtabs.forEach((t) => (t.onclick = async () => {
        rtabs.forEach((x) => x.classList.toggle("active", x === t));
        const isMd = t.dataset.tab === "markdown";
        $("#dm-fields-pane").style.display = isMd ? "none" : "block";
        $("#dm-md-pane").style.display = isMd ? "block" : "none";
        $("#dm-save").classList.toggle("hidden", isMd);
        $("#dm-savebody").classList.toggle("hidden", !isMd);
        if (isMd && !mdLoaded) {
          mdLoaded = true;
          try {
            const body = await DM.getMarkdown(id);
            $("#dm-md-pane").innerHTML = editorPanelHtml("mb", body.markdown);
            getBodyText = wireEditorPanel("mb", mindAvailable);
          } catch (e) { $("#dm-md-pane").innerHTML = errorPanel(e); }
        }
      }));

      $("#dm-save").onclick = async () => {
        const corrections = $$("#dm-fields-pane [data-field]").map((inp) => ({ field_name: inp.dataset.field, field_value: inp.value }));
        try { await DM.corrections(id, corrections); toast("Corrections saved"); closeModal(); if (current === "documents") renderDocuments(); }
        catch (e) { errToast(e); }
      };
      $("#dm-savebody").onclick = async () => {
        if (!getBodyText) return;
        try { await DM.saveBody(id, getBodyText()); toast("Markdown saved"); }
        catch (e) { errToast(e); }
      };
      const rev = $("#dm-review");
      if (rev) rev.onclick = async () => { try { await DM.setStatus(id, "complete"); toast("Marked complete"); closeModal(); renderDocuments(); } catch (e) { errToast(e); } };

      // Export menu.
      const pop = $("#dm-export-pop");
      $("#dm-export").onclick = (e) => { e.stopPropagation(); pop.classList.toggle("hidden"); };
      document.addEventListener("click", () => pop.classList.add("hidden"), { once: true });
      const EXT = { json: "json", md: "md", docx: "docx", pdf: "pdf", xlsx: "xlsx", csv: "csv" };
      $$("#dm-export-pop button").forEach((b) => (b.onclick = async (e) => {
        e.stopPropagation(); pop.classList.add("hidden");
        const fmt = b.dataset.fmt;
        await exportMarkdown(DM.exportDoc(id, fmt), base + "." + EXT[fmt]);
      }));
    } catch (e) { errToast(e); }
  }

  function downloadBlob(blob, name) {
    const url = URL.createObjectURL(blob); const a = document.createElement("a");
    a.href = url; a.download = name; a.click(); URL.revokeObjectURL(url);
  }

  // ---- Upload modal ------------------------------------------------------
  function openUploadModal() {
    openModal(`
      <div class="modal-header"><div class="modal-title">Upload Documents</div><div class="modal-close" id="up-x">✕</div></div>
      <div class="modal-body">
        <div class="dropzone" id="dropzone"><div class="dropzone-icon">📤</div>
          <div style="font-weight:500">Drop a file here or click to browse</div>
          <div class="muted">PDF, PNG, JPG, TIFF, HEIC, TXT</div></div>
        <input type="file" id="up-file" class="hidden">
        <div class="form-row-2col" style="margin-top:16px">
          <div class="form-group"><label class="form-label">Priority</label>
            <select class="form-select" id="up-prio"><option value="normal">Normal</option><option value="high">High</option><option value="low">Low</option></select></div>
          <div class="form-group"><label class="form-label">Channel</label>
            <select class="form-select" id="up-chan"><option value="api">API</option><option value="filesystem">Filesystem</option></select></div>
        </div>
        <div class="muted" id="up-name"></div>
      </div>
      <div class="modal-footer"><button class="btn btn-secondary" id="up-cancel">Cancel</button>
        <button class="btn btn-primary" id="up-go" disabled>Upload</button></div>`);
    let file = null;
    const dz = $("#dropzone"), input = $("#up-file");
    dz.onclick = () => input.click();
    input.onchange = () => { file = input.files[0]; if (file) { $("#up-name").textContent = file.name + " (" + fmtBytes(file.size) + ")"; $("#up-go").disabled = false; } };
    ["dragover", "dragenter"].forEach((ev) => dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.add("drag-over"); }));
    ["dragleave", "drop"].forEach((ev) => dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.remove("drag-over"); }));
    dz.addEventListener("drop", (e) => { file = e.dataTransfer.files[0]; if (file) { $("#up-name").textContent = file.name; $("#up-go").disabled = false; } });
    $("#up-x").onclick = closeModal; $("#up-cancel").onclick = closeModal;
    $("#up-go").onclick = async () => {
      if (!file) return;
      const fd = new FormData();
      fd.append("file", file);
      fd.append("priority", $("#up-prio").value);
      fd.append("source_channel", $("#up-chan").value);
      $("#up-go").disabled = true;
      try { const r = await DM.upload("/dm/flux/push", fd); toast(r.duplicate ? "Already in system" : "Queued for processing"); closeModal(); if (current === "documents") renderDocuments(); if (current === "queue") renderQueue(); }
      catch (e) { errToast(e); $("#up-go").disabled = false; }
    };
  }

  // ---- Global drag-and-drop → PDF/image → Markdown -----------------------
  const CONVERTIBLE = /\.(pdf|png|jpe?g|tiff?|heic|bmp|webp|txt)$/i;
  let dzInstalled = false;
  function installGlobalDropzone() {
    if (dzInstalled) return;
    dzInstalled = true;
    const overlay = $("#dropzone-global");
    let depth = 0;
    const show = () => overlay.classList.remove("hidden");
    const hide = () => { depth = 0; overlay.classList.add("hidden"); };
    const hasFiles = (e) => e.dataTransfer && Array.from(e.dataTransfer.types || []).includes("Files");
    // Stand down while a modal is open so the upload modal's own dropzone wins.
    const modalOpen = () => $("#modal-host").children.length > 0;
    window.addEventListener("dragenter", (e) => { if (!hasFiles(e) || modalOpen()) return; e.preventDefault(); depth++; show(); });
    window.addEventListener("dragover", (e) => { if (hasFiles(e) && !modalOpen()) e.preventDefault(); });
    window.addEventListener("dragleave", (e) => { if (!hasFiles(e) || modalOpen()) return; depth--; if (depth <= 0) hide(); });
    window.addEventListener("drop", (e) => {
      if (!hasFiles(e) || modalOpen()) return;
      e.preventDefault(); hide();
      const file = e.dataTransfer.files && e.dataTransfer.files[0];
      if (!file) return;
      if (!CONVERTIBLE.test(file.name)) { toast("Unsupported file type for conversion", "err"); return; }
      openConvertModal(file);
    });
  }

  async function openConvertModal(file) {
    openModal(`
      <div class="modal-header"><div class="modal-title">Converting to Markdown…</div></div>
      <div class="modal-body"><div class="convert-progress">
        <div class="spinner"></div>
        <div><strong>${esc(file.name)}</strong><div class="muted">${fmtBytes(file.size)} · running OCR + rendering</div></div>
      </div></div>`);
    let data, mind;
    try {
      const fd = new FormData(); fd.append("file", file);
      [data, mind] = await Promise.all([DM.convert(fd), DM.mindStatus().catch(() => ({}))]);
    } catch (e) { errToast(e); closeModal(); return; }
    renderConvertEditor(data, !!(mind && mind.available), file);
  }

  function renderConvertEditor(data, mindAvailable, file) {
    const name = data.original_name || data.filename || "document";
    openModal(`
      <div class="modal-header"><div>
        <div class="modal-title">${esc(name)}</div>
        <div class="modal-subtitle">${typeBadge(data.doc_type)} · ${data.page_count} page(s) · engine: ${esc(data.engine)} · ${data.char_count} chars</div>
      </div><div class="modal-close" id="cv-x">✕</div></div>
      <div class="modal-body">
        ${editorPanelHtml("cv", data.markdown)}
      </div>
      <div class="modal-footer">
        <button class="btn btn-secondary" id="cv-md">⬇ Markdown</button>
        <button class="btn btn-secondary" id="cv-docx">⬇ Word</button>
        <button class="btn btn-secondary" id="cv-pdf">⬇ PDF</button>
        <button class="btn btn-primary" id="cv-ingest">📥 Save to library</button>
      </div>`);
    const getText = wireEditorPanel("cv", mindAvailable);
    $("#cv-x").onclick = closeModal;
    const stem = name.replace(/\.[^.]+$/, "") || "document";
    $("#cv-md").onclick = () => exportMarkdown(DM.exportBody(getText(), "md", stem), stem + ".md");
    $("#cv-docx").onclick = () => exportMarkdown(DM.exportBody(getText(), "docx", stem), stem + ".docx");
    $("#cv-pdf").onclick = () => exportMarkdown(DM.exportBody(getText(), "pdf", stem), stem + ".pdf");
    $("#cv-ingest").onclick = async () => {
      // Ingest the ORIGINAL file through the normal queued pipeline so it
      // becomes a tracked document (the convert path itself stores nothing).
      const btn = $("#cv-ingest"); btn.disabled = true;
      try {
        const fd = new FormData();
        fd.append("file", file, file.name);
        fd.append("priority", "normal");
        fd.append("source_channel", "api");
        const r = await DM.upload("/dm/flux/push", fd);
        toast(r.duplicate ? "Already in the library" : "Queued for processing");
        closeModal();
        if (current === "documents") renderDocuments();
      } catch (e) { errToast(e); btn.disabled = false; }
    };
  }

  // ---- Queue -------------------------------------------------------------
  async function renderQueue() {
    try {
      const q = await DM.queue();
      const d = q.depths || {};
      const rows = (q.jobs || []).map((j) => `
        <tr>
          <td class="mono">${esc(j.id.slice(0, 8))}</td>
          <td><div class="doc-name">${esc(j.original_name || "—")}</div><div class="doc-sub">${esc(j.source_channel)}${j.page_count ? " · " + j.page_count + "p" : ""}</div></td>
          <td><span class="priority-badge prio-${esc(j.priority)}">${cap(j.priority)}</span></td>
          <td>${statusPill(j.status === "queued" ? "queued" : j.status === "processing" ? "processing" : "failed")}</td>
          <td class="muted">${j.retry_count}/${j.max_retries}</td>
          <td>${j.status === "failed" ? `<button class="btn btn-sm btn-secondary" data-retry="${esc(j.id)}">↻ Retry</button>` : ""}
              ${j.status === "queued" ? `<button class="btn btn-sm btn-ghost" data-cancel="${esc(j.id)}">✕</button>` : ""}</td>
        </tr>`).join("") || `<tr><td colspan="6"><div class="empty">Queue is empty</div></td></tr>`;
      view().innerHTML =
        header("Processing Queue", "Live view of active and pending jobs", `<button class="btn btn-primary" id="q-upload">📤 Add Job</button>`) +
        `<div class="kpi-grid">
          <div class="kpi-card"><div class="kpi-icon red">🔴</div><div><div class="kpi-val">${d.high || 0}</div><div class="kpi-label">High priority</div></div></div>
          <div class="kpi-card"><div class="kpi-icon teal">⚡</div><div><div class="kpi-val">${d.normal || 0}</div><div class="kpi-label">Normal</div></div></div>
          <div class="kpi-card"><div class="kpi-icon blue">🕓</div><div><div class="kpi-val">${d.low || 0}</div><div class="kpi-label">Low</div></div></div>
          <div class="kpi-card"><div class="kpi-icon orange">⚠️</div><div><div class="kpi-val">${(d.failed||0)+(d.deadletter||0)}</div><div class="kpi-label">Failed / Dead-letter</div></div></div>
        </div>
        <div class="table-wrap"><div class="table-inner"><table>
          <thead><tr><th>Job</th><th>Document</th><th>Priority</th><th>Status</th><th>Retries</th><th>Actions</th></tr></thead>
          <tbody>${rows}</tbody></table></div></div>`;
      $("#q-upload").onclick = openUploadModal;
      $$("[data-retry]").forEach((b) => (b.onclick = async (e) => { e.stopPropagation(); try { await DM.retry(b.dataset.retry); toast("Re-queued"); renderQueue(); } catch (x) { errToast(x); } }));
      $$("[data-cancel]").forEach((b) => (b.onclick = async (e) => { e.stopPropagation(); try { await DM.cancel(b.dataset.cancel); toast("Cancelled"); renderQueue(); } catch (x) { errToast(x); } }));
    } catch (e) { errToast(e); view().innerHTML = errorPanel(e); }
  }

  // ---- Search ------------------------------------------------------------
  function renderSearchPage() {
    view().innerHTML = header("Search", "Semantic + keyword search across all indexed documents") +
      `<div class="card"><div style="display:flex;gap:10px">
        <input class="form-input" id="se-q" placeholder="Search documents and extracted fields…">
        <button class="btn btn-primary" id="se-go">Search</button></div></div>
      <div id="se-results" style="margin-top:16px"></div>`;
    $("#se-go").onclick = () => runSearch($("#se-q").value.trim());
    $("#se-q").onkeydown = (e) => { if (e.key === "Enter") runSearch($("#se-q").value.trim()); };
  }
  async function runSearch(q) {
    if (current !== "search") renderSearchPage();
    const qi = $("#se-q"); if (qi) qi.value = q;
    if (!q) return;
    const box = $("#se-results"); box.innerHTML = '<div class="empty">Searching…</div>';
    try {
      const r = await DM.search(q, "hybrid");
      box.innerHTML = `<div class="muted" style="margin-bottom:8px">${r.count} result(s) · mode: ${esc(r.mode)}</div>` +
        ((r.results || []).map((d) => `<div class="card" style="margin-bottom:12px;cursor:pointer" data-id="${esc(d.id)}">
          <div style="display:flex;justify-content:space-between;gap:12px">
            <div><div class="doc-name">${esc(d.original_name)}</div>${d.snippet ? `<div class="muted" style="margin-top:4px">${esc(d.snippet)}</div>` : ""}</div>
            <div>${typeBadge(d.doc_type)} ${d.match_type === "semantic" ? '<span class="tag tag-blue">semantic</span>' : '<span class="tag tag-gray">keyword</span>'}</div></div>
        </div>`).join("") || '<div class="empty">No matches</div>');
      $$("#se-results [data-id]").forEach((c) => (c.onclick = () => openDocModal(c.dataset.id)));
    } catch (e) { box.innerHTML = errorPanel(e); }
  }

  // ---- Insights ----------------------------------------------------------
  async function renderInsights() {
    try {
      const [ov, tr, ent, an] = await Promise.all([
        DM.insightsOverview(), DM.insightsTrends(), DM.insightsEntities().catch(() => ({ entities: [] })), DM.insightsAnomalies().catch(() => ({ anomalies: [] })),
      ]);
      const entRows = (ent.entities || []).slice(0, 10).map((e) =>
        `<tr><td>${esc(e.value)}</td><td><span class="tag tag-gray">${esc(e.type)}</span></td><td>${e.document_count}</td></tr>`).join("") || `<tr><td colspan="3"><div class="empty">No entities indexed yet</div></td></tr>`;
      const anRows = (an.anomalies || []).slice(0, 10).map((a) =>
        `<tr><td><span class="tag tag-${a.severity === "high" || a.severity === "critical" ? "red" : "orange"}">${esc(a.severity)}</span></td><td>${esc(a.type)}</td><td class="muted">${esc(a.description)}</td></tr>`).join("") || `<tr><td colspan="3"><div class="empty">No anomalies</div></td></tr>`;
      view().innerHTML = header("Insights", "Analytics engine (v1.1) — read-only over the document corpus") +
        `<div class="kpi-grid">
          <div class="kpi-card"><div class="kpi-icon teal">📑</div><div><div class="kpi-val">${ov.total_documents || 0}</div><div class="kpi-label">Documents</div></div></div>
          <div class="kpi-card"><div class="kpi-icon blue">🧭</div><div><div class="kpi-val">${ov.indexed_documents || 0}</div><div class="kpi-label">Indexed</div></div></div>
          <div class="kpi-card"><div class="kpi-icon green">🔗</div><div><div class="kpi-val">${ov.entity_count || 0}</div><div class="kpi-label">Entities</div></div></div>
          <div class="kpi-card"><div class="kpi-icon orange">⚠️</div><div><div class="kpi-val">${ov.open_anomalies || 0}</div><div class="kpi-label">Open Anomalies</div></div></div>
        </div>
        <div class="card" style="margin-bottom:20px"><div class="card-title">Volume Trend</div>${sparkline((tr.series || []).map((s) => ({ count: s.count })), "#7c3aed")}</div>
        <div class="card" style="margin-bottom:20px"><div class="card-title">Ask a question</div>
          <div style="display:flex;gap:10px"><input class="form-input" id="nlq" placeholder="e.g. how many invoices, needs review, average confidence">
          <button class="btn btn-primary" id="nlq-go">Ask</button></div><div id="nlq-out" style="margin-top:12px"></div></div>
        <div class="grid-2" style="grid-template-columns:1fr 1fr">
          <div class="card"><div class="card-title">Top Entities</div><div class="table-inner"><table><thead><tr><th>Entity</th><th>Type</th><th>Docs</th></tr></thead><tbody>${entRows}</tbody></table></div></div>
          <div class="card"><div class="card-title">Anomalies</div><div class="table-inner"><table><thead><tr><th>Severity</th><th>Type</th><th>Detail</th></tr></thead><tbody>${anRows}</tbody></table></div></div>
        </div>`;
      $("#nlq-go").onclick = async () => {
        const out = $("#nlq-out"); out.innerHTML = '<div class="muted">Thinking…</div>';
        try { const r = await DM.nlQuery($("#nlq").value.trim()); out.innerHTML = `<div class="alert-banner alert-info">Intent: <strong>${esc(r.intent)}</strong> — ${esc(JSON.stringify(r.results))}</div>`; }
        catch (e) { out.innerHTML = `<div class="alert-banner alert-warn">${esc(e.message || "Not recognized")}</div>`; }
      };
      $("#nlq").onkeydown = (e) => { if (e.key === "Enter") $("#nlq-go").click(); };
    } catch (e) { errToast(e); view().innerHTML = errorPanel(e); }
  }

  // ---- Integrations ------------------------------------------------------
  const CONN_META = { google_drive: "☁️", onedrive: "📁", dropbox: "📦", sftp: "🔐", email_ingest: "✉️", fax: "📠", claude_api: "🤖", webhook_outbound: "🪝" };
  async function renderIntegrations() {
    try {
      const { connectors } = await DM.connectors();
      const cards = connectors.map((c) => `
        <div class="integration-card">
          <div class="int-header"><div class="int-logo">${CONN_META[c.connector_name] || "🔌"}</div>
            <div><div style="font-weight:600">${esc(c.connector_name.replace(/_/g, " "))}</div>
            <div class="muted">${c.last_sync_status ? "last: " + esc(c.last_sync_status) : "never synced"}</div></div></div>
          <div class="int-status ${c.is_enabled ? "int-connected" : "int-disconnected"}">${c.is_enabled ? "● Enabled" : "○ Disabled"}</div>
          <label class="form-row"><span>Enable connector</span>
            <span class="toggle"><input type="checkbox" data-conn="${esc(c.connector_name)}" ${c.is_enabled ? "checked" : ""}><span class="toggle-track"></span></span></label>
        </div>`).join("");
      view().innerHTML = header("Integrations", "External ingest and delivery connectors") + `<div class="integration-grid">${cards}</div>`;
      $$("[data-conn]").forEach((t) => (t.onchange = async () => {
        try { await DM.patchConnector(t.dataset.conn, { is_enabled: t.checked }); toast(t.dataset.conn + (t.checked ? " enabled" : " disabled")); renderIntegrations(); }
        catch (e) { errToast(e); t.checked = !t.checked; }
      }));
    } catch (e) { errToast(e); view().innerHTML = errorPanel(e); }
  }

  // ---- Health ------------------------------------------------------------
  async function renderHealth() {
    try {
      const h = await DM.health();
      const comp = h.components || {};
      const card = (key, icon, title) => {
        const c = comp[key] || {}; const st = c.status || "unknown";
        const cls = st === "ok" ? "hi-green" : st === "degraded" ? "hi-orange" : "hi-red";
        let metrics = "";
        if (key === "database") metrics = c.latency_ms != null ? c.latency_ms + "ms latency" : "";
        else if (key === "queue") metrics = "depth " + Object.values(c.depths || {}).reduce((a, b) => a + b, 0);
        else if (key === "llm") metrics = (c.available ? "online" : "offline") + (c.latency_ms ? " · " + c.latency_ms + "ms" : "");
        else if (key === "disk") metrics = (c.used_pct != null ? c.used_pct + "% used · " + c.free_gb + "GB free" : "");
        return `<div class="health-card"><div class="health-indicator ${cls}">${icon}</div>
          <div><div style="font-weight:600;font-size:15px">${title}</div><div class="health-metrics">${esc(metrics || st)}</div></div></div>`;
      };
      view().innerHTML = header("System Health", "Node " + esc(h.node) + " · status: " + esc(h.overall_status),
        `<button class="btn btn-secondary" id="h-diag">Run Diagnostics</button>`) +
        `<div class="health-grid">
          ${card("database", "🗄️", "PostgreSQL")}
          ${card("queue", "📨", "Redis Queue")}
          ${card("llm", "🧠", "LLM Runtime")}
          ${card("disk", "💽", "Storage")}
        </div>
        <div id="h-diag-out"></div>
        <div class="card"><div class="card-title">Recent Activity Log</div><div class="terminal" id="h-term">loading…</div></div>`;
      $("#h-diag").onclick = async () => {
        const out = $("#h-diag-out"); out.innerHTML = '<div class="alert-banner alert-info">Running diagnostics…</div>';
        try { const r = await DM.diagnostics();
          out.innerHTML = `<div class="card" style="margin-bottom:24px"><div class="card-title">Diagnostics — ${r.passed}/${r.total} passed</div>` +
            r.checks.map((c) => `<div class="form-row"><span>${esc(c.name)} <span class="muted">${esc(c.detail || "")}</span></span>
              <span class="tag ${c.status === "pass" ? "tag-green" : "tag-red"}">${c.status}</span></div>`).join("") + `</div>`;
        } catch (e) { errToast(e); }
      };
      DM.logs().then((l) => {
        $("#h-term").innerHTML = (l.entries || []).map((e) =>
          `<div><span class="log-ts">${esc((e.ts || "").slice(11, 19))}</span> <span class="log-info">${esc(e.action)}</span> <span class="muted">${esc(e.resource_type)}${e.resource_id ? ":" + esc(String(e.resource_id).slice(0, 8)) : ""}</span></div>`).join("") || "no recent activity";
      }).catch(() => { $("#h-term").textContent = "log unavailable"; });
    } catch (e) { errToast(e); view().innerHTML = errorPanel(e); }
  }

  // ---- Settings ----------------------------------------------------------
  async function renderSettings() {
    try {
      const { settings } = await DM.settings();
      const SELECTS = { llm_provider: ["ollama", "claude_oauth", "claude_api"] };
      const rows = settings.map((s) => {
        const isBool = s.value === "true" || s.value === "false";
        let control;
        if (SELECTS[s.key]) {
          control = `<select class="form-select" style="max-width:260px" data-key="${esc(s.key)}">` +
            SELECTS[s.key].map((o) => `<option value="${esc(o)}" ${o === s.value ? "selected" : ""}>${esc(o)}</option>`).join("") +
            `</select>`;
        } else if (isBool) {
          control = `<span class="toggle"><input type="checkbox" data-key="${esc(s.key)}" ${s.value === "true" ? "checked" : ""}><span class="toggle-track"></span></span>`;
        } else {
          control = `<input class="form-input" style="max-width:260px" data-key="${esc(s.key)}" value="${esc(s.value)}" ${s.is_encrypted ? 'type="password" placeholder="(encrypted)"' : ""}>`;
        }
        return `<div class="form-row"><div><div style="font-weight:500">${esc(s.key)}</div><div class="muted">${esc(s.description)}</div></div>${control}</div>`;
      }).join("");
      view().innerHTML = header("Settings", "System configuration", `<button class="btn btn-primary" id="set-save">Save Changes</button>`) +
        `<div class="settings-section">${rows}</div>`;
      $("#set-save").onclick = async () => {
        const values = {};
        $$("[data-key]").forEach((inp) => {
          if (inp.type === "checkbox") values[inp.dataset.key] = inp.checked ? "true" : "false";
          else if (inp.value && inp.value !== "••••••••") values[inp.dataset.key] = inp.value;
        });
        try { const r = await DM.patchSettings(values); toast(r.updated.length + " setting(s) updated"); refreshLicenseBadge(); }
        catch (e) { errToast(e); }
      };
    } catch (e) { errToast(e); view().innerHTML = errorPanel(e); }
  }

  function errorPanel(e) { return `<div class="alert-banner alert-err">${esc((e && (e.message || e.error_code)) || "Failed to load")}</div>`; }

  // ---- modal plumbing ----------------------------------------------------
  function openModal(innerHtml) {
    const host = $("#modal-host");
    host.innerHTML = `<div class="modal-overlay" id="modal-overlay"><div class="modal">${innerHtml}</div></div>`;
    $("#modal-overlay").addEventListener("click", (e) => { if (e.target.id === "modal-overlay") closeModal(); });
  }
  function closeModal() { $("#modal-host").innerHTML = ""; }

  document.addEventListener("DOMContentLoaded", boot);
})();
