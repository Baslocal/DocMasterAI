/* DocMaster API client. JWT is held in memory ONLY — never localStorage
   (STRICT RULE / pitfall 3). A 401 clears the session and triggers re-auth. */
(function () {
  "use strict";

  const state = { token: null, operator: null };

  function setSession(token, operator) {
    state.token = token || null;
    state.operator = operator || null;
  }
  function clearSession() { state.token = null; state.operator = null; }
  function isAuthed() { return !!state.token; }
  function operator() { return state.operator; }

  async function request(method, path, { body, form, raw } = {}) {
    const headers = {};
    if (state.token) headers["Authorization"] = "Bearer " + state.token;
    let payload;
    if (form) {
      payload = form; // FormData — browser sets content-type
    } else if (body !== undefined) {
      headers["Content-Type"] = "application/json";
      payload = JSON.stringify(body);
    }
    const resp = await fetch(path, { method, headers, body: payload });
    if (resp.status === 401) {
      clearSession();
      window.dispatchEvent(new CustomEvent("dm:unauthorized"));
      throw { error_code: "DM_4002", message: "Session expired" };
    }
    if (resp.status === 403) {
      // Role gate (e.g. reviewer hitting an operator-only action). Surface a
      // friendly message instead of a raw thrown error.
      throw { error_code: "DM_4003", message: "Your role does not permit this action" };
    }
    if (raw) {
      if (!resp.ok) throw await safeErr(resp);
      return resp;
    }
    const ct = resp.headers.get("content-type") || "";
    const data = ct.includes("application/json") ? await resp.json() : await resp.text();
    if (!resp.ok) throw (typeof data === "object" ? data : { message: String(data) });
    return data;
  }

  async function safeErr(resp) {
    try { return await resp.json(); } catch { return { message: "HTTP " + resp.status }; }
  }

  const api = {
    setSession, clearSession, isAuthed, operator,
    get: (p, o) => request("GET", p, o),
    post: (p, body) => request("POST", p, { body }),
    patch: (p, body) => request("PATCH", p, { body }),
    put: (p, body) => request("PUT", p, { body }),
    del: (p) => request("DELETE", p),
    upload: (p, formData) => request("POST", p, { form: formData }),
    download: (p, body) => request("POST", p, { body, raw: true }),

    // Domain helpers
    health: () => request("GET", "/dm/sentinel/health"),
    setupStatus: () => request("GET", "/dm/vault/setup/status"),
    setup: (body) => request("POST", "/dm/vault/setup", { body }),
    login: (username, password) => request("POST", "/dm/vault/auth/login", { body: { username, password } }),
    stats: () => request("GET", "/dm/core/stats"),
    documents: (qs) => request("GET", "/dm/core/documents" + (qs || "")),
    document: (id) => request("GET", "/dm/core/documents/" + id),
    corrections: (id, corrections) => request("POST", "/dm/core/documents/" + id + "/corrections", { body: { corrections } }),
    setStatus: (id, status) => request("PATCH", "/dm/core/documents/" + id + "/status", { body: { status } }),
    search: (query, mode) => request("POST", "/dm/core/search", { body: { query, mode: mode || "hybrid" } }),
    queue: () => request("GET", "/dm/flux/queue"),
    retry: (jobId) => request("POST", "/dm/flux/job/" + jobId + "/retry", {}),
    cancel: (jobId) => request("DELETE", "/dm/flux/job/" + jobId),
    connectors: () => request("GET", "/dm/bridge/connectors"),
    patchConnector: (name, body) => request("PATCH", "/dm/bridge/connectors/" + name, { body }),
    settings: () => request("GET", "/dm/vault/settings"),
    patchSettings: (values) => request("PATCH", "/dm/vault/settings", { body: { values } }),
    license: () => request("GET", "/dm/vault/license"),
    diagnostics: () => request("POST", "/dm/sentinel/diagnostics", {}),
    logs: () => request("GET", "/dm/sentinel/logs?limit=60"),
    mindStatus: () => request("GET", "/dm/mind/status"),
    mindModels: () => request("GET", "/dm/mind/models"),
    infer: (prompt, opts) => request("POST", "/dm/mind/infer", { body: Object.assign({ prompt }, opts || {}) }),
    transform: (text, instruction, temperature) =>
      request("POST", "/dm/mind/transform", { body: { text, instruction, temperature: temperature == null ? 0.2 : temperature } }),
    convert: (formData) => request("POST", "/dm/flux/convert", { form: formData }),
    getMarkdown: (id) => request("GET", "/dm/core/documents/" + id + "/markdown"),
    saveBody: (id, markdown) => request("PUT", "/dm/core/documents/" + id + "/body", { body: { markdown } }),
    exportDoc: (id, format) => request("POST", "/dm/core/documents/" + id + "/export", { body: { format }, raw: true }),
    exportBody: (markdown, format, filename) =>
      request("POST", "/dm/core/export-body", { body: { markdown, format, filename }, raw: true }),
    insightsOverview: () => request("GET", "/dm/insights/overview"),
    insightsTrends: () => request("GET", "/dm/insights/trends?bucket_size=day&limit=30"),
    insightsEntities: () => request("GET", "/dm/insights/entities?limit=25"),
    insightsAnomalies: () => request("GET", "/dm/insights/anomalies"),
    nlQuery: (query) => request("POST", "/dm/insights/query", { body: { query } }),
  };

  window.DM = api;
})();
