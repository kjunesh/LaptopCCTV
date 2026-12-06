/* Recording library with filters, playback, downloads and deletion. */

function byId(id) {
  return document.getElementById(id);
}

const MODE_LABELS = {
  motion: "Motion",
  continuous: "Continuous",
  off: "Manual",
};

function statusBadge(status) {
  switch (status) {
    case "ready":
      return '<span class="badge-soft ok"><span class="status-dot status-dot-ok"></span>Ready</span>';
    case "recording":
      return '<span class="badge-soft danger"><span class="status-dot status-dot-danger status-dot-pulse"></span>Recording</span>';
    case "processing":
      return '<span class="badge-soft warning"><span class="status-dot status-dot-warn"></span>Processing</span>';
    case "failed":
      return '<span class="badge-soft danger"><span class="status-dot status-dot-danger"></span>Failed</span>';
    default:
      return `<span class="badge-soft muted">${status || "Unknown"}</span>`;
  }
}

export async function init(ctx) {
  const content = byId("pageContent");
  const isAdmin = ctx.user.role === "admin";
  const state = {
    page: 1,
    page_size: 20,
    q: "",
    mode: "",
    status: "",
    camera: "",
    date_from: "",
    date_to: "",
  };

  content.innerHTML = `
    <section class="page-head">
      <div>
        <h2>Recordings</h2>
        <p>Browse, play and download footage stored on this laptop.</p>
      </div>
      <div class="head-actions">
        <button class="btn btn-ghost" type="button" id="recordingsRefresh"><i class="bi bi-arrow-clockwise me-2"></i>Refresh</button>
        ${isAdmin ? '<a class="btn btn-ghost" href="/settings#recording"><i class="bi bi-sliders me-2"></i>Recording settings</a>' : ""}
      </div>
    </section>

    <div class="stat-grid mb-3" id="recordingStats">
      <div class="stat-card"><div class="stat-icon"><i class="bi bi-camera-replay"></i></div><div class="stat-label">Recordings</div><div class="stat-value" id="statTotal">—</div><div class="stat-sub" id="statReady">— ready</div></div>
      <div class="stat-card"><div class="stat-icon info"><i class="bi bi-hdd"></i></div><div class="stat-label">Storage used</div><div class="stat-value" id="statBytes">—</div><div class="stat-sub" id="statDiskFree">— free on disk</div></div>
      <div class="stat-card"><div class="stat-icon warning"><i class="bi bi-calendar-check"></i></div><div class="stat-label">Retention</div><div class="stat-value" id="statRetention">—</div><div class="stat-sub" id="statMaxStorage">— storage cap</div></div>
      <div class="stat-card"><div class="stat-icon danger"><i class="bi bi-record-circle"></i></div><div class="stat-label">Recorder</div><div class="stat-value" id="statRecorder">—</div><div class="stat-sub" id="statRecorderSub">—</div></div>
    </div>

    <div class="table-panel">
      <div class="table-toolbar">
        <div class="filter-field grow">
          <label class="form-label" for="filterQ">Search</label>
          <input class="form-control" id="filterQ" placeholder="File name or camera…" autocomplete="off">
        </div>
        <div class="filter-field">
          <label class="form-label" for="filterMode">Mode</label>
          <select class="form-select" id="filterMode">
            <option value="">All modes</option>
            <option value="motion">Motion</option>
            <option value="continuous">Continuous</option>
          </select>
        </div>
        <div class="filter-field">
          <label class="form-label" for="filterStatus">Status</label>
          <select class="form-select" id="filterStatus">
            <option value="">All statuses</option>
            <option value="ready">Ready</option>
            <option value="recording">Recording</option>
            <option value="processing">Processing</option>
            <option value="failed">Failed</option>
          </select>
        </div>
        <div class="filter-field">
          <label class="form-label" for="filterCamera">Camera</label>
          <select class="form-select" id="filterCamera"><option value="">All cameras</option></select>
        </div>
        <div class="filter-field">
          <label class="form-label" for="filterFrom">From</label>
          <input class="form-control" id="filterFrom" type="date">
        </div>
        <div class="filter-field">
          <label class="form-label" for="filterTo">To</label>
          <input class="form-control" id="filterTo" type="date">
        </div>
        <div class="filter-field">
          <label class="form-label">&nbsp;</label>
          <button class="btn btn-ghost w-100" type="button" id="filterReset">Reset</button>
        </div>
      </div>

      ${isAdmin ? `
        <div class="bulk-bar d-flex flex-wrap align-items-center gap-3 px-3 py-2 border-bottom">
          <div class="form-check mb-0">
            <input class="form-check-input" type="checkbox" id="recordingsSelectAll">
            <label class="form-check-label small" for="recordingsSelectAll">Select this page</label>
          </div>
          <button class="btn btn-ghost btn-sm text-danger" type="button" id="recordingsBulkDelete" disabled>
            <i class="bi bi-trash3 me-1"></i>Delete selected <span id="recordingsSelectedCount">(0)</span>
          </button>
          <span class="small text-muted-soft">Recordings still being written are skipped.</span>
        </div>` : ""}

      <div id="recordingsBody">
        <div class="empty-state"><div class="spinner-border text-primary" role="status"></div><p class="mt-3">Loading recordings…</p></div>
      </div>
      <div id="recordingsPagination"></div>
    </div>`;

  const body = byId("recordingsBody");
  const pagination = byId("recordingsPagination");
  let requestId = 0;
  let currentItems = [];
  const selected = new Set();

  function clearSelection() {
    selected.clear();
    refreshSelectionUi();
  }

  function refreshSelectionUi() {
    const button = byId("recordingsBulkDelete");
    if (!button) return;
    button.disabled = selected.size === 0;
    byId("recordingsSelectedCount").textContent = String(selected.size);
    const selectable = currentItems.filter((item) => !["recording", "processing"].includes(item.status));
    const all = selectable.length > 0 && selectable.every((item) => selected.has(item.id));
    const some = selectable.some((item) => selected.has(item.id));
    const selectAll = byId("recordingsSelectAll");
    selectAll.checked = all;
    selectAll.indeterminate = some && !all;
    const headerSelect = byId("recordingsHeaderSelect");
    if (headerSelect) {
      headerSelect.checked = all;
      headerSelect.indeterminate = some && !all;
    }
  }

  function filters() {
    const params = new URLSearchParams();
    params.set("page", String(state.page));
    params.set("page_size", String(state.page_size));
    for (const key of ["q", "mode", "status", "camera", "date_from", "date_to"]) {
      if (state[key]) params.set(key, state[key]);
    }
    return params;
  }

  function updateSummary(summary) {
    if (!summary) return;
    byId("statTotal").textContent = String(summary.count ?? 0);
    byId("statReady").textContent = `${summary.ready ?? 0} ready`;
    byId("statBytes").textContent = summary.bytes_human || "0 B";
    byId("statDiskFree").textContent = `${summary.disk_free_human || "—"} free on disk`;
    byId("statRetention").textContent = `${summary.retention_days ?? "—"} days`;
    byId("statMaxStorage").textContent = `${summary.max_storage_gb ?? "—"} GB cap`;
  }

  function updateRecorder(recorder) {
    if (!recorder) return;
    const value = byId("statRecorder");
    const sub = byId("statRecorderSub");
    if (recorder.active) {
      value.textContent = "Recording";
      sub.textContent = `${recorder.mode || "motion"} · ${recorder.encoder || "encoder"}`;
      value.classList.add("text-danger");
    } else {
      value.textContent = recorder.mode === "off" ? "Off" : "Standby";
      sub.textContent = recorder.mode === "off" ? "Recording disabled" : `${recorder.encoder || "encoder"} ready`;
      value.classList.remove("text-danger");
    }
  }

  function updateCameraOptions(cameras) {
    const select = byId("filterCamera");
    const current = select.value;
    const options = ['<option value="">All cameras</option>'];
    for (const camera of cameras || []) {
      options.push(`<option value="${ctx.esc(camera)}">${ctx.esc(camera)}</option>`);
    }
    select.innerHTML = options.join("");
    select.value = current;
  }

  function rowHtml(item) {
    const playable = item.status === "ready" && item.file_url;
    const thumb = item.thumbnail_url
      ? `<button class="p-0 border-0 bg-transparent" type="button" data-action="thumbnail" data-url="${ctx.esc(item.thumbnail_url)}" data-title="${ctx.esc(item.file || "Recording")}" title="Preview thumbnail"><img class="thumb" src="${ctx.esc(item.thumbnail_url)}" alt="Recording thumbnail" loading="lazy"></button>`
      : '<div class="thumb-fallback"><i class="bi bi-film"></i></div>';
    const date = ctx.formatDate(item.started_at);
    const selectable = !["recording", "processing"].includes(item.status);
    return `<tr data-id="${item.id}">
      ${isAdmin ? `<td><input class="form-check-input recording-select" type="checkbox" value="${item.id}" aria-label="Select recording" ${selectable ? "" : 'disabled title="Recording in progress"'}></td>` : ""}
      <td>${thumb}</td>
      <td>
        <div class="fw-semibold">${ctx.esc(date)}</div>
        <div class="text-muted-soft mono">${ctx.esc(item.file || `recording-${item.id}`)}</div>
      </td>
      <td>${ctx.esc(item.duration_human || "0:00")}</td>
      <td>${ctx.esc(item.size_human || "0 B")}</td>
      <td><span class="badge-soft muted">${ctx.esc(MODE_LABELS[item.mode] || item.mode || "—")}</span></td>
      <td>${statusBadge(item.status)}${item.has_audio ? '<span class="badge-soft info ms-1"><i class="bi bi-mic-fill"></i></span>' : ""}</td>
      <td>
        <div class="row-actions">
          <button class="btn btn-ghost btn-sm" type="button" data-action="play" ${playable ? "" : "disabled"} title="Play"><i class="bi bi-play-fill"></i></button>
          <button class="btn btn-ghost btn-sm" type="button" data-action="download" ${playable ? "" : "disabled"} title="Download"><i class="bi bi-download"></i></button>
          ${isAdmin ? '<button class="btn btn-ghost btn-sm text-danger" type="button" data-action="delete" title="Delete"><i class="bi bi-trash3"></i></button>' : ""}
        </div>
      </td>
    </tr>`;
  }

  function render(payload) {
    updateSummary(payload.summary);
    updateRecorder(payload.recorder);
    updateCameraOptions(payload.cameras);
    const items = payload.items || [];
    currentItems = items;
    if (!items.length) {
      body.innerHTML = ctx.renderEmpty(
        "bi-camera-replay",
        "No recordings found",
        state.q || state.mode || state.status || state.camera || state.date_from || state.date_to
          ? "Try clearing the filters to see all stored footage."
          : "Recordings will appear here once the recorder has captured footage."
      );
      pagination.innerHTML = "";
      refreshSelectionUi();
      return;
    }
    body.innerHTML = `<div class="table-responsive">
      <table class="table table-hover align-middle">
        <thead>
          <tr>${isAdmin ? '<th style="width: 2.5rem;"><input class="form-check-input" type="checkbox" id="recordingsHeaderSelect" aria-label="Select all recordings on this page"></th>' : ""}<th>Preview</th><th>Started</th><th>Duration</th><th>Size</th><th>Mode</th><th>Status</th><th class="text-end">Actions</th></tr>
        </thead>
        <tbody>${items.map(rowHtml).join("")}</tbody>
      </table>
    </div>`;
    body.querySelectorAll(".recording-select").forEach((box) => {
      box.checked = selected.has(Number(box.value));
    });
    refreshSelectionUi();
    pagination.innerHTML = ctx.paginationHtml(payload.page || 1, payload.pages || 1, payload.total || 0);
  }

  async function load() {
    const current = ++requestId;
    body.innerHTML = `<div class="empty-state"><div class="spinner-border text-primary" role="status"></div><p class="mt-3">Loading recordings…</p></div>`;
    try {
      const payload = await ctx.api(`/api/recordings?${filters().toString()}`);
      if (current !== requestId) return;
      render(payload);
    } catch (error) {
      if (current !== requestId) return;
      body.innerHTML = `<div class="empty-state"><div class="empty-icon text-danger"><i class="bi bi-exclamation-octagon"></i></div><h3>Could not load recordings</h3><p>${ctx.esc(error.message)}</p></div>`;
      pagination.innerHTML = "";
    }
  }

  async function playRecording(id, button) {
    if (button) ctx.setBusy(button, true, "");
    try {
      const item = await ctx.api(`/api/recordings/${id}`);
      if (!item.file_url) {
        ctx.toast("The recording file is not available on disk.", "warning");
        return;
      }
      const subtitle = [item.duration_human, item.size_human, item.mode ? MODE_LABELS[item.mode] || item.mode : "", item.has_audio ? "audio" : ""]
        .filter(Boolean)
        .join(" · ");
      ctx.openVideoModal(item.file_url, `Recording · ${ctx.formatShortDate(item.started_at)}`, subtitle);
    } catch (error) {
      ctx.toast(error.message, "danger");
    } finally {
      if (button) ctx.setBusy(button, false);
    }
  }

  async function deleteRecording(id, file) {
    const confirmed = await ctx.confirmDialog({
      title: "Delete recording?",
      message: `"${file || `Recording ${id}`}" and its thumbnail will be permanently removed. This cannot be undone.`,
      confirmText: "Delete",
      danger: true,
    });
    if (!confirmed) return;
    try {
      await ctx.api(`/api/recordings/${id}`, { method: "DELETE" });
      ctx.toast("Recording deleted.", "success");
      load();
    } catch (error) {
      ctx.toast(error.message, "danger");
    }
  }

  function setPageSelection(checked) {
    for (const item of currentItems) {
      if (["recording", "processing"].includes(item.status)) continue;
      if (checked) selected.add(item.id);
      else selected.delete(item.id);
    }
    body.querySelectorAll(".recording-select").forEach((box) => { box.checked = checked && !box.disabled; });
    refreshSelectionUi();
  }

  body.addEventListener("change", (event) => {
    const box = event.target.closest(".recording-select");
    if (!box) return;
    const id = Number(box.value);
    if (box.checked) selected.add(id);
    else selected.delete(id);
    refreshSelectionUi();
  });

  byId("recordingsSelectAll")?.addEventListener("change", (event) => setPageSelection(event.target.checked));
  byId("recordingsHeaderSelect")?.addEventListener("change", (event) => setPageSelection(event.target.checked));

  async function deleteSelected() {
    const ids = [...selected];
    if (!ids.length) return;
    const confirmed = await ctx.confirmDialog({
      title: `Delete ${ids.length} recording${ids.length === 1 ? "" : "s"}?`,
      message: "The selected recordings and their thumbnails will be permanently removed. Recordings still being written are skipped.",
      confirmText: `Delete ${ids.length}`,
      danger: true,
    });
    if (!confirmed) return;
    const button = byId("recordingsBulkDelete");
    ctx.setBusy(button, true, "");
    try {
      const result = await ctx.api("/api/recordings/delete", { method: "POST", body: { ids } });
      ctx.toast(`Deleted ${result.deleted ?? ids.length} recording${ids.length === 1 ? "" : "s"}.`, "success");
      selected.clear();
      load();
    } catch (error) {
      ctx.toast(error.message, "danger");
    } finally {
      ctx.setBusy(button, false);
    }
  }

  byId("recordingsBulkDelete")?.addEventListener("click", deleteSelected);

  body.addEventListener("click", (event) => {
    const button = event.target.closest("[data-action]");
    if (!button) return;
    const row = button.closest("tr[data-id]");
    const id = row ? Number(row.dataset.id) : 0;
    const action = button.dataset.action;
    if (action === "thumbnail") {
      ctx.openImageModal(button.dataset.url, button.dataset.title || "Recording thumbnail", button.dataset.url);
      return;
    }
    if (!id) return;
    const item = currentItems.find((entry) => entry.id === id);
    if (action === "play") playRecording(id, button);
    else if (action === "delete") deleteRecording(id, item ? item.file : "");
    else if (action === "download") {
      if (item && item.download_url) ctx.downloadFile(item.download_url, item.file);
      else {
        ctx.api(`/api/recordings/${id}`).then((recording) => {
          if (recording.download_url) ctx.downloadFile(recording.download_url, recording.file);
          else ctx.toast("The recording file is not available.", "warning");
        }).catch((error) => ctx.toast(error.message, "danger"));
      }
    }
  });

  pagination.addEventListener("click", (event) => {
    const button = event.target.closest("[data-page-number]");
    if (!button || button.parentElement.classList.contains("disabled")) return;
    const page = Number(button.dataset.pageNumber);
    if (!page || page < 1) return;
    state.page = page;
    clearSelection();
    load();
  });

  byId("filterQ").addEventListener(
    "input",
    (() => {
      let timer = null;
      return (event) => {
        clearTimeout(timer);
        timer = setTimeout(() => {
          state.q = event.target.value.trim();
          state.page = 1;
          clearSelection();
          load();
        }, 320);
      };
    })()
  );

  for (const [id, key] of [
    ["filterMode", "mode"],
    ["filterStatus", "status"],
    ["filterCamera", "camera"],
    ["filterFrom", "date_from"],
    ["filterTo", "date_to"],
  ]) {
    byId(id).addEventListener("change", (event) => {
      state[key] = event.target.value;
      state.page = 1;
      clearSelection();
      load();
    });
  }

  byId("filterReset").addEventListener("click", () => {
    state.page = 1;
    state.q = "";
    state.mode = "";
    state.status = "";
    state.camera = "";
    state.date_from = "";
    state.date_to = "";
    byId("filterQ").value = "";
    byId("filterMode").value = "";
    byId("filterStatus").value = "";
    byId("filterCamera").value = "";
    byId("filterFrom").value = "";
    byId("filterTo").value = "";
    clearSelection();
    load();
  });

  byId("recordingsRefresh").addEventListener("click", load);

  load();
}
