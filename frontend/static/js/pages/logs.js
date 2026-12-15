/* Application logs and the administrator audit trail. */

function byId(id) {
  return document.getElementById(id);
}

function levelClass(line) {
  if (/\b(ERROR|CRITICAL|EXCEPTION|TRACEBACK)\b/i.test(line)) return "error";
  if (/\bWARNING\b/i.test(line)) return "warning";
  if (/\bINFO\b/i.test(line)) return "info";
  if (/\bDEBUG\b/i.test(line)) return "debug";
  return "";
}

function safeFileName(name) {
  return encodeURIComponent(name);
}

export async function init(ctx) {
  const content = byId("pageContent");
  const state = {
    tab: "application",
    file: new URLSearchParams(window.location.search).get("file") || "app.log",
    lines: 300,
    auto: true,
    auditPage: 1,
    auditPageSize: 40,
    auditQ: "",
    auditAction: "",
    auditFrom: "",
    auditTo: "",
  };
  let logTimer = null;
  let auditLoaded = false;
  let requestId = 0;

  content.innerHTML = `
    <section class="page-head">
      <div>
        <h2>Logs</h2>
        <p>Inspect server output and a complete record of administrative actions.</p>
      </div>
      <div class="head-actions">
        <a class="btn btn-ghost" href="/system"><i class="bi bi-cpu me-2"></i>System information</a>
        <button class="btn btn-ghost" type="button" id="logsRefreshAll"><i class="bi bi-arrow-clockwise me-2"></i>Refresh</button>
      </div>
    </section>

    <div class="d-flex flex-wrap gap-2 mb-3" role="tablist" aria-label="Log type">
      <button class="btn btn-primary" type="button" id="tabApplication" role="tab" aria-selected="true" aria-controls="applicationPanel">
        <i class="bi bi-terminal me-2"></i>Application log
      </button>
      <button class="btn btn-ghost" type="button" id="tabAudit" role="tab" aria-selected="false" aria-controls="auditPanel">
        <i class="bi bi-shield-check me-2"></i>Audit trail
      </button>
    </div>

    <section id="applicationPanel" role="tabpanel" aria-labelledby="tabApplication">
      <div class="table-panel">
        <div class="table-toolbar log-toolbar">
          <div class="filter-field grow">
            <label class="form-label" for="logFile">File</label>
            <select class="form-select" id="logFile"></select>
          </div>
          <div class="filter-field">
            <label class="form-label" for="logLines">Lines</label>
            <select class="form-select" id="logLines">
              <option value="100">100</option>
              <option value="300" selected>300</option>
              <option value="500">500</option>
              <option value="1000">1000</option>
              <option value="2000">2000</option>
            </select>
          </div>
          <div class="filter-field">
            <label class="form-label">Follow</label>
            <div class="form-check form-switch pt-2">
              <input class="form-check-input" type="checkbox" role="switch" id="logAuto" checked>
              <label class="form-check-label" for="logAuto">Auto-refresh</label>
            </div>
          </div>
          <div class="filter-field ms-auto">
            <label class="form-label">&nbsp;</label>
            <div class="d-flex gap-2">
              <button class="btn btn-ghost" type="button" id="logRefresh"><i class="bi bi-arrow-clockwise me-2"></i>Refresh</button>
              <button class="btn btn-ghost" type="button" id="logDownload"><i class="bi bi-download me-2"></i>Download</button>
            </div>
          </div>
        </div>
        <div class="log-view" id="logView"><span class="log-empty">Loading log file…</span></div>
        <div class="pagination-bar">
          <span id="logMeta">—</span>
          <span id="logUpdated">—</span>
        </div>
      </div>
    </section>

    <section id="auditPanel" role="tabpanel" aria-labelledby="tabAudit" class="d-none">
      <div class="table-panel">
        <div class="table-toolbar">
          <div class="filter-field grow">
            <label class="form-label" for="auditQ">Search</label>
            <input class="form-control" id="auditQ" placeholder="User, IP or detail…" autocomplete="off">
          </div>
          <div class="filter-field">
            <label class="form-label" for="auditAction">Action</label>
            <select class="form-select" id="auditAction"><option value="">All actions</option></select>
          </div>
          <div class="filter-field">
            <label class="form-label" for="auditFrom">From</label>
            <input class="form-control" id="auditFrom" type="date">
          </div>
          <div class="filter-field">
            <label class="form-label" for="auditTo">To</label>
            <input class="form-control" id="auditTo" type="date">
          </div>
          <div class="filter-field">
            <label class="form-label">&nbsp;</label>
            <button class="btn btn-ghost w-100" type="button" id="auditReset">Reset</button>
          </div>
        </div>
        <div id="auditBody">
          <div class="empty-state"><div class="spinner-border text-primary" role="status"></div><p class="mt-3">Loading audit trail…</p></div>
        </div>
        <div id="auditPagination"></div>
      </div>
    </section>`;

  const logView = byId("logView");
  const logMeta = byId("logMeta");
  const logUpdated = byId("logUpdated");

  function renderTabs() {
    const application = state.tab === "application";
    byId("tabApplication").className = `btn ${application ? "btn-primary" : "btn-ghost"}`;
    byId("tabApplication").setAttribute("aria-selected", String(application));
    byId("tabAudit").className = `btn ${application ? "btn-ghost" : "btn-primary"}`;
    byId("tabAudit").setAttribute("aria-selected", String(!application));
    byId("applicationPanel").classList.toggle("d-none", !application);
    byId("auditPanel").classList.toggle("d-none", application);
    if (!application && !auditLoaded) loadAudit();
  }

  function isAtBottom() {
    return logView.scrollHeight - logView.scrollTop - logView.clientHeight < 60;
  }

  function renderLog(payload) {
    const lines = payload.lines || [];
    if (!lines.length) {
      logView.innerHTML = '<span class="log-empty">This log file is empty.</span>';
    } else {
      logView.innerHTML = lines
        .map((line) => {
          const level = levelClass(line);
          return `<span class="log-line ${level}">${ctx.esc(line)}</span>`;
        })
        .join("");
    }
    logMeta.textContent = `${lines.length} line${lines.length === 1 ? "" : "s"} · ${payload.file || state.file}`;
    logUpdated.textContent = `Updated ${new Date().toLocaleTimeString()}`;
  }

  async function loadLog(follow = true) {
    const current = ++requestId;
    const shouldFollow = follow && isAtBottom();
    const previousTop = logView.scrollTop;
    try {
      const payload = await ctx.api(`/api/logs?file=${safeFileName(state.file)}&lines=${state.lines}`);
      if (current !== requestId) return;
      renderLog(payload);
      if (shouldFollow) logView.scrollTop = logView.scrollHeight;
      else logView.scrollTop = Math.min(previousTop, logView.scrollHeight - logView.clientHeight);
    } catch (error) {
      if (current !== requestId) return;
      logView.innerHTML = `<span class="log-line error">${ctx.esc(error.message)}</span>`;
      logUpdated.textContent = "Update failed";
    }
  }

  async function loadFiles() {
    try {
      const payload = await ctx.api("/api/logs/files");
      const files = payload.items || [];
      const select = byId("logFile");
      if (!files.length) {
        select.innerHTML = '<option value="app.log">app.log</option>';
        state.file = "app.log";
        return;
      }
      select.innerHTML = files
        .map((file) => `<option value="${ctx.esc(file.name)}">${ctx.esc(file.name)} · ${ctx.formatBytes(file.size)}</option>`)
        .join("");
      const preferred = files.find((file) => file.name === state.file)
        || files.find((file) => file.name === "app.log")
        || files[0];
      state.file = preferred.name;
      select.value = state.file;
    } catch (error) {
      ctx.toast(error.message, "warning");
    }
  }

  async function loadAudit() {
    auditLoaded = true;
    const body = byId("auditBody");
    const pagination = byId("auditPagination");
    try {
      const params = new URLSearchParams({
        page: String(state.auditPage),
        page_size: String(state.auditPageSize),
      });
      if (state.auditQ) params.set("q", state.auditQ);
      if (state.auditAction) params.set("action", state.auditAction);
      if (state.auditFrom) params.set("date_from", state.auditFrom);
      if (state.auditTo) params.set("date_to", state.auditTo);
      const payload = await ctx.api(`/api/audit?${params.toString()}`);
      const actionSelect = byId("auditAction");
      const currentAction = actionSelect.value;
      actionSelect.innerHTML = ['<option value="">All actions</option>']
        .concat((payload.actions || []).map((action) => `<option value="${ctx.esc(action)}">${ctx.esc(action)}</option>`))
        .join("");
      actionSelect.value = currentAction;
      const items = payload.items || [];
      if (!items.length) {
        body.innerHTML = ctx.renderEmpty("bi-shield-check", "No audit entries", "Administrative actions and sign-in attempts will be recorded here.");
        pagination.innerHTML = "";
        return;
      }
      body.innerHTML = `<div class="table-responsive">
        <table class="table table-hover align-middle">
          <thead><tr><th>Time</th><th>User</th><th>IP</th><th>Action</th><th>Detail</th></tr></thead>
          <tbody>${items
            .map(
              (item) => `<tr>
                <td class="text-nowrap">${ctx.esc(ctx.formatDate(item.at))}</td>
                <td>${item.username ? ctx.esc(item.username) : '<span class="text-muted-soft">system</span>'}</td>
                <td class="mono">${ctx.esc(item.ip || "—")}</td>
                <td><span class="badge-soft muted">${ctx.esc(item.action)}</span></td>
                <td class="text-muted-soft">${ctx.esc(item.detail || "")}</td>
              </tr>`
            )
            .join("")}</tbody>
        </table>
      </div>`;
      pagination.innerHTML = ctx.paginationHtml(payload.page || 1, payload.pages || 1, payload.total || 0);
    } catch (error) {
      body.innerHTML = `<div class="empty-state"><div class="empty-icon text-danger"><i class="bi bi-exclamation-octagon"></i></div><h3>Could not load the audit trail</h3><p>${ctx.esc(error.message)}</p></div>`;
      pagination.innerHTML = "";
    }
  }

  function scheduleAutoRefresh() {
    clearInterval(logTimer);
    logTimer = setInterval(() => {
      if (state.tab !== "application" || !state.auto || document.hidden) return;
      loadLog(true);
    }, 3000);
  }

  byId("tabApplication").addEventListener("click", () => {
    state.tab = "application";
    renderTabs();
    loadLog(true);
  });

  byId("tabAudit").addEventListener("click", () => {
    state.tab = "audit";
    renderTabs();
  });

  byId("logFile").addEventListener("change", (event) => {
    state.file = event.target.value;
    loadLog(true);
  });

  byId("logLines").addEventListener("change", (event) => {
    state.lines = Number(event.target.value) || 300;
    loadLog(true);
  });

  byId("logAuto").addEventListener("change", (event) => {
    state.auto = event.target.checked;
    try {
      localStorage.setItem("laptopcctv-log-auto", state.auto ? "1" : "0");
    } catch (error) {
      /* ignore */
    }
    scheduleAutoRefresh();
  });

  byId("logRefresh").addEventListener("click", () => loadLog(true));
  byId("logDownload").addEventListener("click", () => {
    ctx.downloadFile(`/api/logs/download?file=${safeFileName(state.file)}`, state.file);
  });

  byId("auditQ").addEventListener(
    "input",
    (() => {
      let timer = null;
      return (event) => {
        clearTimeout(timer);
        timer = setTimeout(() => {
          state.auditQ = event.target.value.trim();
          state.auditPage = 1;
          loadAudit();
        }, 320);
      };
    })()
  );

  for (const [id, key] of [
    ["auditAction", "auditAction"],
    ["auditFrom", "auditFrom"],
    ["auditTo", "auditTo"],
  ]) {
    byId(id).addEventListener("change", (event) => {
      state[key] = event.target.value;
      state.auditPage = 1;
      loadAudit();
    });
  }

  byId("auditReset").addEventListener("click", () => {
    state.auditQ = "";
    state.auditAction = "";
    state.auditFrom = "";
    state.auditTo = "";
    state.auditPage = 1;
    byId("auditQ").value = "";
    byId("auditAction").value = "";
    byId("auditFrom").value = "";
    byId("auditTo").value = "";
    loadAudit();
  });

  byId("auditPagination").addEventListener("click", (event) => {
    const button = event.target.closest("[data-page-number]");
    if (!button || button.parentElement.classList.contains("disabled")) return;
    const page = Number(button.dataset.pageNumber);
    if (!page || page < 1) return;
    state.auditPage = page;
    loadAudit();
  });

  byId("logsRefreshAll").addEventListener("click", () => {
    loadFiles().then(() => loadLog(true));
    if (state.tab === "audit") loadAudit();
  });

  try {
    if (localStorage.getItem("laptopcctv-log-auto") === "0") {
      state.auto = false;
      byId("logAuto").checked = false;
    }
  } catch (error) {
    /* ignore */
  }

  renderTabs();
  await loadFiles();
  await loadLog(true);
  scheduleAutoRefresh();
}
