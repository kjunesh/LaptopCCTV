/* System information: health, resources, storage, network access, QR and maintenance. */

function byId(id) {
  return document.getElementById(id);
}

function kvRow(key, value, extra = "") {
  return `<div class="kv-row"><span class="k">${key}</span><span class="v">${value}${extra}</span></div>`;
}

function progress(label, percent, detail, tone = "") {
  const value = Math.max(0, Math.min(100, Number(percent) || 0));
  return `<div class="mb-3">
    <div class="progress-label"><span>${label}</span><span><strong>${value.toFixed(value >= 10 ? 0 : 1)}%</strong>${detail ? ` · ${detail}` : ""}</span></div>
    <div class="progress progress-thin" role="progressbar" aria-label="${label}" aria-valuenow="${value.toFixed(0)}" aria-valuemin="0" aria-valuemax="100">
      <div class="progress-bar${tone ? ` bg-${tone}` : ""}" style="width:${value}%"></div>
    </div>
  </div>`;
}

function healthTile(label, ok, text, tone = "") {
  const dot = tone === "muted"
    ? "status-dot-muted"
    : tone === "warning"
      ? "status-dot-warn"
      : tone === "danger" || !ok
        ? "status-dot-danger"
        : "status-dot-ok";
  return `<div class="health-tile">
    <div class="label">${label}</div>
    <div class="value"><span class="status-dot ${dot}"></span>${text}</div>
  </div>`;
}

function badge(ok, text, okText = "Online") {
  return ok
    ? `<span class="badge-soft ok"><span class="status-dot status-dot-ok"></span>${okText}</span>`
    : `<span class="badge-soft danger"><span class="status-dot status-dot-danger"></span>${text}</span>`;
}

function readonlyItem(label, value) {
  return `<div class="readonly-item"><div class="label">${label}</div><div class="value">${value}</div></div>`;
}

export async function init(ctx) {
  const content = byId("pageContent");
  let info = null;
  let requestId = 0;
  let timer = null;
  let qrTarget = "lan";
  let qrUrl = "";
  let refreshingPublicIp = false;

  content.innerHTML = `
    <section class="page-head">
      <div>
        <h2>System information</h2>
        <p>Live health, resource usage, storage and remote access details for this laptop.</p>
      </div>
      <div class="head-actions">
        <button class="btn btn-ghost" type="button" id="systemRefresh"><i class="bi bi-arrow-clockwise me-2"></i>Refresh</button>
        <button class="btn btn-ghost" type="button" id="systemCleanup"><i class="bi bi-trash3 me-2"></i>Run cleanup</button>
      </div>
    </section>

    <div class="stat-grid mb-3">
      <div class="stat-card">
        <div class="stat-icon"><i class="bi bi-cpu"></i></div>
        <div class="stat-label">CPU load</div>
        <div class="stat-value" id="statCpu">—</div>
        <div class="stat-sub" id="statCpuSub">—</div>
      </div>
      <div class="stat-card">
        <div class="stat-icon info"><i class="bi bi-memory"></i></div>
        <div class="stat-label">Memory</div>
        <div class="stat-value" id="statMemory">—</div>
        <div class="stat-sub" id="statMemorySub">—</div>
      </div>
      <div class="stat-card">
        <div class="stat-icon warning"><i class="bi bi-hdd"></i></div>
        <div class="stat-label">Disk used</div>
        <div class="stat-value" id="statDisk">—</div>
        <div class="stat-sub" id="statDiskSub">—</div>
      </div>
      <div class="stat-card">
        <div class="stat-icon danger"><i class="bi bi-clock-history"></i></div>
        <div class="stat-label">Server uptime</div>
        <div class="stat-value" id="statUptime">—</div>
        <div class="stat-sub" id="statUptimeSub">—</div>
      </div>
    </div>

    <div class="system-grid">
      <div class="panel">
        <div class="section-head mb-3">
          <div><h2>Health</h2><p>Core services and live activity at a glance.</p></div>
          <span class="badge-soft muted" id="healthStamp">—</span>
        </div>
        <div class="health-grid" id="healthGrid"></div>
        <hr class="hr-soft my-3">
        <div class="kv-list" id="appKv"></div>
      </div>

      <div class="panel">
        <div class="section-head mb-3">
          <div><h2>Resources</h2><p>CPU, memory, disk and network throughput.</p></div>
        </div>
        <div id="resourceBars"></div>
        <hr class="hr-soft my-3">
        <div class="kv-list" id="processKv"></div>
      </div>

      <div class="panel">
        <div class="section-head mb-3">
          <div><h2>Camera resources</h2><p>Per-camera CPU and estimated buffer memory for each capture thread.</p></div>
          <span class="badge-soft muted" id="cameraMetricsStamp">—</span>
        </div>
        <div class="kv-list" id="cameraSummary"></div>
        <hr class="hr-soft my-3">
        <div id="cameraMetricsList"></div>
      </div>

      <div class="panel">
        <div class="section-head mb-3">
          <div><h2>AI models</h2><p>Detection and segmentation models available to the server.</p></div>
          <span class="badge-soft muted" id="aiStatusBadge">—</span>
        </div>
        <div class="kv-list" id="aiSummary"></div>
        <hr class="hr-soft my-3">
        <div class="readonly-grid" id="aiModelsList"></div>
      </div>

      <div class="panel">
        <div class="section-head mb-3">
          <div><h2>Host</h2><p>Operating system and hardware this server is running on.</p></div>
        </div>
        <div class="kv-list" id="hostKv"></div>
        <hr class="hr-soft my-3">
        <div class="section-head mb-2"><div><h3>Video encoder</h3></div></div>
        <div class="kv-list" id="ffmpegKv"></div>
      </div>

      <div class="panel">
        <div class="section-head mb-3">
          <div><h2>Storage</h2><p>Footage, snapshots, logs and database usage.</p></div>
          <a class="btn btn-ghost btn-sm" href="/recordings">Recordings</a>
        </div>
        <div class="kv-list" id="storageKv"></div>
        <hr class="hr-soft my-3">
        <div class="section-head mb-2"><div><h3>Data locations</h3><p>Paths used by the service.</p></div></div>
        <div class="kv-list" id="pathsKv"></div>
      </div>

      <div class="panel">
        <div class="section-head mb-3">
          <div><h2>Network access</h2><p>Open these addresses from another device on your network.</p></div>
          <button class="btn btn-ghost btn-sm" type="button" id="publicIpRefresh"><i class="bi bi-globe2 me-2"></i>Refresh public IP</button>
        </div>
        <div class="d-grid gap-2" id="urlList"></div>
        <hr class="hr-soft my-3">
        <div class="kv-list" id="networkKv"></div>
      </div>

      <div class="panel">
        <div class="section-head mb-3">
          <div><h2>Online &amp; updates</h2><p>Internet reachability and the latest available release.</p></div>
          <button class="btn btn-ghost btn-sm" type="button" id="updateCheckBtn"><i class="bi bi-cloud-arrow-down me-2"></i>Check online</button>
        </div>
        <div class="readonly-grid" id="onlineGrid"></div>
        <div id="updateNotes" class="hint-box mt-3 d-none"></div>
        <div class="hint-box mt-3"><i class="bi bi-lightning-charge"></i><span>Fastest access: use the LAN address on the same Wi-Fi. Away from home, use Dynamic DNS with a port-forward, Tailscale, or a Cloudflare Tunnel. HTTPS is recommended when the dashboard is reachable from the internet.</span></div>
      </div>

      <div class="panel qr-card">
        <div class="section-head mb-3">
          <div><h2>Scan to connect</h2><p>Point a phone camera at the code to open the dashboard.</p></div>
        </div>
        <div class="d-flex justify-content-center mb-3">
          <img id="qrImage" class="d-none" alt="QR code for the dashboard" width="220" height="220">
        </div>
        <select class="form-select form-select-sm mx-auto mb-2" id="qrTarget" style="max-width: 260px" aria-label="QR code target">
          <option value="lan">Local network (LAN)</option>
          <option value="local">This laptop only</option>
          <option value="public">Public address</option>
        </select>
        <div class="url-chip mt-2"><span id="qrUrlText">—</span></div>
        <div class="form-text mt-3">The dashboard requires HTTPS or a trusted network for camera access. Add a port-forward or VPN for access outside your LAN.</div>
      </div>
    </div>

    <div class="panel mt-3">
      <div class="section-head mb-3">
        <div><h2>Retention &amp; maintenance</h2><p>Automatic cleanup status and the current storage policy.</p></div>
        <button class="btn btn-danger-soft btn-sm" type="button" id="systemCleanupInline"><i class="bi bi-trash3 me-2"></i>Run cleanup now</button>
      </div>
      <div class="readonly-grid" id="retentionGrid"></div>
      <div class="hint-box mt-3"><i class="bi bi-info-circle"></i><span>Recordings and events older than the retention windows are removed automatically. Running cleanup now applies the same rules immediately and enforces the storage cap.</span></div>
    </div>`;

  const qrImage = byId("qrImage");
  const qrText = byId("qrUrlText");
  const qrSelect = byId("qrTarget");

  function setQr(target) {
    if (!info) return;
    const network = info.network || {};
    const urls = {
      lan: network.lan_url || network.local_url || "",
      local: network.local_url || "",
      public: network.public_url || network.lan_url || network.local_url || "",
    };
    const url = urls[target] || network.qr_url || network.lan_url || "";
    qrText.textContent = url || "No address available";
    if (!url) {
      qrImage.removeAttribute("src");
      qrImage.classList.add("d-none");
      return;
    }
    if (url !== qrUrl) {
      qrUrl = url;
      qrImage.src = `/api/system/qr.svg?target=${encodeURIComponent(target)}&t=${Date.now()}`;
    }
    qrImage.classList.remove("d-none");
  }

  function renderHealth(payload) {
    const health = payload.health || {};
    const alerts = payload.alerts || {};
    const retention = payload.retention || {};
    const databaseOk = Boolean(health.database);
    const cameraOk = Boolean(health.camera_online);
    const audio = payload.audio || {};
    const audioOk = Boolean(health.audio_capturing);
    const recording = payload.recording || {};
    const alertsEnabled = Boolean(alerts.telegram_enabled || alerts.email_enabled || alerts.whatsapp_enabled);
    const alertsOk = alertsEnabled ? Number(alerts.failed || 0) === 0 : true;
    byId("healthGrid").innerHTML = [
      healthTile("Database", databaseOk, databaseOk ? "Connected" : "Unavailable"),
      healthTile("Camera", cameraOk, cameraOk ? (payload.camera?.simulated ? "Simulator" : "Online") : "Offline"),
      healthTile("Microphone", audioOk, audioOk ? "Capturing" : audio.enabled ? "Unavailable" : "Disabled", audio.enabled ? "warning" : "muted"),
      healthTile("Recorder", Boolean(health.recording_active), recording.active ? "Recording" : recording.mode === "off" ? "Disabled" : "Standby", recording.mode === "off" ? "muted" : recording.active ? "" : "warning"),
      healthTile("Viewers", true, `${Number(health.viewers || 0)} connected`),
      healthTile("Alerts", alertsOk, alertsEnabled ? `${Number(alerts.sent || 0)} sent` : "Not configured", alertsEnabled ? (alertsOk ? "" : "danger") : "muted"),
      healthTile("Retention", Boolean(retention.running), retention.running ? "Scheduled" : "Stopped", retention.running ? "" : "warning"),
      healthTile("Cleanup", true, retention.last_run ? ctx.timeAgo(new Date(retention.last_run * 1000).toISOString()) : "Not run yet"),
    ].join("");
    byId("healthStamp").textContent = `Checked ${new Date().toLocaleTimeString()}`;

    const app = payload.app || {};
    const process = payload.process || {};
    byId("appKv").innerHTML = [
      kvRow("Application", `${ctx.esc(app.name || "Lycandrone Server")} <span class="mono">v${ctx.esc(app.version || "")}</span>`),
      kvRow("Environment", `<span class="badge-soft ${app.environment === "service" ? "info" : "muted"}">${ctx.esc(app.environment || "console")}</span>`),
      kvRow("Started", ctx.esc(ctx.formatDate(app.started_at))),
      kvRow("Server uptime", ctx.esc(app.uptime_human || "—")),
      kvRow("Process", `<span class="mono">PID ${ctx.esc(process.pid ?? "—")}</span> · ${ctx.esc(process.threads ?? "—")} threads · ${ctx.esc(process.rss_human || "—")} RSS`),
      kvRow("Python", ctx.esc(payload.host?.python || "—")),
    ].join("");
  }

  function renderResources(payload) {
    const cpu = payload.cpu || {};
    const memory = payload.memory || {};
    const disk = payload.disk || {};
    const traffic = payload.traffic || {};
    const cpuPercent = Number(cpu.percent || 0);
    const memoryPercent = Number(memory.percent || 0);
    const diskPercent = Number(disk.percent || 0);
    byId("resourceBars").innerHTML = [
      progress("CPU", cpuPercent, `${cpu.count || 0} logical cores`, cpuPercent >= 90 ? "danger" : cpuPercent >= 70 ? "warning" : ""),
      progress("Memory", memoryPercent, `${ctx.esc(memory.used_human || "0 B")} of ${ctx.esc(memory.total_human || "0 B")}`, memoryPercent >= 90 ? "danger" : memoryPercent >= 75 ? "warning" : ""),
      progress("Disk", diskPercent, `${ctx.esc(disk.free_human || "0 B")} free`, diskPercent >= 92 ? "danger" : diskPercent >= 80 ? "warning" : ""),
    ].join("");

    const process = payload.process || {};
    const load = payload.host || {};
    byId("processKv").innerHTML = [
      kvRow("Process CPU", `${ctx.esc(process.cpu_percent ?? 0)}%`),
      kvRow("Process memory", ctx.esc(process.rss_human || "—")),
      kvRow("Threads", ctx.esc(process.threads ?? "—")),
      kvRow("Network sent", `${ctx.esc(traffic.sent_human || "—")}${traffic.upload_human ? ` · ${ctx.esc(traffic.upload_human)}` : ""}`),
      kvRow("Network received", `${ctx.esc(traffic.received_human || "—")}${traffic.download_human ? ` · ${ctx.esc(traffic.download_human)}` : ""}`),
      kvRow("System load", `${ctx.esc(load.cpu_count || 0)} logical · ${ctx.esc(load.cpu_count_physical || 0)} physical cores`),
    ].join("");

    byId("statCpu").textContent = `${cpuPercent.toFixed(1)}%`;
    byId("statCpuSub").textContent = `${cpu.count || 0} logical cores`;
    byId("statMemory").textContent = `${memoryPercent.toFixed(0)}%`;
    byId("statMemorySub").textContent = `${ctx.formatBytes(memory.used || 0)} of ${ctx.formatBytes(memory.total || 0)}`;
    byId("statDisk").textContent = `${diskPercent.toFixed(0)}%`;
    byId("statDiskSub").textContent = `${ctx.esc(disk.free_human || "0 B")} free`;
    byId("statUptime").textContent = payload.app?.uptime_human || "—";
    byId("statUptimeSub").textContent = `System up ${payload.host?.system_uptime_human || "—"}`;
  }

  function renderHost(payload) {
    const host = payload.host || {};
    const ffmpeg = payload.ffmpeg || {};
    byId("hostKv").innerHTML = [
      kvRow("Hostname", `<span class="mono">${ctx.esc(host.hostname || "—")}</span>`),
      kvRow("Operating system", ctx.esc(host.os || "—")),
      kvRow("Architecture", ctx.esc(host.architecture || "—")),
      kvRow("Processor", ctx.esc(host.processor || "—")),
      kvRow("System uptime", ctx.esc(host.system_uptime_human || "—")),
      kvRow("Platform", ctx.esc(host.platform || "—")),
    ].join("");
    byId("ffmpegKv").innerHTML = [
      kvRow("Status", ffmpeg.available
        ? '<span class="badge-soft ok"><span class="status-dot status-dot-ok"></span>Available</span>'
        : '<span class="badge-soft warning"><span class="status-dot status-dot-warn"></span>Fallback</span>'),
      kvRow("Encoder", ctx.esc(ffmpeg.encoder || "—")),
      kvRow("Path", `<span class="mono">${ctx.esc(ffmpeg.path || "Not found")}</span>`),
    ].join("");
  }

  function renderStorage(payload) {
    const storage = payload.storage || {};
    const paths = payload.paths || {};
    const recordings = payload.recordings || {};
    const retention = payload.retention || {};
    byId("storageKv").innerHTML = [
      kvRow("Recordings", `${ctx.esc(recordings.count ?? 0)} files · ${ctx.esc(recordings.bytes_human || "0 B")}`),
      kvRow("Recording folder", ctx.esc(storage.recordings || "—")),
      kvRow("Snapshots", ctx.esc(storage.snapshots || "—")),
      kvRow("Logs", ctx.esc(storage.logs || "—")),
      kvRow("Database", ctx.esc(storage.database || "—")),
      kvRow("All data", ctx.esc(storage.data || "—")),
      kvRow("Motion events", `${ctx.esc(recordings.events ?? 0)} total · ${ctx.esc(recordings.events_today ?? 0)} today`),
    ].join("");
    byId("pathsKv").innerHTML = [
      kvRow("Data directory", `<span class="mono">${ctx.esc(paths.data || "—")}</span>`),
      kvRow("Recordings", `<span class="mono">${ctx.esc(paths.recordings || "—")}</span>`),
      kvRow("Snapshots", `<span class="mono">${ctx.esc(paths.snapshots || "—")}</span>`),
      kvRow("Logs", `<span class="mono">${ctx.esc(paths.logs || "—")}</span>`),
      kvRow("Configuration", `<span class="mono">${ctx.esc(paths.config || "—")}</span>`),
    ].join("");
    byId("retentionGrid").innerHTML = [
      `<div class="readonly-item"><div class="label">Recordings kept</div><div class="value">${ctx.esc(retention.retention_days ?? "—")} days</div></div>`,
      `<div class="readonly-item"><div class="label">Events kept</div><div class="value">${ctx.esc(retention.event_retention_days ?? "—")} days</div></div>`,
      `<div class="readonly-item"><div class="label">Storage cap</div><div class="value">${ctx.esc(retention.max_storage_gb ?? "—")} GB</div></div>`,
      `<div class="readonly-item"><div class="label">Last cleanup</div><div class="value">${retention.last_run ? ctx.esc(ctx.timeAgo(new Date(retention.last_run * 1000).toISOString())) : "Not run yet"}</div></div>`,
      `<div class="readonly-item"><div class="label">Last result</div><div class="value">${ctx.esc(retention.deleted_recordings ?? 0)} recordings · ${ctx.esc(retention.deleted_events ?? 0)} events</div></div>`,
      `<div class="readonly-item"><div class="label">Freed</div><div class="value">${ctx.esc(ctx.formatBytes(retention.freed_bytes || 0))}</div></div>`,
    ].join("");
  }

  function renderNetwork(payload) {
    const network = payload.network || {};
    const publicIp = network.public_ip || {};
    const ddns = payload.ddns || payload.network?.ddns || info?.ddns || {};
    const urls = [
      ["Local", network.local_url],
      ["LAN", network.lan_url],
      ["Public", network.public_url],
    ].filter(([, url]) => Boolean(url));
    const seen = new Set();
    byId("urlList").innerHTML = urls
      .filter(([label, url]) => {
        if (seen.has(url)) return false;
        seen.add(url);
        return true;
      })
      .map(([label, url]) => `<div class="url-chip"><span class="badge-soft muted">${label}</span><span class="text-truncate">${ctx.esc(url)}</span><button class="btn btn-ghost btn-sm copy-btn" type="button" data-copy="${ctx.esc(url)}" title="Copy ${label} URL"><i class="bi bi-copy"></i></button></div>`)
      .join("");
    byId("networkKv").innerHTML = [
      kvRow("Public IP", publicIp.refreshing
        ? '<span class="text-muted-soft">Refreshing…</span>'
        : publicIp.ip
          ? `<span class="mono">${ctx.esc(publicIp.ip)}</span>`
          : publicIp.error
            ? `<span class="text-warning">${ctx.esc(publicIp.error)}</span>`
            : "Not discovered"),
      kvRow("Public IP updated", publicIp.fetched_at ? ctx.esc(ctx.timeAgo(publicIp.fetched_at)) : "Never"),
      kvRow("Hostname", `<span class="mono">${ctx.esc(network.hostname || "—")}</span>`),
      kvRow("Listening", `<span class="mono">${ctx.esc(network.host || "—")}:${ctx.esc(network.port ?? "—")}</span>`),
      kvRow("TLS", network.tls_enabled
        ? '<span class="badge-soft ok"><span class="status-dot status-dot-ok"></span>HTTPS enabled</span>'
        : '<span class="badge-soft warning"><span class="status-dot status-dot-warn"></span>HTTP only</span>'),
      kvRow("Dynamic DNS", ddns.enabled
        ? `<span class="badge-soft ok">${ctx.esc(ddns.domain || ddns.provider || "enabled")}</span>${ddns.last_error ? ` <span class="text-warning">${ctx.esc(ddns.last_error)}</span>` : ""}`
        : '<span class="badge-soft muted">Not configured</span>'),
    ].join("");
    setQr(qrTarget);
  }

  function renderCameraMetrics(payload) {
    const metrics = payload.camera_metrics || {};
    const cameras = Array.isArray(metrics.cameras) ? metrics.cameras : [];
    const stamp = byId("cameraMetricsStamp");
    if (stamp) {
      stamp.className = `badge-soft ${cameras.length ? (metrics.offline ? "warning" : "ok") : "muted"}`;
      stamp.textContent = cameras.length
        ? `${metrics.online ?? 0}/${metrics.camera_count ?? cameras.length} online`
        : "No cameras";
    }
    byId("cameraSummary").innerHTML = [
      kvRow("Cameras", `${ctx.esc(metrics.camera_count ?? cameras.length)} total · ${ctx.esc(metrics.online ?? 0)} online · ${ctx.esc(metrics.offline ?? 0)} offline`),
      kvRow("Capture CPU", `${Number(metrics.cpu_percent_total || 0).toFixed(1)}%`),
      kvRow("Buffer memory", ctx.esc(ctx.formatBytes(metrics.memory_bytes_total || 0))),
    ].join("");
    const list = byId("cameraMetricsList");
    if (!list) return;
    if (!cameras.length) {
      list.innerHTML = '<div class="feed-placeholder"><i class="bi bi-camera-video-off me-2"></i>No cameras are configured.</div>';
      return;
    }
    list.innerHTML = cameras.map((cam) => {
      const resources = cam.resources || {};
      const errors = cam.errors || {};
      const cpu = Number(resources.cpu_percent || 0);
      const peak = Number(resources.peak_memory_bytes || 0);
      const errorCount = Number(errors.count || 0);
      const tone = cam.online ? "ok" : "danger";
      return `<div class="camera-metric mb-3">
        <div class="d-flex justify-content-between align-items-center mb-1">
          <strong>${ctx.esc(cam.name || cam.id || "Camera")}</strong>
          <span class="badge-soft ${tone}"><span class="status-dot status-dot-${tone === "ok" ? "ok" : "danger"}"></span>${cam.online ? "Online" : "Offline"}</span>
        </div>
        <div class="progress-label"><span>CPU</span><span><strong>${cpu.toFixed(1)}%</strong> · ${ctx.esc(cam.fps ?? 0)}/${ctx.esc(cam.fps_target ?? 0)} fps</span></div>
        <div class="progress progress-thin mb-1"><div class="progress-bar${cpu >= 90 ? " bg-danger" : cpu >= 70 ? " bg-warning" : ""}" style="width:${Math.min(100, cpu)}%"></div></div>
        <div class="form-text">${ctx.esc(resources.memory_human || ctx.formatBytes(resources.memory_bytes || 0))} buffers · peak ${ctx.esc(resources.peak_memory_human || ctx.formatBytes(peak))} · ${errorCount} error${errorCount === 1 ? "" : "s"}${cam.reconnects ? ` · ${ctx.esc(cam.reconnects)} reconnects` : ""}</div>
      </div>`;
    }).join("");
  }

  function renderAi(payload) {
    const ai = payload.ai || {};
    const enabled = Boolean(ai.enabled);
    const loaded = Array.isArray(ai.loaded) ? ai.loaded : [];
    const models = Array.isArray(ai.models) ? ai.models : [];
    const files = Array.isArray(ai.files) ? ai.files : [];
    const architectures = Array.isArray(ai.architectures) ? ai.architectures : [];
    const badge = byId("aiStatusBadge");
    if (badge) {
      badge.className = `badge-soft ${enabled ? "ok" : "muted"}`;
      badge.innerHTML = `<span class="status-dot status-dot-${enabled ? "ok" : "muted"}"></span>${enabled ? "ONNX available" : "Unavailable"}`;
    }
    byId("aiSummary").innerHTML = [
      kvRow("Runtime", ai.onnxruntime
        ? '<span class="badge-soft ok"><span class="status-dot status-dot-ok"></span>ONNX Runtime ready</span>'
        : '<span class="badge-soft warning"><span class="status-dot status-dot-warn"></span>onnxruntime not installed</span>'),
      kvRow("Models loaded", `${loaded.length}${loaded.length ? ` · ${loaded.map((name) => ctx.esc(name)).join(", ")}` : ""}`),
      kvRow("Model folder", `<span class="mono">${ctx.esc(ai.models_dir || "—")}</span>`),
      kvRow("Supported", architectures.map((item) => ctx.esc(item.name || item.id)).join(" · ") || "—"),
      kvRow("Last error", ai.last_error ? `<span class="text-warning">${ctx.esc(ai.last_error)}</span>` : "None"),
    ].join("");
    const list = byId("aiModelsList");
    if (!list) return;
    const rows = [];
    for (const model of models) {
      const stats = model.stats || {};
      const errorCount = Number(stats.error_count || 0);
      rows.push(`<div class="readonly-item">
        <div class="label">${ctx.esc(model.name || "model")} <span class="badge-soft info">${ctx.esc(model.architecture || "yolo")}</span></div>
        <div class="value">${ctx.esc(model.task || "detection")} · ${Number(stats.inference_count || 0)} runs · ${Number(stats.average_latency_ms || 0).toFixed(1)} ms avg${errorCount ? ` · ${errorCount} errors` : ""}</div>
      </div>`);
    }
    for (const file of files) {
      if (file.loaded) continue;
      rows.push(`<div class="readonly-item">
        <div class="label">${ctx.esc(file.name || file.file)} <span class="badge-soft muted">not loaded</span></div>
        <div class="value">${ctx.esc(file.architecture || "yolo")} · ${ctx.formatBytes(file.size_bytes || 0)}</div>
      </div>`);
    }
    list.innerHTML = rows.length
      ? rows.join("")
      : '<div class="feed-placeholder"><i class="bi bi-robot me-2"></i>No AI models found in the models folder.</div>';
  }

  function render(payload) {
    info = payload;
    renderHealth(payload);
    renderResources(payload);
    renderCameraMetrics(payload);
    renderAi(payload);
    renderHost(payload);
    renderStorage(payload);
    renderNetwork({ network: payload.network, ddns: payload.ddns });
  }

  function renderOnline(payload) {
    const internet = payload.internet || {};
    const online = Boolean(internet.online);
    const status = !payload.configured
      ? '<span class="badge-soft muted">Not configured</span>'
      : payload.error
        ? '<span class="badge-soft warning"><span class="status-dot status-dot-warn"></span>Check failed</span>'
        : payload.update_available
          ? '<span class="badge-soft warning"><span class="status-dot status-dot-warn"></span>Update available</span>'
          : '<span class="badge-soft ok"><span class="status-dot status-dot-ok"></span>Up to date</span>';
    const download = payload.download_url && payload.update_available
      ? `<a class="btn btn-primary btn-sm" href="${ctx.esc(payload.download_url)}" target="_blank" rel="noopener noreferrer"><i class="bi bi-download me-2"></i>Download ${ctx.esc(payload.latest_version || "update")}</a>`
      : "—";
    byId("onlineGrid").innerHTML = [
      readonlyItem("Internet", online
        ? `<span class="badge-soft ok"><span class="status-dot status-dot-ok"></span>Online</span>${internet.latency_ms != null ? ` · ${ctx.esc(internet.latency_ms)} ms` : ""}`
        : `<span class="badge-soft danger"><span class="status-dot status-dot-danger"></span>Offline</span>`),
      readonlyItem("Current version", `<span class="mono">v${ctx.esc(payload.current_version || "—")}</span>`),
      readonlyItem("Latest version", payload.latest_version ? `<span class="mono">v${ctx.esc(payload.latest_version)}</span>${payload.published_at ? `<div class="form-text">${ctx.esc(payload.published_at)}</div>` : ""}` : "—"),
      readonlyItem("Release status", status),
      readonlyItem("Update", download),
      readonlyItem("Last checked", payload.checked_at ? ctx.esc(ctx.timeAgo(payload.checked_at)) : "Never"),
    ].join("");
    const notes = byId("updateNotes");
    if (notes) {
      const message = payload.error
        ? payload.error
        : payload.notes
          ? payload.notes
          : "";
      notes.textContent = message;
      notes.classList.toggle("d-none", !message);
      notes.classList.toggle("warning", Boolean(payload.error));
    }
  }

  async function loadUpdates(force = false, button = null) {
    if (button) ctx.setBusy(button, true, "Checking…");
    try {
      const payload = await ctx.api(`/api/system/updates${force ? "?refresh=1" : ""}`);
      renderOnline(payload);
      if (force) {
        ctx.toast(
          payload.update_available
            ? `Version ${payload.latest_version} is available.`
            : payload.error
              ? payload.error
              : "This server is up to date.",
          payload.error ? "warning" : payload.update_available ? "info" : "success"
        );
      }
    } catch (error) {
      if (button) ctx.toast(error.message, "danger");
    } finally {
      if (button) ctx.setBusy(button, false);
    }
  }

  async function load(refresh = false) {
    const current = ++requestId;
    try {
      const payload = await ctx.api(`/api/system/info${refresh ? "?refresh=1" : ""}`);
      if (current !== requestId) return;
      render(payload);
    } catch (error) {
      if (current !== requestId) return;
      ctx.toast(`Could not load system information: ${error.message}`, "danger");
    }
  }

  async function waitForPublicIp() {
    const started = Date.now();
    while (Date.now() - started < 12000) {
      await new Promise((resolve) => setTimeout(resolve, 1200));
      try {
        const payload = await ctx.api("/api/system/network");
        if (!payload.network?.public_ip?.refreshing) {
          await load();
          return;
        }
      } catch (error) {
        return;
      }
    }
    await load();
  }

  async function refreshPublicIp(button) {
    if (refreshingPublicIp) return;
    refreshingPublicIp = true;
    ctx.setBusy(button, true, "Refreshing…");
    try {
      const payload = await ctx.api("/api/system/network?refresh=1");
      if (info) {
        info.network = payload.network;
        info.ddns = payload.ddns;
        renderNetwork({ network: payload.network, ddns: payload.ddns });
      }
      if (payload.network?.public_ip?.refreshing) {
        ctx.toast("Public IP lookup started. This can take a few seconds.", "info");
        await waitForPublicIp();
      } else {
        await load();
      }
      ctx.toast("Network information refreshed.", "success");
    } catch (error) {
      ctx.toast(error.message, "danger");
    } finally {
      refreshingPublicIp = false;
      ctx.setBusy(button, false);
    }
  }

  async function cleanup(button) {
    const confirmed = await ctx.confirmDialog({
      title: "Run retention cleanup?",
      message: "Recordings and motion events older than the configured retention periods will be permanently deleted, and the storage cap will be enforced.",
      confirmText: "Run cleanup",
      danger: true,
    });
    if (!confirmed) return;
    ctx.setBusy(button, true, "Cleaning…");
    try {
      const result = await ctx.api("/api/system/cleanup", { method: "POST" });
      const details = result.result || {};
      ctx.toast(
        `Cleanup removed ${details.deleted_recordings ?? 0} recordings and ${details.deleted_events ?? 0} events (${ctx.formatBytes(details.freed_bytes || 0)} freed).`,
        "success"
      );
      await load();
    } catch (error) {
      ctx.toast(error.message, "danger");
    } finally {
      ctx.setBusy(button, false);
    }
  }

  byId("systemRefresh").addEventListener("click", () => load(true));
  byId("systemCleanup").addEventListener("click", (event) => cleanup(event.currentTarget));
  byId("systemCleanupInline").addEventListener("click", (event) => cleanup(event.currentTarget));
  byId("publicIpRefresh").addEventListener("click", (event) => refreshPublicIp(event.currentTarget));
  byId("updateCheckBtn").addEventListener("click", (event) => loadUpdates(true, event.currentTarget));

  qrSelect.addEventListener("change", () => {
    qrTarget = qrSelect.value;
    qrUrl = "";
    setQr(qrTarget);
  });

  byId("urlList").addEventListener("click", async (event) => {
    const button = event.target.closest("[data-copy]");
    if (!button) return;
    const ok = await ctx.copyText(button.dataset.copy);
    ctx.toast(ok ? "Address copied to the clipboard." : "Could not copy the address.", ok ? "success" : "warning");
  });

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) load();
  });

  window.addEventListener("pagehide", () => {
    clearInterval(timer);
    timer = null;
  });

  await load();
  loadUpdates(false);
  timer = setInterval(() => {
    if (!document.hidden) load();
  }, 10000);
}
