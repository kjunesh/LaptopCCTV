/* Lycan Guard tab: status, controls, tracked subjects, triggers and chat.
   Names, cameras and descriptions are instance config, never baked into code.
   Full logs live in the main Logs page (lycan-guard.log), not here. */

function byId(id) {
  return document.getElementById(id);
}

function metric(label, value, tone = "") {
  return `<div class="col-6 col-xl-3">
    <div class="card border-0 shadow-sm h-100">
      <div class="card-body p-3">
        <div class="text-secondary small text-uppercase">${label}</div>
        <div class="fs-6 fw-semibold ${tone}">${value}</div>
      </div>
    </div>
  </div>`;
}

function dogStateBadge(state) {
  const map = {
    away: ["muted", "bi-moon"],
    resting: ["muted", "bi-pause-circle"],
    active: ["ok", "bi-app-indicator"],
    howling: ["danger", "bi-soundwave"],
  };
  const [tone, icon] = map[state] || map.away;
  return `<span class="badge-soft ${tone}"><i class="bi ${icon} me-1"></i>${ctxGlobal.esc(state || "away")}</span>`;
}

function setGuardBadge(el, tone, text) {
  if (!el) return;
  el.className = `badge-soft ${tone || "muted"}`;
  el.textContent = text;
}

let ctxGlobal = null;
let guardDogs = [];
let guardCameras = [];

function populateDogSelects(dogs) {
  guardDogs = dogs || [];
  for (const id of ["triggerDog", "enrollDog", "cfgDog"]) {
    const select = byId(id);
    if (!select) continue;
    const previous = select.value;
    select.innerHTML = guardDogs.length
      ? guardDogs.map((dog) => `<option value="${ctxGlobal.esc(dog.id)}">${ctxGlobal.esc(dog.name || dog.id)}${dog.color ? ` — ${ctxGlobal.esc(dog.color)}` : ""}</option>`).join("")
      : '<option value="">No subjects configured</option>';
    if (guardDogs.some((dog) => dog.id === previous)) select.value = previous;
  }
  fillSubjectForm();
}

function populateCameraSelects(data) {
  const cameras = ((data.camera_status && data.camera_status.cameras) || []).filter((cam) => cam.enabled !== false);
  for (const id of ["enrollCamera", "identifyCamera", "guardChatCamera"]) {
    const select = byId(id);
    if (!select) continue;
    const previous = select.value;
    const keepEmpty = id === "guardChatCamera";
    const subject = id === "guardChatCamera" ? (data.cameras || [])[0] : undefined;
    select.innerHTML = (keepEmpty ? '<option value="">No frame</option>' : "") + cameras.map((cam) =>
      `<option value="${ctxGlobal.esc(cam.id)}">${ctxGlobal.esc(cam.name || cam.id)}</option>`).join("");
    if (cameras.some((cam) => cam.id === previous) || (keepEmpty && !previous)) {
      select.value = previous || (subject && cameras.some((cam) => cam.id === subject) ? subject : "");
    }
  }
}

function renderSystem(system) {
  const el = byId("guardSystem");
  if (!el) return;
  const s = (system && system.summary) || {};
  const issues = (system && system.issues) || [];
  if (!system || (!system.ok && !Object.keys(s).length)) {
    el.innerHTML = '<div class="text-secondary">System checks are disabled or have not run yet.</div>';
    return;
  }
  const rows = [
    ["Host", s.hostname || "\u2014"],
    ["CPU", s.cpu_percent ? Number(s.cpu_percent).toFixed(0) + "%" : "\u2014"],
    ["Memory available", s.mem_available_human || "\u2014"],
    ["Disk free", s.disk_free_human || "\u2014"],
    ["CCTV process", s.process_cpu_percent
      ? `${Number(s.process_cpu_normalized || s.process_cpu_percent).toFixed(0)}% of ${s.cpu_count || 1} cores \u00b7 ${s.process_rss_human || ""}`
      : "\u2014"],
    ["Recording", (s.recording_mode || "\u2014") + (s.recording_active ? " \u00b7 active" : "")],
    ["Alert channels", s.alerts_enabled
      ? `${s.alerts_sent || 0} sent / ${s.alerts_failed || 0} failed`
      : "none enabled"],
  ];
  el.innerHTML = rows.map(([label, value]) =>
    `<div class="d-flex justify-content-between border-bottom py-1"><span>${ctxGlobal.esc(label)}</span><strong>${ctxGlobal.esc(String(value))}</strong></div>`
  ).join("") + (issues.length
    ? `<div class="mt-2 text-warning">${issues.map((i) => "• " + ctxGlobal.esc(i)).join("<br>")}</div>`
    : '<div class="mt-2 text-success">No system issues detected.</div>');
}

function fillSubjectForm() {
  const dog = guardDogs.find((d) => d.id === byId("cfgDog")?.value);
  byId("cfgName").value = dog?.name || "";
  byId("cfgCamera").value = dog?.camera || "";
  byId("cfgColor").value = dog?.color || "";
  byId("cfgDescription").value = dog?.description || "";
}

export async function init(ctx) {
  ctxGlobal = ctx;
  const content = byId("pageContent");
  const isAdmin = ctx.user.role === "admin";

  content.innerHTML = `
    <section class="page-head">
      <div>
        <h2><i class="bi bi-shield-check me-2"></i>Lycan Guard</h2>
        <p>Always-on watchdog for this instance's tracked subjects - movement, howls and scripted triggers.</p>
      </div>
      <div class="head-actions">
        <button class="btn btn-ghost btn-sm" id="guardRefresh"><i class="bi bi-arrow-clockwise me-2"></i>Refresh</button>
        <button class="btn btn-outline-info btn-sm" id="guardReport"><i class="bi bi-card-text me-2"></i>Report</button>
        <a class="btn btn-outline-secondary btn-sm" href="/logs?file=lycan-guard.log"><i class="bi bi-file-earmark-text me-2"></i>Guard log</a>
        ${isAdmin ? '<button class="btn btn-primary btn-sm" id="guardCheck"><i class="bi bi-search me-2"></i>Check now</button>' : ""}
      </div>
    </section>

    <div class="row g-2 mb-3" id="guardCards"></div>

    <div class="row g-3">
      <div class="col-xl-7">
        <div class="card border-0 shadow-sm mb-3">
          <div class="card-header bg-transparent border-0 pb-0">
            <h6 class="mb-0"><i class="bi bi-sliders2 me-2"></i>Guard controls</h6>
          </div>
          <div class="card-body pt-2">
            ${isAdmin ? `
            <div class="d-flex flex-wrap gap-2">
              <button class="btn btn-outline-success btn-sm" data-cmd="arm"><i class="bi bi-shield-check me-1"></i>Arm</button>
              <button class="btn btn-outline-warning btn-sm" data-cmd="disarm"><i class="bi bi-shield-x me-1"></i>Disarm</button>
              <button class="btn btn-outline-secondary btn-sm" data-cmd="reload_triggers"><i class="bi bi-arrow-repeat me-1"></i>Reload triggers</button>
              <button class="btn btn-outline-info btn-sm" data-cmd="speak"><i class="bi bi-soundwave me-1"></i>Speak last alert</button>
            </div>
            <hr class="my-3">
            <label class="form-label small mb-1">Script a trigger</label>
            <div class="input-group input-group-sm">
              <select class="form-select" id="triggerDog" style="max-width: 11rem">
                <option value="">No subjects configured</option>
              </select>
              <input type="text" class="form-control" id="triggerMessage" placeholder="e.g. at the front door">
              <button class="btn btn-primary" id="triggerSend">Add event</button>
            </div>
            <div class="form-text">Writes a new event to <code>guard-triggers.json</code>; the guard reloads it automatically.</div>
            ` : '<div class="text-secondary small">Controls require the admin role.</div>'}
          </div>
        </div>

        <div class="card border-0 shadow-sm">
          <div class="card-header bg-transparent border-0 pb-0">
            <h6 class="mb-0"><i class="bi bi-chat-dots me-2"></i>Ask Lycan</h6>
          </div>
          <div class="card-body pt-2">
            <div class="small bg-body-tertiary rounded p-3 mb-3" id="guardChatLog" style="min-height: 5rem; white-space: pre-wrap">Sir, I am watching the configured subjects.</div>
            <div class="input-group input-group-sm mb-3">
              <input type="text" class="form-control" id="guardChatInput" placeholder="Ask about guard status...">
              <button class="btn btn-primary" id="guardChatSend">Send</button>
            </div>
            <label class="form-label small mb-1">Ask about a live camera frame</label>
            <div class="input-group input-group-sm">
              <select class="form-select" id="guardChatCamera" style="max-width: 11rem">
                <option value="">No frame</option>
              </select>
              <input type="text" class="form-control" id="guardVisionQuestion" placeholder="What is happening in this frame?">
              <button class="btn btn-outline-primary" id="guardVisionSend">Ask</button>
            </div>
            <div class="form-text">Vision is on-demand: the model starts when asked and stops after an idle period.</div>
          </div>
        </div>
      </div>

      <div class="col-xl-5">
        <div class="card border-0 shadow-sm mb-3">
          <div class="card-header bg-transparent border-0 pb-0 d-flex justify-content-between align-items-center">
            <h6 class="mb-0"><i class="bi bi-camera-video me-2"></i>Camera status</h6>
            <span class="badge-soft muted" id="guardCameraBadge">Connecting</span>
          </div>
          <div class="table-responsive">
            <table class="table table-sm align-middle mb-0">
              <thead><tr><th>Camera</th><th>Resolution</th><th>FPS</th><th>State</th></tr></thead>
              <tbody id="guardCameraRows"></tbody>
            </table>
          </div>
          <div class="card-footer bg-transparent border-0 pt-0 small text-secondary" id="guardCameraFooter"></div>
        </div>

        <div class="card border-0 shadow-sm mb-3">
          <div class="card-header bg-transparent border-0 pb-0 d-flex justify-content-between align-items-center">
            <h6 class="mb-0"><i class="bi bi-paw me-2"></i>Watch list</h6>
            <span class="badge-soft muted" id="guardDogCount">0 tracked</span>
          </div>
          <div class="table-responsive">
            <table class="table table-sm align-middle mb-0">
              <thead><tr><th>Subject</th><th>Appearance</th><th>Home camera</th><th>Location</th><th>State</th><th>Last seen</th></tr></thead>
              <tbody id="guardDogRows"></tbody>
            </table>
          </div>
        </div>

        <div class="card border-0 shadow-sm mb-3">
          <div class="card-header bg-transparent border-0 pb-0">
            <h6 class="mb-0"><i class="bi bi-person-badge me-2"></i>Train from camera</h6>
          </div>
          <div class="card-body pt-2">
            <div class="small text-secondary mb-2">Teach the guard each subject from its live camera frame. Names and visual traits come from this instance's configuration.</div>
            <div class="input-group input-group-sm mb-2">
              <select class="form-select" id="enrollDog" style="max-width: 9rem">
                <option value="">No subjects configured</option>
              </select>
              <select class="form-select" id="enrollCamera" style="max-width: 9rem"></select>
              <button class="btn btn-outline-primary" id="enrollBtn" type="button" ${isAdmin ? "" : "disabled"}>Train</button>
            </div>
            <div class="input-group input-group-sm">
              <select class="form-select" id="identifyCamera" style="max-width: 9rem"></select>
              <button class="btn btn-outline-info" id="identifyBtn" type="button">Identify</button>
            </div>
            <div class="small mt-2" id="identifyResult">Not checked yet.</div>
          </div>
        </div>

        <div class="card border-0 shadow-sm mb-3">
          <div class="card-header bg-transparent border-0 pb-0">
            <h6 class="mb-0"><i class="bi bi-pencil-square me-2"></i>Instance configuration</h6>
          </div>
          <div class="card-body pt-2 small">
            <label class="form-label mb-1">Watched cameras (comma separated)</label>
            <div class="input-group input-group-sm mb-3">
              <input type="text" class="form-control" id="cfgCameras" placeholder="primary, secondary">
              <button class="btn btn-outline-secondary" id="cfgCamerasSave" type="button" ${isAdmin ? "" : "disabled"}>Save cameras</button>
            </div>
            <label class="form-label mb-1">Tracked subject</label>
            <div class="input-group input-group-sm mb-2">
              <select class="form-select" id="cfgDog" style="max-width: 9rem">
                <option value="">No subjects configured</option>
              </select>
              <input type="text" class="form-control" id="cfgName" placeholder="Display name">
              <input type="text" class="form-control" id="cfgCamera" placeholder="Camera id" style="max-width: 8rem">
            </div>
            <input type="text" class="form-control form-control-sm mb-2" id="cfgColor" placeholder="Appearance, e.g. pure white">
            <input type="text" class="form-control form-control-sm mb-2" id="cfgDescription" placeholder="Distinguishing description">
            <button class="btn btn-outline-primary btn-sm" id="cfgDogSave" type="button" ${isAdmin ? "" : "disabled"}>Save subject</button>
            <div class="form-text">Changes are written to the guard's trigger JSON and picked up on the next poll.</div>
          </div>
        </div>

        <div class="card border-0 shadow-sm mb-3">
          <div class="card-header bg-transparent border-0 pb-0 d-flex justify-content-between align-items-center">
            <h6 class="mb-0"><i class="bi bi-cpu me-2"></i>System health</h6>
            <button class="btn btn-ghost btn-sm" id="systemCheckNow" type="button" ${isAdmin ? "" : "disabled"}>Check now</button>
          </div>
          <div class="card-body pt-2 small" id="guardSystem">
            <div class="text-secondary">Waiting for the first system check…</div>
          </div>
        </div>

        <div class="card border-0 shadow-sm mb-3">
          <div class="card-header bg-transparent border-0 pb-0">
            <h6 class="mb-0"><i class="bi bi-bell me-2"></i>Latest alerts</h6>
          </div>
          <div class="card-body pt-2">
            <div class="small" id="guardAlerts" style="white-space: pre-wrap">No recent alerts.</div>
            <a class="small text-decoration-none" href="/logs?file=lycan-guard.log">Open the full guard log in Logs <i class="bi bi-arrow-right"></i></a>
          </div>
        </div>

        <div class="card border-0 shadow-sm">
          <div class="card-header bg-transparent border-0 pb-0">
            <h6 class="mb-0"><i class="bi bi-hdd-rack me-2"></i>Monitoring</h6>
          </div>
          <div class="card-body pt-2 small" id="guardSensors"></div>
        </div>
      </div>
    </div>`;

  function renderStatus(data) {
    byId("guardCards").innerHTML = [
      metric("State", data.armed ? "Armed" : "Disarmed", data.armed ? "text-success" : "text-warning"),
      metric("Uptime", ctx.formatDuration(data.uptime_s)),
      metric("Cameras", (data.cameras || []).length),
      metric("Howl labels", ctx.esc(data.howl_labels || "off")),
      ...(data.dogs || []).map((dog) =>
        metric(dog.name || dog.id || "Subject", dogStateBadge(dog.state), "")
      ),
    ].join("");

    const dogs = data.dogs || [];
    guardCameras = data.cameras || [];
    populateDogSelects(dogs);
    populateCameraSelects(data);
    renderSystem(data.system);
    if (byId("cfgCameras") && document.activeElement !== byId("cfgCameras")) {
      byId("cfgCameras").value = (data.cameras || []).join(", ");
    }
    byId("guardDogCount").textContent = `${dogs.length} tracked`;
    byId("guardDogRows").innerHTML = dogs.length
      ? dogs.map((dog) => {
          const score = Number(dog.score) > 0 ? ` title="match ${Number(dog.score).toFixed(2)}"` : "";
          return `<tr>
          <td>${ctx.esc(dog.name || dog.id)}</td>
          <td>${ctx.esc(dog.color || "-")}</td>
          <td>${ctx.esc(dog.camera || "-")}</td>
          <td${score}>${dog.seen ? ctx.esc(dog.location || "-") : "not in frame"}</td>
          <td>${dogStateBadge(dog.state)}</td>
          <td>${dog.last_seen ? ctx.esc(ctx.timeAgo(dog.last_seen)) : "never"}</td>
        </tr>`;
        }).join("")
      : '<tr><td colspan="6" class="text-secondary">No subjects configured.</td></tr>';

    const cams = (data.camera_status && data.camera_status.cameras) || [];
    byId("guardCameraRows").innerHTML = cams.length
      ? cams.map((cam) => `<tr>
          <td>${ctx.esc(cam.name || cam.id || "Camera")}</td>
          <td>${cam.width && cam.height ? `${cam.width} × ${cam.height}` : "—"}</td>
          <td>${cam.fps != null ? `${cam.fps} fps` : "—"}</td>
          <td>${cam.enabled === false ? "Disabled" : cam.online ? "Online" : "Offline"}</td>
        </tr>`).join("")
      : '<tr><td colspan="4" class="text-secondary">Camera status unavailable.</td></tr>';
    const cs = data.camera_status || {};
    const watched = (data.cameras || [])[0];
    const lead = cams.find((cam) => cam.id === watched) || cams.find((cam) => cam.enabled !== false) || {};
    const badgeState = lead.enabled === false ? "Disabled" : lead.online ? "Online" : "Offline";
    setGuardBadge(byId("guardCameraBadge"), lead.online ? "ok" : "muted", badgeState);
    byId("guardCameraFooter").textContent =
      `Microphone: ${cs.audio_device || "—"}${cs.audio_live ? " (Live)" : ""} · ` +
      `Recording: ${cs.recording_active ? "Active" : (cs.recording_mode || "off") === "off" ? "Disabled" : "Standby"}`;

    const alerts = data.last_alerts || [];
    byId("guardAlerts").textContent = alerts.length
      ? alerts.map((a) => `• ${a}`).join("\n")
      : "No recent alerts.";

    byId("guardSensors").innerHTML = `
      <div class="d-flex justify-content-between border-bottom py-1"><span>Movement</span><strong>${data.movement ? "On" : "Off"}</strong></div>
      <div class="d-flex justify-content-between border-bottom py-1"><span>Howl monitor</span><strong>${data.howl ? "On" : "Off"}</strong></div>
      <div class="d-flex justify-content-between border-bottom py-1"><span>Vision on demand</span><strong>${data.vision ? "On" : "Off"}</strong></div>
      <div class="d-flex justify-content-between border-bottom py-1"><span>Last check</span><span>${ctx.esc(String(data.last_check || "waiting").slice(0, 60))}</span></div>
      <div class="mt-2"><a class="text-decoration-none" href="/logs?file=lycan-guard.log"><i class="bi bi-file-earmark-text me-1"></i>lycan-guard.log in Logs</a></div>`;
  }

  async function refresh() {
    try {
      renderStatus(await ctx.api("/api/guard/status"));
    } catch (error) {
      ctx.toast(error.message, "error", "Guard status unavailable");
    }
  }

  async function command(action, extra = {}) {
    try {
      const result = await ctx.api("/api/guard/command", {
        method: "POST",
        body: { command: action, ...extra },
      });
      ctx.toast(`${action}: ${result.queued || "ok"}`, "success", "Guard");
      await refresh();
    } catch (error) {
      ctx.toast(error.message, "error", "Command failed");
    }
  }

  byId("guardRefresh")?.addEventListener("click", refresh);
  byId("systemCheckNow")?.addEventListener("click", () => command("check_now"));
  byId("guardCheck")?.addEventListener("click", () => command("check_now"));
  document.querySelectorAll("[data-cmd]").forEach((button) => {
    button.addEventListener("click", () => command(button.dataset.cmd));
  });
  byId("triggerSend")?.addEventListener("click", () => {
    const dog = byId("triggerDog").value;
    const message = byId("triggerMessage").value.trim();
    command("add_trigger", {
      event: {
        id: `ui-${Date.now()}`,
        type: "dog_seen",
        dog,
        camera: (guardDogs.find((d) => d.id === dog) || {}).camera || guardCameras[0] || "",
        message,
      },
    });
    byId("triggerMessage").value = "";
  });
  byId("enrollBtn")?.addEventListener("click", async () => {
    const dog = byId("enrollDog").value;
    const camera = byId("enrollCamera").value;
    try {
      const result = await ctx.api("/api/guard/enroll", {
        method: "POST",
        body: { dog, camera },
      });
      ctx.toast(`${dog} trained from ${camera}`, "success", "Guard training");
      byId("identifyResult").textContent = `${dog} reference saved (${result.bytes} bytes).`;
      await refresh();
    } catch (error) {
      ctx.toast(error.message, "error", "Enroll failed");
    }
  });
  byId("identifyBtn")?.addEventListener("click", async () => {
    const camera = byId("identifyCamera").value;
    try {
      const result = await ctx.api("/api/guard/identify", {
        method: "POST",
        body: { camera },
      });
      const match = result.subject || result.dog;
      const scores = Object.entries(result.scores || {}).map(([id, value]) => `${id} ${Number(value).toFixed(2)}`).join(", ");
      byId("identifyResult").textContent = match
        ? `${result.name || match}${result.color ? ` (${result.color})` : ""} detected (similarity ${Number(result.score).toFixed(2)})${scores ? ` · ${scores}` : ""}`
        : `No confident match in ${camera}${scores ? ` (${scores})` : ""}.`;
    } catch (error) {
      byId("identifyResult").textContent = `Identify failed: ${error.message}`;
    }
  });
  byId("cfgDog")?.addEventListener("change", fillSubjectForm);
  byId("cfgDogSave")?.addEventListener("click", async () => {
    const subject = byId("cfgDog").value;
    if (!subject) { ctx.toast("No subject selected", "error", "Configuration"); return; }
    try {
      await ctx.api("/api/guard/subject", {
        method: "POST",
        body: {
          subject,
          name: byId("cfgName").value.trim(),
          camera: byId("cfgCamera").value.trim(),
          color: byId("cfgColor").value.trim(),
          description: byId("cfgDescription").value.trim(),
        },
      });
      ctx.toast(`${subject} saved`, "success", "Configuration");
      await refresh();
    } catch (error) {
      ctx.toast(error.message, "error", "Configuration");
    }
  });
  byId("cfgCamerasSave")?.addEventListener("click", async () => {
    const cameras = byId("cfgCameras").value.split(",").map((c) => c.trim()).filter(Boolean);
    try {
      await ctx.api("/api/guard/cameras", { method: "POST", body: { cameras } });
      ctx.toast("Watched cameras saved", "success", "Configuration");
      await refresh();
    } catch (error) {
      ctx.toast(error.message, "error", "Configuration");
    }
  });
  byId("guardReport")?.addEventListener("click", async () => {
    try {
      const result = await ctx.api("/api/guard/report");
      ctx.toast(result.summary || "No summary", "success", "Guard report");
      byId("guardChatLog").textContent += `\nLycan  ▸ ${result.summary}`;
    } catch (error) {
      ctx.toast(error.message, "error", "Report failed");
    }
  });

  async function sendChat(withFrame = false) {
    const log = byId("guardChatLog");
    let body;
    if (withFrame) {
      const camera = byId("guardChatCamera").value;
      const question = byId("guardVisionQuestion").value.trim();
      if (!camera || !question) return;
      body = { camera, message: question };
      log.textContent += `\nYou  ▸ [${camera}] ${question}`;
    } else {
      const message = byId("guardChatInput").value.trim();
      if (!message) return;
      body = { message };
      log.textContent += `\nYou  ▸ ${message}`;
    }
    try {
      const result = await ctx.api("/api/guard/chat", { method: "POST", body });
      log.textContent += `\nLycan  ▸ ${result.reply || "(no reply)"}`;
    } catch (error) {
      log.textContent += `\nLycan  ▸ unavailable: ${error.message}`;
    }
    log.scrollTop = log.scrollHeight;
  }
  byId("guardChatSend")?.addEventListener("click", () => sendChat(false));
  byId("guardVisionSend")?.addEventListener("click", () => sendChat(true));
  byId("guardChatInput")?.addEventListener("keydown", (event) => {
    if (event.key === "Enter") sendChat(false);
  });
  byId("guardVisionQuestion")?.addEventListener("keydown", (event) => {
    if (event.key === "Enter") sendChat(true);
  });

  await refresh();
  const timer = window.setInterval(refresh, 8000);
  window.addEventListener("pagehide", () => window.clearInterval(timer), { once: true });
}
