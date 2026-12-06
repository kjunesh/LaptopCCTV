/* Motion event timeline with snapshots, linked recordings and cleanup. */

function byId(id) {
  return document.getElementById(id);
}

function eventCard(item, ctx, isAdmin) {
  const snapshot = item.snapshot_url
    ? `<img src="${ctx.esc(item.snapshot_url)}" alt="Motion snapshot" loading="lazy">`
    : `<div class="empty-thumb"><i class="bi bi-image"></i></div>`;
  const alertBadge = item.alert_sent
    ? '<span class="badge-soft ok"><i class="bi bi-send-check"></i>Alert sent</span>'
    : '<span class="badge-soft muted">No alert</span>';
  return `<article class="event-card" data-id="${item.id}">
    <button class="event-thumb p-0 border-0 bg-transparent w-100" type="button" data-action="snapshot" title="View snapshot">
      ${snapshot}
      <span class="badge-soft warning event-badge">${Number(item.area_percent || 0).toFixed(1)}% motion</span>
    </button>
    <div class="event-body">
      <div class="event-time">${ctx.esc(ctx.formatDate(item.occurred_at))}</div>
      <div class="event-meta">
        <span><i class="bi bi-camera-video me-1"></i>${ctx.esc(item.camera_name || "Camera")}</span>
        <span>${ctx.esc(ctx.timeAgo(item.occurred_at))}</span>
      </div>
      <div class="event-actions">
        ${isAdmin ? `<label class="form-check mb-0"><input class="form-check-input event-select" type="checkbox" value="${item.id}" aria-label="Select motion event"></label>` : ""}
        ${alertBadge}
        <div class="d-flex gap-1">
          ${item.recording_id ? '<button class="btn btn-ghost btn-sm" type="button" data-action="play" title="Play linked recording"><i class="bi bi-play-fill"></i></button>' : ""}
          ${isAdmin ? '<button class="btn btn-ghost btn-sm text-danger" type="button" data-action="delete" title="Delete event"><i class="bi bi-trash3"></i></button>' : ""}
        </div>
      </div>
    </div>
  </article>`;
}

export async function init(ctx) {
  const content = byId("pageContent");
  const isAdmin = ctx.user.role === "admin";
  const state = {
    page: 1,
    page_size: 24,
    camera: "",
    alerted: "",
    date_from: "",
    date_to: "",
  };
  let requestId = 0;
  let currentItems = [];
  const selected = new Set();

  function clearSelection() {
    selected.clear();
    refreshSelectionUi();
  }

  function refreshSelectionUi() {
    const button = byId("eventsBulkDelete");
    if (!button) return;
    button.disabled = selected.size === 0;
    byId("eventsSelectedCount").textContent = String(selected.size);
    const visible = currentItems.map((item) => item.id);
    const all = visible.length > 0 && visible.every((id) => selected.has(id));
    const some = visible.some((id) => selected.has(id));
    const selectAll = byId("eventsSelectAll");
    selectAll.checked = all;
    selectAll.indeterminate = some && !all;
  }

  content.innerHTML = `
    <section class="page-head">
      <div>
        <h2>Motion events</h2>
        <p>Every detected movement with a snapshot and linked recording.</p>
      </div>
      <div class="head-actions">
        <button class="btn btn-ghost" type="button" id="eventsRefresh"><i class="bi bi-arrow-clockwise me-2"></i>Refresh</button>
        ${isAdmin ? '<a class="btn btn-ghost" href="/settings#motion"><i class="bi bi-sliders me-2"></i>Motion settings</a>' : ""}
      </div>
    </section>

    <div class="stat-grid mb-3">
      <div class="stat-card"><div class="stat-icon"><i class="bi bi-activity"></i></div><div class="stat-label">All events</div><div class="stat-value" id="eventsTotal">—</div><div class="stat-sub">stored in the database</div></div>
      <div class="stat-card"><div class="stat-icon info"><i class="bi bi-calendar-day"></i></div><div class="stat-label">Today</div><div class="stat-value" id="eventsToday">—</div><div class="stat-sub">since midnight</div></div>
      <div class="stat-card"><div class="stat-icon warning"><i class="bi bi-radar"></i></div><div class="stat-label">Detector</div><div class="stat-value" id="detectorState">—</div><div class="stat-sub" id="detectorSub">—</div></div>
      <div class="stat-card"><div class="stat-icon danger"><i class="bi bi-bell"></i></div><div class="stat-label">Alerts</div><div class="stat-value" id="alertsSent">—</div><div class="stat-sub">events with delivered alerts</div></div>
    </div>

    <div class="table-panel mb-3">
      <div class="table-toolbar">
        <div class="filter-field">
          <label class="form-label" for="eventCamera">Camera</label>
          <select class="form-select" id="eventCamera"><option value="">All cameras</option></select>
        </div>
        <div class="filter-field">
          <label class="form-label" for="eventAlerted">Alerts</label>
          <select class="form-select" id="eventAlerted">
            <option value="">Any</option>
            <option value="yes">Alert sent</option>
            <option value="no">No alert</option>
          </select>
        </div>
        <div class="filter-field">
          <label class="form-label" for="eventFrom">From</label>
          <input class="form-control" id="eventFrom" type="date">
        </div>
        <div class="filter-field">
          <label class="form-label" for="eventTo">To</label>
          <input class="form-control" id="eventTo" type="date">
        </div>
        <div class="filter-field">
          <label class="form-label">&nbsp;</label>
          <button class="btn btn-ghost w-100" type="button" id="eventReset">Reset</button>
        </div>
        <div class="ms-auto small text-muted-soft align-self-center" id="eventCount"></div>
      </div>
    </div>

    ${isAdmin ? `
      <div class="bulk-bar d-flex flex-wrap align-items-center gap-3 mb-3">
        <div class="form-check mb-0">
          <input class="form-check-input" type="checkbox" id="eventsSelectAll">
          <label class="form-check-label small" for="eventsSelectAll">Select this page</label>
        </div>
        <button class="btn btn-ghost btn-sm text-danger" type="button" id="eventsBulkDelete" disabled>
          <i class="bi bi-trash3 me-1"></i>Delete selected <span id="eventsSelectedCount">(0)</span>
        </button>
        <span class="small text-muted-soft">Motion events and their snapshots are removed permanently.</span>
      </div>` : ""}

    <div id="eventsBody">
      <div class="empty-state"><div class="spinner-border text-primary" role="status"></div><p class="mt-3">Loading motion events…</p></div>
    </div>
    <div id="eventsPagination"></div>`;

  const body = byId("eventsBody");
  const pagination = byId("eventsPagination");

  function params() {
    const query = new URLSearchParams();
    query.set("page", String(state.page));
    query.set("page_size", String(state.page_size));
    for (const key of ["camera", "alerted", "date_from", "date_to"]) {
      if (state[key]) query.set(key, state[key]);
    }
    return query;
  }

  function updateCameraOptions(cameras) {
    const select = byId("eventCamera");
    const current = select.value;
    select.innerHTML = ['<option value="">All cameras</option>']
      .concat((cameras || []).map((camera) => `<option value="${ctx.esc(camera)}">${ctx.esc(camera)}</option>`))
      .join("");
    select.value = current;
  }

  function updateSummary(payload) {
    const summary = payload.summary || {};
    byId("eventsTotal").textContent = String(summary.total ?? 0);
    byId("eventsToday").textContent = String(summary.today ?? 0);
    const motion = payload.motion || {};
    const active = Boolean(motion.active);
    byId("detectorState").textContent = motion.enabled === false ? "Off" : active ? "Motion" : "Clear";
    byId("detectorState").className = `stat-value ${active ? "text-warning" : ""}`;
    byId("detectorSub").textContent = `Sensitivity ${motion.sensitivity ?? "—"} · threshold ${Number(motion.threshold_percent || 0).toFixed(1)}%`;
    byId("alertsSent").textContent = String(summary.alerted ?? 0);
  }

  function render(payload) {
    const items = payload.items || [];
    currentItems = items;
    updateSummary(payload);
    updateCameraOptions(payload.cameras);
    byId("eventCount").textContent = `${payload.total || 0} matching event${payload.total === 1 ? "" : "s"}`;
    if (!items.length) {
      body.innerHTML = ctx.renderEmpty(
        "bi-activity",
        "No motion events",
        state.camera || state.alerted || state.date_from || state.date_to
          ? "No events match these filters. Try widening the date range."
          : "When the motion detector triggers, an event with a snapshot will appear here."
      );
      pagination.innerHTML = "";
      refreshSelectionUi();
      return;
    }
    body.innerHTML = `<div class="event-grid">${items.map((item) => eventCard(item, ctx, isAdmin)).join("")}</div>`;
    body.querySelectorAll(".event-select").forEach((box) => {
      box.checked = selected.has(Number(box.value));
    });
    refreshSelectionUi();
    pagination.innerHTML = ctx.paginationHtml(payload.page || 1, payload.pages || 1, payload.total || 0);
  }

  async function load() {
    const current = ++requestId;
    try {
      const payload = await ctx.api(`/api/events?${params().toString()}`);
      if (current !== requestId) return;
      render(payload);
    } catch (error) {
      if (current !== requestId) return;
      body.innerHTML = `<div class="empty-state"><div class="empty-icon text-danger"><i class="bi bi-exclamation-octagon"></i></div><h3>Could not load events</h3><p>${ctx.esc(error.message)}</p></div>`;
      pagination.innerHTML = "";
    }
  }

  async function openSnapshot(id, title) {
    try {
      const event = await ctx.api(`/api/events/${id}`);
      if (!event.snapshot_url) {
        ctx.toast("This event has no snapshot on disk.", "warning");
        return;
      }
      ctx.openImageModal(event.snapshot_url, title || `Motion · ${ctx.formatShortDate(event.occurred_at)}`, `/api/events/${id}/snapshot/download`);
    } catch (error) {
      ctx.toast(error.message, "danger");
    }
  }

  async function playRecording(id, button) {
    if (button) ctx.setBusy(button, true, "");
    try {
      const event = await ctx.api(`/api/events/${id}`);
      const recording = event.recording;
      if (!recording || !recording.file_url) {
        ctx.toast("The linked recording is not available.", "warning");
        return;
      }
      ctx.openVideoModal(
        recording.file_url,
        `Event recording · ${ctx.formatShortDate(event.occurred_at)}`,
        [recording.duration_human, recording.size_human, recording.has_audio ? "audio" : ""].filter(Boolean).join(" · ")
      );
    } catch (error) {
      ctx.toast(error.message, "danger");
    } finally {
      if (button) ctx.setBusy(button, false);
    }
  }

  async function deleteEvent(id) {
    const confirmed = await ctx.confirmDialog({
      title: "Delete motion event?",
      message: "The event and its snapshot will be permanently deleted. Linked recordings are kept.",
      confirmText: "Delete",
      danger: true,
    });
    if (!confirmed) return;
    try {
      await ctx.api(`/api/events/${id}`, { method: "DELETE" });
      ctx.toast("Motion event deleted.", "success");
      load();
    } catch (error) {
      ctx.toast(error.message, "danger");
    }
  }

  body.addEventListener("change", (event) => {
    const box = event.target.closest(".event-select");
    if (!box) return;
    const id = Number(box.value);
    if (box.checked) selected.add(id);
    else selected.delete(id);
    refreshSelectionUi();
  });

  byId("eventsSelectAll")?.addEventListener("change", (event) => {
    for (const item of currentItems) {
      if (event.target.checked) selected.add(item.id);
      else selected.delete(item.id);
    }
    body.querySelectorAll(".event-select").forEach((box) => { box.checked = event.target.checked; });
    refreshSelectionUi();
  });

  async function deleteSelected() {
    const ids = [...selected];
    if (!ids.length) return;
    const confirmed = await ctx.confirmDialog({
      title: `Delete ${ids.length} motion event${ids.length === 1 ? "" : "s"}?`,
      message: "The selected events and their snapshots will be permanently deleted. Linked recordings are kept.",
      confirmText: `Delete ${ids.length}`,
      danger: true,
    });
    if (!confirmed) return;
    const button = byId("eventsBulkDelete");
    ctx.setBusy(button, true, "");
    try {
      const result = await ctx.api("/api/events/delete", { method: "POST", body: { ids } });
      ctx.toast(`Deleted ${result.deleted ?? ids.length} motion event${ids.length === 1 ? "" : "s"}.`, "success");
      selected.clear();
      load();
    } catch (error) {
      ctx.toast(error.message, "danger");
    } finally {
      ctx.setBusy(button, false);
    }
  }

  byId("eventsBulkDelete")?.addEventListener("click", deleteSelected);

  body.addEventListener("click", (event) => {
    const button = event.target.closest("[data-action]");
    if (!button) return;
    const card = button.closest("[data-id]");
    const id = card ? Number(card.dataset.id) : 0;
    if (!id) return;
    const action = button.dataset.action;
    const item = currentItems.find((entry) => entry.id === id);
    if (action === "snapshot") openSnapshot(id, item ? `Motion · ${ctx.formatShortDate(item.occurred_at)}` : "Motion snapshot");
    else if (action === "play") playRecording(id, button);
    else if (action === "delete") deleteEvent(id);
  });

  pagination.addEventListener("click", (event) => {
    const button = event.target.closest("[data-page-number]");
    if (!button || button.parentElement.classList.contains("disabled")) return;
    const page = Number(button.dataset.pageNumber);
    if (!page || page < 1) return;
    state.page = page;
    clearSelection();
    load();
    body.scrollIntoView({ behavior: "smooth", block: "start" });
  });

  for (const [id, key] of [
    ["eventCamera", "camera"],
    ["eventAlerted", "alerted"],
    ["eventFrom", "date_from"],
    ["eventTo", "date_to"],
  ]) {
    byId(id).addEventListener("change", (event) => {
      state[key] = event.target.value;
      state.page = 1;
      clearSelection();
      load();
    });
  }

  byId("eventReset").addEventListener("click", () => {
    state.page = 1;
    state.camera = "";
    state.alerted = "";
    state.date_from = "";
    state.date_to = "";
    byId("eventCamera").value = "";
    byId("eventAlerted").value = "";
    byId("eventFrom").value = "";
    byId("eventTo").value = "";
    clearSelection();
    load();
  });

  byId("eventsRefresh").addEventListener("click", load);
  setInterval(() => {
    if (!document.hidden) load();
  }, 30000);
  load();
}
