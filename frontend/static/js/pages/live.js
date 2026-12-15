/* Live view: up to four camera feeds over one WebSocket, with audio and quick actions. */

const SYNC_DELAY = 0.14;
const MAX_FRAME_QUEUE = 8;
const CAMERA_FEEDS = [
  { id: "primary", index: 0, label: "Primary" },
  { id: "secondary", index: 1, label: "Secondary" },
  { id: "camera3", index: 2, label: "Camera 3" },
  { id: "camera4", index: 3, label: "Camera 4" },
];
const MAX_CAMERAS = 4;

let activeFeeds = {};

function byId(id) {
  return document.getElementById(id);
}

function sideEl(meta, role) {
  // data-side-camera is on the row; data-side-role is on a child element.
  return document.querySelector(`[data-side-camera="${meta.id}"] [data-side-role="${role}"]`);
}

function feedForIndex(index) {
  return CAMERA_FEEDS.find((feed) => feed.index === Number(index)) || null;
}

function statusRows() {
  return CAMERA_FEEDS.map((meta) => `
    <div class="status-row" data-side-camera="${meta.id}" data-side-role="statusRow">
      <div class="icon" data-side-role="icon"><i class="bi bi-camera-video${meta.id === "primary" ? "" : "-fill"}"></i></div>
      <div class="text"><div class="label">${meta.label} camera</div><div class="value" data-side-role="name">—</div></div>
      <span class="badge-soft muted" data-side-role="state">Unknown</span>
    </div>
    <div class="status-row" data-side-camera="${meta.id}" data-side-role="resolutionRow">
      <div class="icon"><i class="bi bi-aspect-ratio"></i></div>
      <div class="text"><div class="label">${meta.label} resolution</div><div class="value" data-side-role="resolution">—</div></div>
      <span class="badge-soft muted" data-side-role="fps">— fps</span>
    </div>`).join("");
}

function lastFrameRows() {
  return CAMERA_FEEDS.map((meta) => `
    <div class="status-row">
      <div class="icon"><i class="bi bi-clock-history"></i></div>
      <div class="text"><div class="label">${meta.label} last frame</div><div class="value" id="lastFrame_${meta.id}">—</div></div>
    </div>`).join("");
}

function closeFrame(frame) {
  if (frame && typeof frame.close === "function") {
    try {
      frame.close();
    } catch (error) {
      /* ignore */
    }
  }
}

function setBadge(element, tone, text) {
  if (!element) return;
  element.className = `badge-soft ${tone}`;
  element.innerHTML = `<span class="status-dot status-dot-${tone === "ok" ? "ok" : tone === "warning" ? "warn" : tone === "danger" ? "danger" : "muted"}"></span>${text}`;
}

function setStatusIcon(element, tone) {
  if (!element) return;
  element.className = `icon ${tone || ""}`.trim();
}

function syncGridLayout() {
  const grid = byId("cameraGrid");
  if (!grid) return;
  const visible = Object.values(activeFeeds).filter((feed) => feed.enabled).length;
  grid.classList.toggle("single", visible <= 1);
}

async function decodeFrame(blob) {
  if (typeof window.createImageBitmap === "function") {
    return await window.createImageBitmap(blob);
  }
  return await new Promise((resolve, reject) => {
    const image = new Image();
    const url = URL.createObjectURL(blob);
    image.onload = () => {
      URL.revokeObjectURL(url);
      resolve(image);
    };
    image.onerror = () => {
      URL.revokeObjectURL(url);
      reject(new Error("Could not decode the frame"));
    };
    image.src = url;
  });
}

function cameraCard(meta, isPrimary) {
  return `<div class="video-card camera-card" id="cameraCard_${meta.id}" data-camera="${meta.id}">
    <div class="video-stage" id="videoStage_${meta.id}">
      <canvas id="videoCanvas_${meta.id}" width="1280" height="720" aria-label="${meta.label} camera video"></canvas>
      <div class="video-top">
        <span class="badge-soft muted" id="liveBadge_${meta.id}"><span class="status-dot status-dot-muted"></span>Connecting</span>
        <span class="badge-soft muted" id="cameraBadge_${meta.id}">${meta.label} camera</span>
        <span class="badge-soft muted" id="recBadge_${meta.id}">${isPrimary ? "Idle" : "Live view"}</span>
        <div class="video-top-spacer"></div>
        <span class="badge-soft muted" id="clock_${meta.id}">--:--:--</span>
      </div>
      <div class="video-idle" id="videoIdle_${meta.id}">
        <div class="idle-icon"><i class="bi bi-camera-video${isPrimary ? "" : "-fill"}"></i></div>
        <h3>${isPrimary ? "Connecting to the primary camera" : `${meta.label} camera is off`}</h3>
        <p id="videoIdleText_${meta.id}">${isPrimary ? "The live stream will appear here as soon as the camera produces frames." : `Enable the ${meta.label.toLowerCase()} camera in Settings to see this feed.`}</p>
      </div>
      <div class="video-controls">
        ${isPrimary ? `<button class="video-btn" type="button" id="audioBtn" aria-pressed="false" title="Enable live audio">
          <i class="bi bi-volume-mute"></i><span class="label">Audio off</span>
        </button>
        <button class="video-btn" type="button" id="talkBtn" aria-pressed="false" title="Click to talk through the remote speakers">
          <i class="bi bi-mic"></i><span class="label">Talk</span>
        </button>
        <button class="video-btn" type="button" id="qualityBtn" title="Switch both feeds between high and low bandwidth">
          <i class="bi bi-badge-hd"></i><span class="label" id="qualityLabel">HD</span>
        </button>` : ""}
        <button class="video-btn" type="button" data-snapshot="${meta.id}" title="Save a ${meta.label.toLowerCase()} camera snapshot">
          <i class="bi bi-camera"></i><span class="label">Snapshot</span>
        </button>
        <span class="spacer"></span>
        <button class="video-btn" type="button" data-zoom="${meta.id}" title="Cycle digital zoom">
          <i class="bi bi-zoom-in"></i><span class="label" id="zoomLabel_${meta.id}">1x</span>
        </button>
        <button class="video-btn" type="button" data-fullscreen="${meta.id}" title="Toggle full screen">
          <i class="bi bi-arrows-fullscreen"></i><span class="label">Full screen</span>
        </button>
      </div>
    </div>
    <div class="live-statusbar">
      <span><strong id="fps_${meta.id}">0</strong> fps</span>
      <span class="divider"></span>
      <span>Latency <strong id="latency_${meta.id}">—</strong></span>
      <span class="divider"></span>
      <span>Bitrate <strong id="bitrate_${meta.id}">—</strong></span>
      <span class="divider"></span>
      <span id="feedLabel_${meta.id}">${meta.label}</span>
      <span class="ms-auto" id="resolution_${meta.id}">—</span>
    </div>
  </div>`;
}

class CameraFeed {
  constructor(meta) {
    this.id = meta.id;
    this.index = meta.index;
    this.label = meta.label;
    this.card = byId(`cameraCard_${meta.id}`);
    this.stage = byId(`videoStage_${meta.id}`);
    this.canvas = byId(`videoCanvas_${meta.id}`);
    this.drawing = this.canvas.getContext("2d", { alpha: false });
    this.idle = byId(`videoIdle_${meta.id}`);
    this.idleTitle = this.idle ? this.idle.querySelector("h3") : null;
    this.idleText = byId(`videoIdleText_${meta.id}`);
    this.badge = byId(`liveBadge_${meta.id}`);
    this.nameBadge = byId(`cameraBadge_${meta.id}`);
    this.recBadge = byId(`recBadge_${meta.id}`);
    this.clockLabel = byId(`clock_${meta.id}`);
    this.fpsLabel = byId(`fps_${meta.id}`);
    this.latencyLabel = byId(`latency_${meta.id}`);
    this.bitrateLabel = byId(`bitrate_${meta.id}`);
    this.resolutionLabel = byId(`resolution_${meta.id}`);
    this.lastFrameLabel = byId(`lastFrame_${meta.id}`);
    this.queue = [];
    this.decodeCount = 0;
    this.drawn = 0;
    this.receivedBytes = 0;
    this.windowStart = performance.now();
    this.lastDrawnAt = 0;
    this.dropped = 0;
    this.name = `${meta.label} camera`;
    this.enabled = this.id === "primary";
    this.online = false;
    this.renderedOnce = false;
    this.currentResolution = "";
    this.zoom = 1;
    this.simulated = false;
    this.applyEnabled();
  }

  applyEnabled() {
    this.card?.classList.toggle("is-hidden", !this.enabled);
    sideEl(this, "statusRow")?.classList.toggle("is-hidden", !this.enabled);
    sideEl(this, "resolutionRow")?.classList.toggle("is-hidden", !this.enabled);
    syncGridLayout();
  }
  setZoom(level) {
    this.zoom = Math.max(1, Math.min(4, Number(level) || 1));
    if (this.canvas) {
      this.canvas.style.transform = `scale(${this.zoom})`;
      this.canvas.style.transformOrigin = "center center";
    }
    if (this.stage) this.stage.style.overflow = "hidden";
    const label = byId(`zoomLabel_${this.id}`);
    if (label) label.textContent = `${this.zoom.toFixed(1).replace(/\\.0$/, "")}x`;
  }


  setEnabled(enabled) {
    if (this.enabled === enabled) return;
    this.enabled = enabled;
    if (!enabled) {
      this.closeQueue();
      this.renderedOnce = false;
      this.lastDrawnAt = 0;
    }
    this.applyEnabled();
  }

  setName(name) {
    this.name = name || `${this.label} camera`;
    if (this.nameBadge) {
      this.nameBadge.textContent = this.simulated ? `${this.name} · simulator` : this.name;
      this.nameBadge.title = `${this.label} camera`;
    }
    const sideName = sideEl(this, "name");
    if (sideName) sideName.textContent = this.name;
  }

  setSimulated(simulated) {
    if (this.simulated === simulated) return;
    this.simulated = simulated;
    this.setName(this.name);
  }

  setIdle(visible, title, message) {
    if (!this.idle) return;
    this.idle.classList.toggle("hidden", !visible);
    if (visible && title && this.idleTitle) this.idleTitle.textContent = title;
    if (visible && message && this.idleText) this.idleText.textContent = message;
  }

  setStreamState(tone, text) {
    setBadge(this.badge, tone, text);
  }

  updateSideBadge(enabled, online, error) {
    const badge = sideEl(this, "state");
    const icon = sideEl(this, "icon");
    if (!enabled) {
      setBadge(badge, "muted", "Disabled");
      setStatusIcon(icon, "");
    } else if (online) {
      setBadge(badge, "ok", "Online");
      setStatusIcon(icon, "ok");
    } else {
      setBadge(badge, "danger", "Offline");
      setStatusIcon(icon, "danger");
    }
    if (badge) badge.title = error || "";
  }

  setOnline(online, error) {
    this.online = Boolean(online);
    if (!this.enabled) return;
    if (this.online) {
      if (!this.renderedOnce) {
        this.setIdle(true, "Waiting for frames", "The camera is online. The first frame will appear shortly.");
        this.setStreamState("muted", "Connecting");
      }
    } else {
      const starting = !error || /starting|applying/i.test(error);
      this.setIdle(
        true,
        starting ? "Connecting to the camera" : "Camera unavailable",
        error || "Waiting for the camera to produce frames."
      );
      this.setStreamState(starting ? "muted" : "danger", starting ? "Connecting" : "Offline");
    }
  }

  updateResolution(width, height) {
    if (!width || !height) return;
    const resolution = `${width} × ${height}`;
    if (resolution === this.currentResolution) return;
    this.currentResolution = resolution;
    if (this.resolutionLabel) this.resolutionLabel.textContent = resolution;
    const sideResolution = sideEl(this, "resolution");
    if (sideResolution) sideResolution.textContent = resolution;
  }

  updateFps(value) {
    const sideFps = sideEl(this, "fps");
    if (sideFps) sideFps.textContent = `${value ?? 0} fps`;
  }

  async enqueue(blob, timestamp, size) {
    if (!this.enabled || !this.canvas) return;
    if (this.decodeCount >= 2) {
      this.dropped += 1;
      return;
    }
    this.decodeCount += 1;
    try {
      const bitmap = await decodeFrame(blob);
      if (!this.enabled) {
        closeFrame(bitmap);
        return;
      }
      const performanceNow = performance.now() / 1000;
      const serverNow = this.serverNow ? this.serverNow() : performanceNow;
      let target = performanceNow + Math.max(0, timestamp - serverNow) + SYNC_DELAY;
      if (target < performanceNow + 0.01) target = performanceNow + 0.01;
      if (target > performanceNow + 0.75) target = performanceNow + 0.2;
      this.queue.push({ bitmap, target, size });
      dropStale(this);
    } catch (error) {
      this.dropped += 1;
    } finally {
      this.decodeCount -= 1;
    }
  }

  draw(now) {
    if (!this.enabled || !this.canvas) return;
    let chosen = null;
    while (this.queue.length && this.queue[0].target <= now + 0.004) {
      if (chosen) closeFrame(chosen.bitmap);
      chosen = this.queue.shift();
    }
    if (!chosen) return;
    const bitmap = chosen.bitmap;
    const width = bitmap.width || bitmap.naturalWidth || this.canvas.width;
    const height = bitmap.height || bitmap.naturalHeight || this.canvas.height;
    if (this.canvas.width !== width || this.canvas.height !== height) {
      this.canvas.width = width;
      this.canvas.height = height;
    }
    this.drawing.drawImage(bitmap, 0, 0, width, height);
    closeFrame(bitmap);
    this.drawn += 1;
    this.receivedBytes += chosen.size;
    this.lastDrawnAt = performance.now();
    this.renderedOnce = true;
    this.updateResolution(width, height);
    this.setIdle(false);
    const active = Boolean(activeFeeds.primary && activeFeeds.primary.motionActive);
    this.setStreamState(active && this.id === "primary" ? "warning" : "ok", active && this.id === "primary" ? "Motion" : "Live");
  }

  updateStats(latencyMs) {
    const now = performance.now();
    const seconds = Math.max(1, (now - this.windowStart) / 1000);
    if (seconds >= 1) {
      const fps = this.drawn / seconds;
      if (this.fpsLabel) this.fpsLabel.textContent = fps.toFixed(1).replace(/\.0$/, "");
      const bitrate = (this.receivedBytes * 8) / seconds / 1000;
      if (this.bitrateLabel) {
        this.bitrateLabel.textContent =
          bitrate >= 1000 ? `${(bitrate / 1000).toFixed(1)} Mbps` : `${Math.round(bitrate)} kbps`;
      }
      this.drawn = 0;
      this.receivedBytes = 0;
      this.windowStart = now;
    }
    if (this.latencyLabel) {
      this.latencyLabel.textContent = latencyMs === null ? "—" : `${Math.round(latencyMs)} ms`;
    }
    if (this.lastFrameLabel) {
      if (!this.lastDrawnAt) {
        this.lastFrameLabel.textContent = "—";
      } else {
        const age = (now - this.lastDrawnAt) / 1000;
        this.lastFrameLabel.textContent = age < 1.5 ? `${age.toFixed(1)}s ago` : `${Math.round(age)}s ago`;
      }
    }
  }

  closeQueue() {
    while (this.queue.length) closeFrame(this.queue.pop().bitmap);
  }
}

function dropStale(feed) {
  while (feed.queue.length > MAX_FRAME_QUEUE) {
    const frame = feed.queue.shift();
    closeFrame(frame.bitmap);
    feed.dropped += 1;
  }
}

const LAYOUT_KEY = "lycandrone.live.layout.v1";

function initDragLayout() {
  const zones = Array.from(document.querySelectorAll("[data-drop-zone]"));
  const panels = Array.from(document.querySelectorAll("[data-panel-id]"));
  if (!zones.length || !panels.length) return;

  // Restore a saved order/zone for each panel.
  try {
    const saved = JSON.parse(localStorage.getItem(LAYOUT_KEY) || "{}");
    for (const zone of zones) {
      for (const id of saved[zone.dataset.dropZone] || []) {
        const panel = panels.find((item) => item.dataset.panelId === id);
        if (panel && panel.parentElement !== zone) zone.appendChild(panel);
      }
    }
  } catch (_) {
    /* ignore corrupt saved layout */
  }

  let dragging = null;
  function saveLayout() {
    const state = {};
    for (const zone of zones) {
      state[zone.dataset.dropZone] = Array.from(zone.querySelectorAll("[data-panel-id]"))
        .map((panel) => panel.dataset.panelId);
    }
    try {
      localStorage.setItem(LAYOUT_KEY, JSON.stringify(state));
    } catch (_) {
      /* storage may be disabled */
    }
  }

  for (const panel of panels) {
    const handle = panel.querySelector(".panel-grip");
    if (!handle) continue;
    // The grip is the draggable element: real dragstart fires on the element
    // with draggable=true, not on the child that received mousedown.
    handle.draggable = true;
    handle.addEventListener("dragstart", (event) => {
      dragging = panel;
      panel.classList.add("is-dragging");
      event.dataTransfer.effectAllowed = "move";
      event.dataTransfer.setData("text/plain", panel.dataset.panelId);
    });
    handle.addEventListener("dragend", () => {
      panel.classList.remove("is-dragging");
      dragging = null;
      for (const zone of zones) zone.classList.remove("drag-over");
      saveLayout();
    });
  }

  for (const zone of zones) {
    zone.addEventListener("dragover", (event) => {
      if (!dragging) return;
      event.preventDefault();
      event.dataTransfer.dropEffect = "move";
      zone.classList.add("drag-over");
    });
    zone.addEventListener("dragleave", (event) => {
      if (!zone.contains(event.relatedTarget)) zone.classList.remove("drag-over");
    });
    zone.addEventListener("drop", (event) => {
      event.preventDefault();
      zone.classList.remove("drag-over");
      if (!dragging) return;
      const target = event.target.closest("[data-panel-id]");
      if (target && target !== dragging) {
        const rect = target.getBoundingClientRect();
        const before = event.clientY < rect.top + rect.height / 2;
        target.parentElement.insertBefore(dragging, before ? target : target.nextSibling);
      } else {
        zone.appendChild(dragging);
      }
      saveLayout();
    });
  }

  byId("resetLayout")?.addEventListener("click", () => {
    try {
      localStorage.removeItem(LAYOUT_KEY);
    } catch (_) {
      /* ignore */
    }
    window.location.reload();
  });
}

export async function init(ctx) {
  const content = byId("pageContent");
  const isAdmin = ctx.user.role === "admin";
  content.innerHTML = `
    <style>
      .panel-grip { cursor: grab; color: var(--bs-secondary-color, #8a96a8); padding: .15rem .35rem; border-radius: .3rem; user-select: none; }
      .panel-grip:hover { background: rgba(255,255,255,.08); color: var(--bs-body-color, #e6edf5); }
      .panel-grip:active { cursor: grabbing; }
      .panel.is-dragging { opacity: .45; outline: 1px dashed var(--bs-primary, #4d9fff); }
      [data-drop-zone].drag-over { outline: 1px dashed var(--bs-primary, #4d9fff); outline-offset: 4px; }
    </style>
    <section class="page-head">
      <div>
        <h2>Live view</h2>
        <p>Real-time video from your enabled cameras. Audio and recording use <strong id="pageCameraName">the primary camera</strong>.</p>
      </div>
      <div class="head-actions">
        <button class="btn btn-ghost" type="button" id="pageSnapshotBtn"><i class="bi bi-camera me-2"></i>Primary snapshot</button>
        <a class="btn btn-ghost" href="/recordings"><i class="bi bi-camera-replay me-2"></i>Recordings</a>
        <a class="btn btn-primary" href="/events"><i class="bi bi-activity me-2"></i>Motion events</a>
        <button class="btn btn-ghost" type="button" id="resetLayout" title="Restore the default panel order"><i class="bi bi-arrow-counterclockwise me-2"></i>Reset layout</button>
      </div>
    </section>

    <div class="live-layout">
      <div class="live-main" data-drop-zone="main">
        <div class="camera-grid" id="cameraGrid">
          ${CAMERA_FEEDS.map((meta) => cameraCard(meta, meta.id === "primary")).join("")}
        </div>

        <div class="panel mt-3" data-panel-id="recent">
          <div class="section-head">
            <div>
              <h2>Recent motion</h2>
              <p>Latest activity captured by the primary camera.</p>
            </div>
            <div class="d-flex align-items-center gap-2">
              <span class="panel-grip" title="Drag to move"><i class="bi bi-grip-vertical"></i></span>
              <a class="btn btn-ghost btn-sm" href="/events">View all</a>
            </div>
          </div>
          <div class="event-feed" id="recentEvents">
            <div class="feed-placeholder">Loading recent events…</div>
          </div>
        </div>
      </div>

      <aside class="live-side" data-drop-zone="side">
        <div class="panel side-panel" data-panel-id="status">
          <div class="side-panel-title"><span class="panel-grip" title="Drag to move"><i class="bi bi-grip-vertical"></i></span><span>Camera status</span><span class="badge-soft muted" id="cameraStateBadge">Unknown</span></div>
          <div class="status-list">
            ${statusRows()}
            <div class="status-row">
              <div class="icon" id="audioIcon"><i class="bi bi-mic"></i></div>
              <div class="text"><div class="label">Microphone</div><div class="value" id="audioDevice">—</div></div>
              <span class="badge-soft muted" id="audioBadge">—</span>
            </div>
            <div class="status-row">
              <div class="icon" id="recordingIcon"><i class="bi bi-record-circle"></i></div>
              <div class="text"><div class="label">Recording</div><div class="value" id="recordingState">—</div></div>
              <span class="badge-soft muted" id="recordingBadge">—</span>
            </div>
          </div>
          <div class="connection-tile">
            <span class="status-dot status-dot-muted" id="wsDot"></span>
            <div class="min-w-0">
              <strong id="wsState">Connecting</strong>
              <div id="wsDetail" class="text-truncate">Opening secure stream…</div>
            </div>
          </div>
        </div>

        <div class="panel side-panel" data-panel-id="resources">
          <div class="side-panel-title"><span class="panel-grip" title="Drag to move"><i class="bi bi-grip-vertical"></i></span><span>Camera resources</span><span class="badge-soft muted" id="cameraResourceBadge">—</span></div>
          <div class="status-list" id="cameraResourceList">
            <div class="status-row">
              <div class="icon"><i class="bi bi-cpu"></i></div>
              <div class="text"><div class="label">Capture resources</div><div class="value">Collecting…</div></div>
            </div>
          </div>
          <div class="status-row mt-2">
            <div class="icon" id="aiModelIcon"><i class="bi bi-robot"></i></div>
            <div class="text"><div class="label">AI detection</div><div class="value" id="aiModelValue">—</div></div>
            <span class="badge-soft muted" id="aiModelBadge">—</span>
          </div>
        </div>

        <div class="panel side-panel" data-panel-id="motion">
          <div class="side-panel-title"><span class="panel-grip" title="Drag to move"><i class="bi bi-grip-vertical"></i></span><span>Primary motion detection</span><span class="badge-soft muted" id="motionBadge">—</span></div>
          <div class="motion-meter">
            <div class="track"><div class="fill" id="motionFill"></div></div>
            <div class="labels">
              <span>Area <strong id="motionArea">0%</strong></span>
              <span>Threshold <strong id="motionThreshold">—</strong></span>
            </div>
          </div>
          <div class="status-list mt-3">
            <div class="status-row">
              <div class="icon"><i class="bi bi-sliders2"></i></div>
              <div class="text"><div class="label">Sensitivity</div><div class="value" id="motionSensitivity">—</div></div>
            </div>
            <div class="status-row">
              <div class="icon"><i class="bi bi-cpu"></i></div>
              <div class="text"><div class="label">Encoder</div><div class="value" id="recordingEncoder">—</div></div>
            </div>
            ${lastFrameRows()}
          </div>
        </div>

        <div class="panel side-panel" data-panel-id="actions">
          <div class="side-panel-title"><span class="panel-grip" title="Drag to move"><i class="bi bi-grip-vertical"></i></span><span>Quick actions</span></div>
          <div class="quick-grid">
            <button class="quick-btn" type="button" id="quickSnapshot"><i class="bi bi-camera"></i>Primary snapshot</button>
            <button class="quick-btn" type="button" id="quickFullscreen"><i class="bi bi-arrows-fullscreen"></i>Primary full screen</button>
            <a class="quick-btn" href="/recordings"><i class="bi bi-camera-replay"></i>Recordings</a>
            <a class="quick-btn" href="/events"><i class="bi bi-activity"></i>Events</a>
            <a class="quick-btn" href="/settings"><i class="bi bi-sliders"></i>Settings</a>
            <button class="quick-btn" type="button" id="restartCamera" ${isAdmin ? "" : "hidden"}>
              <i class="bi bi-arrow-repeat"></i>Restart cameras
            </button>
          </div>
        </div>
      </aside>
    </div>`;

  initDragLayout();

  activeFeeds = {};
  for (const meta of CAMERA_FEEDS) {
    const feed = new CameraFeed(meta);
    feed.serverNow = () => serverOffset + performance.now() / 1000;
    activeFeeds[feed.id] = feed;
  }
  const primaryFeed = activeFeeds.primary;
  syncGridLayout();

  let socket = null;
  let stopped = false;
  let retry = 0;
  let reconnectTimer = null;
  let serverOffset = 0;
  let profile = "hi";
  let audioEnabled = false;
  let audioContext = null;
  let audioGain = null;
  let nextAudioTime = 0;
  let pingSentAt = 0;
  let pingTimer = null;
  let latencyMs = null;
  let audioAvailable = false;
  let talkSocket = null;
  let talkContext = null;
  let talkProcessor = null;
  let talkStream = null;
  let talking = false;
  let recentRefreshAt = 0;

  function serverNow() {
    return serverOffset + performance.now() / 1000;
  }

  function setConnection(tone, state, detail) {
    const dot = byId("wsDot");
    const label = byId("wsState");
    const text = byId("wsDetail");
    if (dot) dot.className = `status-dot status-dot-${tone}`;
    if (label) label.textContent = state;
    if (text) text.textContent = detail;
  }

  function applySidePanel(cameras, primary) {
    // Update the status list directly from API data. This keeps the panel
    // accurate even if a feed object was not created for a disabled camera.
    for (const meta of CAMERA_FEEDS) {
      const camera = cameras.find((item) => item && (
        item.camera_id === meta.id || Number(item.camera_index) === meta.index
      ));
      const nameEl = document.querySelector(`[data-side-camera="${meta.id}"] [data-side-role="name"]`);
      const resolutionEl = document.querySelector(`[data-side-camera="${meta.id}"] [data-side-role="resolution"]`);
      const fpsEl = document.querySelector(`[data-side-camera="${meta.id}"] [data-side-role="fps"]`);
      if (!camera) {
        if (nameEl) nameEl.textContent = "—";
        if (resolutionEl) resolutionEl.textContent = "—";
        if (fpsEl) fpsEl.textContent = "— fps";
        continue;
      }
      if (nameEl) nameEl.textContent = camera.name || `${meta.label} camera`;
      if (resolutionEl && camera.width && camera.height) {
        resolutionEl.textContent = `${camera.width} × ${camera.height}`;
      }
      if (fpsEl) fpsEl.textContent = `${camera.fps ?? 0} fps`;
      const badgeEl = document.querySelector(`[data-side-camera="${meta.id}"] [data-side-role="state"]`);
      if (badgeEl) {
        if (camera.enabled === false) setBadge(badgeEl, "muted", "Disabled");
        else if (camera.online) setBadge(badgeEl, "ok", "Online");
        else setBadge(badgeEl, "danger", "Offline");
        badgeEl.title = camera.error || "";
      }
    }
    const stateBadge = byId("cameraStateBadge");
    if (stateBadge) {
      if (primary && primary.enabled !== false && primary.online) {
        setBadge(stateBadge, "ok", "Online");
      } else if (primary && primary.error && !/starting|applying/i.test(primary.error)) {
        setBadge(stateBadge, "danger", "Offline");
      } else {
        setBadge(stateBadge, "muted", "Connecting");
      }
    }
  }

  function applyCameras(cameras) {
    if (!Array.isArray(cameras)) return;
    for (const camera of cameras) {
      const meta = feedForIndex(camera.camera_index)
        || CAMERA_FEEDS.find((feed) => feed.id === camera.camera_id)
        || CAMERA_FEEDS.find((feed) => feed.id === "primary");
      if (!meta || Math.abs(meta.index - Number(camera.camera_index || meta.index)) > 1) continue;
      const feed = activeFeeds[meta.id];
      if (!feed) continue;
      const enabled = camera.enabled !== false;
      feed.setEnabled(enabled);
      feed.setName(camera.name || `${feed.label} camera`);
      feed.setSimulated(Boolean(camera.simulated));
      if (camera.width && camera.height) feed.updateResolution(camera.width, camera.height);
      if (camera.fps !== undefined) feed.updateFps(camera.fps);
      feed.setOnline(Boolean(camera.online), camera.error);
      feed.updateSideBadge(enabled, Boolean(camera.online), camera.error);
    }
    const primary = cameras.find((camera) => camera.camera_id === "primary");
    if (primary) {
      byId("pageCameraName").textContent = primary.name || "the primary camera";
    }
    syncGridLayout();
  }

  function playAudio(buffer, timestamp) {
    if (!audioEnabled || !audioContext || !audioGain) return;
    const samples = Math.floor(buffer.byteLength / 2);
    if (!samples || samples < 16) return;
    const view = new DataView(buffer);
    const audioBuffer = audioContext.createBuffer(1, samples, 16000);
    const channel = audioBuffer.getChannelData(0);
    for (let index = 0; index < samples; index += 1) {
      channel[index] = view.getInt16(index * 2, true) / 32768;
    }
    const now = audioContext.currentTime;
    const delay = Math.max(0, timestamp - serverNow()) + SYNC_DELAY;
    let when = now + delay;
    if (when < now + 0.02) when = now + 0.02;
    if (when > now + 0.8) when = now + 0.12;
    if (nextAudioTime > now + 1.2) nextAudioTime = 0;
    if (when < nextAudioTime - 0.03) when = nextAudioTime;
    if (when < now + 0.01) when = now + 0.01;
    const source = audioContext.createBufferSource();
    source.buffer = audioBuffer;
    source.connect(audioGain);
    source.start(when);
    nextAudioTime = when + audioBuffer.duration;
  }

  function handleBinary(data) {
    if (!(data instanceof ArrayBuffer) || data.byteLength < 2) return;
    const view = new DataView(data);
    const kind = String.fromCharCode(view.getUint8(0));
    if (kind === "V" && data.byteLength > 18) {
      const cameraIndex = view.getUint8(1);
      const timestamp = view.getFloat64(2, false);
      const jpeg = new Blob([data.slice(18)], { type: "image/jpeg" });
      const meta = feedForIndex(cameraIndex);
      const feed = meta ? activeFeeds[meta.id] : null;
      if (!feed) return;
      feed.enqueue(jpeg, timestamp, data.byteLength - 18);
      return;
    }
    if (kind === "A" && data.byteLength > 13) {
      if (!audioEnabled) return;
      const timestamp = view.getFloat64(1, false);
      playAudio(data.slice(13), timestamp);
    }
  }

  function handleMessage(payload) {
    if (!payload || typeof payload !== "object") return;
    if (payload.type === "hello") {
      serverOffset = Number(payload.server_mono || 0) - performance.now() / 1000;
      const cameras = Array.isArray(payload.cameras) && payload.cameras.length
        ? payload.cameras
        : payload.camera
          ? [payload.camera]
          : [];
      applyCameras(cameras);
      audioAvailable = Boolean(payload.audio && payload.audio.enabled);
      updateAudioButton();
      if (audioEnabled && audioAvailable && socket) {
        socket.send(JSON.stringify({ type: "audio", enabled: true }));
      }
      setConnection("ok", "Stream connected", `${payload.viewer_id || ""} · ${profile === "hi" ? "high quality" : "low bandwidth"}`.trim());
      retry = 0;
    } else if (payload.type === "pong") {
      if (pingSentAt) {
        const rtt = performance.now() - pingSentAt;
        if (Number.isFinite(payload.server_mono)) {
          const estimate = Number(payload.server_mono) - performance.now() / 1000 - rtt / 2000;
          serverOffset = serverOffset * 0.72 + estimate * 0.28;
        }
        latencyMs = rtt / 2;
        pingSentAt = 0;
      }
    } else if (payload.type === "stats") {
      /* Viewer counters are not displayed on this page. */
    } else if (payload.type === "profile") {
      if (payload.profile === "hi" || payload.profile === "lo") {
        profile = payload.profile;
        updateQualityButton();
      }
    }
  }

  function updateAudioButton() {
    const button = byId("audioBtn");
    if (!button) return;
    const icon = button.querySelector("i");
    const label = button.querySelector(".label");
    button.classList.toggle("active", audioEnabled);
    button.setAttribute("aria-pressed", String(audioEnabled));
    if (icon) icon.className = `bi ${audioEnabled ? "bi-volume-up" : "bi-volume-mute"}`;
    if (label) label.textContent = audioEnabled ? "Audio on" : audioAvailable ? "Enable audio" : "No audio";
    button.disabled = !audioAvailable && !audioEnabled;
    button.title = audioAvailable ? (audioEnabled ? "Mute live audio" : "Enable live audio") : "Microphone is disabled or unavailable";
  }

  async function toggleAudio() {
    if (!audioAvailable && !audioEnabled) {
      ctx.toast("Live audio is disabled in the server settings.", "warning");
      return;
    }
    if (!audioEnabled) {
      try {
        const AudioCtor = window.AudioContext || window.webkitAudioContext;
        if (!AudioCtor) {
          ctx.toast("This browser does not support live audio playback.", "danger");
          return;
        }
        if (!audioContext) {
          audioContext = new AudioCtor();
          audioGain = audioContext.createGain();
          audioGain.gain.value = 0.95;
          audioGain.connect(audioContext.destination);
        }
        await audioContext.resume();
        audioEnabled = true;
        nextAudioTime = 0;
        socket?.send(JSON.stringify({ type: "audio", enabled: true }));
        updateAudioButton();
        ctx.toast("Live audio enabled. Use the same button to mute.", "success");
      } catch (error) {
        ctx.toast("The browser blocked audio playback. Click the page and try again.", "warning");
      }
      return;
    }
    audioEnabled = false;
    socket?.send(JSON.stringify({ type: "audio", enabled: false }));
    updateAudioButton();
  }
  function toggleTalk() {
    if (talking) stopTalk(); else startTalk();
  }

  function updateTalkButton() {
    const button = byId("talkBtn");
    if (!button) return;
    button.classList.toggle("active", talking);
    button.setAttribute("aria-pressed", String(talking));
    const icon = button.querySelector("i");
    if (icon) icon.className = `bi ${talking ? "bi-mic-fill" : "bi-mic"}`;
    const label = button.querySelector(".label");
    if (label) label.textContent = talking ? "Talking" : "Talk";
  }

  async function startTalk() {
    if (talking) return;
    let stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          channelCount: 1,
          sampleRate: 48000,
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      });
    } catch (error) {
      if (!window.isSecureContext) {
        ctx.toast("Talk requires HTTPS or localhost. Open this page over HTTPS.", "danger");
      } else if (
        error &&
        error.name === "NotAllowedError" &&
        document.permissionsPolicy &&
        typeof document.permissionsPolicy.allowsFeature === "function" &&
        !document.permissionsPolicy.allowsFeature("microphone")
      ) {
        ctx.toast("Microphone access is blocked by the server's permissions policy.", "danger");
      } else {
        ctx.toast("Microphone permission is required to talk.", "danger");
      }
      return;
    }
    const AudioCtor = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtor) {
      ctx.toast("This browser does not support microphone capture.", "danger");
      stream.getTracks().forEach((track) => track.stop());
      return;
    }
    const context = new AudioCtor({ sampleRate: 48000 });
    const source = context.createMediaStreamSource(stream);
    const talkFilter = context.createBiquadFilter();
    talkFilter.type = "highpass";
    talkFilter.frequency.value = 120;
    const talkGain = context.createGain();
    talkGain.gain.value = 1.8;
    const processor = context.createScriptProcessor(4096, 1, 1);
    const silent = context.createGain();
    silent.gain.value = 0;
    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    const socket = new WebSocket(`${protocol}//${window.location.host}/ws/talk`);
    socket.binaryType = "arraybuffer";
    socket.onopen = () => {
      processor.onaudioprocess = (event) => {
        const input = event.inputBuffer.getChannelData(0);
        const pcm = new Int16Array(input.length);
        for (let i = 0; i < input.length; i += 1) {
          const sample = Math.max(-1, Math.min(1, input[i]));
          pcm[i] = sample < 0 ? sample * 0x8000 : sample * 0x7fff;
        }
        if (socket.readyState === WebSocket.OPEN) socket.send(pcm.buffer);
      };
      source.connect(talkFilter);
      talkFilter.connect(talkGain);
      talkGain.connect(processor);
      // A script processor must reach a destination to run; route through a
      // muted gain so the local microphone is not played back to the speakers.
      processor.connect(silent);
      silent.connect(context.destination);
      talkStream = stream;
      talkContext = context;
      talkProcessor = processor;
      talkSocket = socket;
      talking = true;
      updateTalkButton();
      ctx.toast("Talking. Click Talk again to stop.", "success");
    };
    socket.onclose = () => {
      if (talking) stopTalk();
    };
    socket.onerror = () => {
      ctx.toast("Talk channel failed.", "danger");
      stopTalk();
    };
  }

  function stopTalk() {
    if (talkProcessor) {
      talkProcessor.disconnect();
      talkProcessor.onaudioprocess = null;
      talkProcessor = null;
    }
    if (talkContext) {
      talkContext.close().catch(() => {});
      talkContext = null;
    }
    if (talkStream) {
      talkStream.getTracks().forEach((track) => track.stop());
      talkStream = null;
    }
    if (talkSocket) {
      try { talkSocket.close(); } catch (error) {}
      talkSocket = null;
    }
    talking = false;
    updateTalkButton();
  }


  function updateQualityButton() {
    const label = byId("qualityLabel");
    const button = byId("qualityBtn");
    if (label) label.textContent = profile === "hi" ? "HD" : "Low";
    if (button) {
      button.classList.toggle("active", profile === "lo");
      const icon = button.querySelector("i");
      if (icon) icon.className = `bi ${profile === "hi" ? "bi-badge-hd" : "bi-badge-sd"}`;
    }
  }

  function toggleQuality() {
    profile = profile === "hi" ? "lo" : "hi";
    if (socket && socket.readyState === WebSocket.OPEN) {
      socket.send(JSON.stringify({ type: "profile", profile }));
    }
    updateQualityButton();
    ctx.toast(profile === "hi" ? "High quality streams selected." : "Low bandwidth streams selected.", "info");
  }

  function scheduleReconnect() {
    if (stopped) return;
    clearTimeout(reconnectTimer);
    const delay = Math.min(15000, 1000 * 2 ** retry);
    retry += 1;
    setConnection("warn", "Reconnecting", `Retrying in ${Math.round(delay / 1000)}s…`);
    reconnectTimer = setTimeout(connect, delay);
  }

  function connect() {
    if (stopped) return;
    clearTimeout(reconnectTimer);
    try {
      socket?.close(1000, "reconnect");
    } catch (error) {
      /* ignore */
    }
    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    const url = `${protocol}//${window.location.host}/ws/live?profile=${encodeURIComponent(profile)}&audio=${audioEnabled ? "true" : "false"}`;
    setConnection("warn", "Connecting", "Opening live stream…");
    for (const feed of Object.values(activeFeeds)) {
      if (feed.enabled) feed.setStreamState("muted", "Connecting");
    }
    const current = new WebSocket(url);
    current.binaryType = "arraybuffer";
    socket = current;
    current.addEventListener("open", () => {
      if (socket !== current) return;
      retry = 0;
      setConnection("ok", "Stream connected", "Receiving camera data…");
      clearInterval(pingTimer);
      pingTimer = setInterval(() => {
        if (socket && socket.readyState === WebSocket.OPEN) {
          pingSentAt = performance.now();
          socket.send(JSON.stringify({ type: "ping", t: performance.now() / 1000 }));
        }
      }, 10000);
    });
    current.addEventListener("message", (event) => {
      if (socket !== current) return;
      if (event.data instanceof ArrayBuffer) {
        handleBinary(event.data);
      } else {
        try {
          handleMessage(JSON.parse(event.data));
        } catch (error) {
          /* ignore malformed control messages */
        }
      }
    });
    current.addEventListener("close", (event) => {
      if (socket !== current) return;
      socket = null;
      clearInterval(pingTimer);
      for (const feed of Object.values(activeFeeds)) {
        feed.closeQueue();
        feed.setStreamState("danger", "Offline");
        if (feed.enabled) {
          feed.setIdle(true, "Stream disconnected", "Attempting to reconnect to the camera stream…");
        }
      }
      if (event.code === 4401) {
        window.location.assign(`/login?next=${encodeURIComponent(window.location.pathname)}`);
        return;
      }
      if (event.code === 4403) {
        setConnection("danger", "Access denied", "Your IP address or session is not permitted.");
        ctx.toast("Live streaming was refused by the server.", "danger");
        return;
      }
      scheduleReconnect();
    });
    current.addEventListener("error", () => {
      if (socket === current) setConnection("warn", "Connection problem", "Waiting to reconnect…");
    });
  }

  async function saveSnapshot(cameraId, button) {
    if (button) ctx.setBusy(button, true, "Saving…");
    try {
      const response = await fetch(`/api/stream/snapshot.jpg?quality=92&camera=${encodeURIComponent(cameraId)}`, { credentials: "same-origin" });
      if (!response.ok) {
        let message = `Snapshot failed (${response.status})`;
        try {
          const payload = await response.json();
          if (payload && payload.detail) message = payload.detail;
        } catch (error) {
          /* ignore */
        }
        throw new Error(message);
      }
      const blob = await response.blob();
      const stamp = new Date().toISOString().replace(/[-:]/g, "").replace(/\..*/, "");
      const objectUrl = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = objectUrl;
      anchor.download = `laptop-cctv-${cameraId}-${stamp}.jpg`;
      document.body.append(anchor);
      anchor.click();
      anchor.remove();
      setTimeout(() => URL.revokeObjectURL(objectUrl), 5000);
      ctx.toast("Snapshot saved to your downloads.", "success");
    } catch (error) {
      ctx.toast(error.message || "Could not save a snapshot.", "danger");
    } finally {
      if (button) ctx.setBusy(button, false);
    }
  }

  async function toggleFullscreen(cameraId) {
    const feed = activeFeeds[cameraId] || primaryFeed;
    try {
      if (document.fullscreenElement) {
        await document.exitFullscreen();
      } else {
        await feed.stage.requestFullscreen();
      }
    } catch (error) {
      ctx.toast("Full screen is not available in this browser.", "warning");
    }
  }

  async function restartCamera(button) {
    const confirmed = await ctx.confirmDialog({
      title: "Restart the cameras?",
      message: "Every enabled capture device will be reopened. Live view and recording pause for a few seconds.",
      confirmText: "Restart",
    });
    if (!confirmed) return;
    if (button) ctx.setBusy(button, true, "Restarting…");
    try {
      await ctx.api("/api/camera/restart?camera=all", { method: "POST" });
      ctx.toast("Camera restart requested.", "success");
      setTimeout(refreshStatus, 1500);
    } catch (error) {
      ctx.toast(error.message, "danger");
    } finally {
      if (button) ctx.setBusy(button, false);
    }
  }

  function renderRecentEvents(items) {
    const container = byId("recentEvents");
    if (!container) return;
    if (!Array.isArray(items) || !items.length) {
      container.innerHTML = `<div class="feed-placeholder"><i class="bi bi-activity me-2"></i>No motion events yet. Activity will appear here as it happens.</div>`;
      return;
    }
    container.innerHTML = items
      .map((item) => {
        const snapshot = item.snapshot_url
          ? `<button class="feed-thumb" type="button" data-image="${ctx.esc(item.snapshot_url)}" data-title="Motion · ${ctx.esc(ctx.formatShortDate(item.occurred_at))}">
               <img src="${ctx.esc(item.snapshot_url)}" alt="" loading="lazy">
             </button>`
          : `<div class="feed-thumb feed-thumb-empty"><i class="bi bi-image"></i></div>`;
        return `<div class="feed-item">
          ${snapshot}
          <div class="min-w-0 flex-grow-1">
            <div class="feed-title">Motion detected <span class="badge-soft ${item.alert_sent ? "ok" : "muted"}">${item.alert_sent ? "alerted" : `${Number(item.area_percent || 0).toFixed(1)}%`}</span></div>
            <div class="feed-meta">${ctx.esc(ctx.formatShortDate(item.occurred_at))} · ${ctx.esc(item.camera_name || "Camera")}</div>
          </div>
          ${item.recording_id ? `<button class="btn btn-ghost btn-sm" type="button" data-play="${item.recording_id}" title="Play recording"><i class="bi bi-play-fill"></i></button>` : ""}
        </div>`;
      })
      .join("");
  }

  async function loadRecentEvents(force = false) {
    const now = Date.now();
    if (!force && now - recentRefreshAt < 20000) return;
    recentRefreshAt = now;
    try {
      const payload = await ctx.api("/api/events?page=1&page_size=5");
      renderRecentEvents(payload.items || []);
    } catch (error) {
      const container = byId("recentEvents");
      if (container) {
        container.innerHTML = `<div class="feed-placeholder text-danger"><i class="bi bi-exclamation-octagon me-2"></i>${ctx.esc(error.message)}</div>`;
      }
    }
  }

  function updateMotion(motion) {
    if (!motion) return;
    const active = Boolean(motion.active);
    const area = Number(motion.area_percent || 0);
    const threshold = Number(motion.threshold_percent || 0);
    const fill = byId("motionFill");
    if (fill) fill.style.width = `${Math.min(100, Math.max(0, area * 8))}%`;
    byId("motionArea").textContent = `${area.toFixed(2)}%`;
    byId("motionThreshold").textContent = `${threshold.toFixed(2)}%`;
    byId("motionSensitivity").textContent = `${motion.sensitivity ?? "—"} / 100`;
    setBadge(byId("motionBadge"), active ? "ok" : motion.enabled === false ? "muted" : "info", active ? "Motion" : motion.enabled === false ? "Disabled" : "Clear");
    primaryFeed.motionActive = active;
    setStatusIcon(sideEl(primaryFeed, "icon"), active ? "warn" : primaryFeed.online ? "ok" : "danger");
    if (active) primaryFeed.setStreamState("warning", "Motion");
    else if (primaryFeed.enabled && primaryFeed.renderedOnce) primaryFeed.setStreamState("ok", "Live");
  }

  function renderCameraResources(metrics) {
    const container = byId("cameraResourceList");
    if (!container) return;
    const summary = metrics || {};
    const cameras = Array.isArray(summary.cameras) ? summary.cameras : [];
    const online = Number(summary.online || 0);
    const total = Number(summary.camera_count ?? cameras.length);
    setBadge(
      byId("cameraResourceBadge"),
      summary.offline ? "warning" : cameras.length ? "ok" : "muted",
      cameras.length ? `${online}/${total} online` : "No cameras"
    );
    if (!cameras.length) {
      container.innerHTML = `<div class="status-row">
        <div class="icon"><i class="bi bi-cpu"></i></div>
        <div class="text"><div class="label">Capture resources</div><div class="value">No cameras configured</div></div>
      </div>`;
      return;
    }
    const totalCpu = Number(summary.cpu_percent_total || 0);
    const totalMemory = Number(summary.memory_bytes_total || 0);
    container.innerHTML = [
      `<div class="status-row">
        <div class="icon"><i class="bi bi-cpu"></i></div>
        <div class="text"><div class="label">Capture total</div><div class="value">CPU ${totalCpu.toFixed(1)}% · ${ctx.esc(ctx.formatBytes(totalMemory))}</div></div>
      </div>`,
      ...cameras.map((cam) => {
        const resources = cam.resources || {};
        const errors = cam.errors || {};
        const cpu = Number(resources.cpu_percent || 0);
        const memory = resources.memory_human || ctx.formatBytes(Number(resources.memory_bytes || 0));
        const errorCount = Number(errors.count || 0);
        const tone = cam.online ? "ok" : "danger";
        return `<div class="status-row" title="${ctx.esc(cam.error || "")}">
          <div class="icon"><i class="bi bi-cpu"></i></div>
          <div class="text"><div class="label">${ctx.esc(cam.name || cam.id || "Camera")}</div><div class="value">CPU ${cpu.toFixed(1)}% · ${ctx.esc(memory)}${errorCount ? ` · ${errorCount} err` : ""}</div></div>
          <span class="badge-soft ${tone}">${cam.online ? "Live" : "Off"}</span>
        </div>`;
      }),
    ].join("");
  }

  function renderAiStatus(ai) {
    const value = byId("aiModelValue");
    const badge = byId("aiModelBadge");
    const icon = byId("aiModelIcon");
    if (!value || !badge) return;
    const status = ai || {};
    const loaded = Array.isArray(status.loaded) ? status.loaded : [];
    const enabled = Boolean(status.enabled);
    if (!enabled) {
      value.textContent = status.onnxruntime ? "Initializing" : "ONNX Runtime not installed";
    } else if (!loaded.length) {
      value.textContent = "No models loaded";
    } else {
      value.textContent = loaded.slice(0, 3).join(", ") + (loaded.length > 3 ? ` +${loaded.length - 3}` : "");
    }
    setBadge(badge, enabled ? (loaded.length ? "ok" : "warning") : "muted", enabled ? (loaded.length ? "Ready" : "Idle") : "Off");
    if (icon) icon.className = enabled && loaded.length ? "icon ok" : "icon";
    if (status.last_error) {
      value.title = status.last_error;
    } else {
      value.removeAttribute("title");
    }
  }

  async function refreshStatus() {
    try {
      const status = await ctx.api("/api/status");
      const cameras = Array.isArray(status.cameras)
        ? status.cameras
        : status.camera
          ? [status.camera]
          : [];
      applyCameras(cameras);
      applySidePanel(cameras, cameras.find((camera) => camera.camera_id === "primary") || status.camera || {});
      renderCameraResources(status.camera_metrics || {});
      renderAiStatus(status.ai || {});
      const primary = cameras.find((camera) => camera.camera_id === "primary") || status.camera || {};
      const audio = status.audio || {};
      const recording = status.recording || {};

      byId("audioDevice").textContent = audio.enabled ? audio.device || "Default microphone" : "Disabled";
      const audioTone = audio.enabled ? (audio.capturing ? "ok" : "warning") : "muted";
      setBadge(byId("audioBadge"), audioTone, audio.enabled ? (audio.capturing ? "Live" : "Unavailable") : "Off");
      setStatusIcon(byId("audioIcon"), audio.enabled ? (audio.capturing ? "ok" : "warn") : "");
      audioAvailable = Boolean(audio.enabled && audio.live_enabled && audio.capturing);
      if (audioEnabled && !audioAvailable) {
        audioEnabled = false;
        socket?.send(JSON.stringify({ type: "audio", enabled: false }));
      }
      updateAudioButton();

      const recBadge = byId("recBadge_primary");
      if (recording.active) {
        const mode = String(recording.mode || "").toLowerCase();
        byId("recordingState").textContent = mode === "continuous" ? "Continuous" : "Motion segment";
        setBadge(byId("recordingBadge"), "danger", "Recording");
        setStatusIcon(byId("recordingIcon"), "danger");
        if (recBadge) {
          recBadge.className = "badge-soft danger recording-blink";
          recBadge.innerHTML = `<span class="status-dot status-dot-danger"></span>Rec ${ctx.esc(ctx.formatDuration(recording.duration_s || 0))}`;
        }
      } else {
        byId("recordingState").textContent = recording.mode === "off" ? "Disabled" : "Standby";
        setBadge(byId("recordingBadge"), "muted", recording.mode === "off" ? "Off" : "Idle");
        setStatusIcon(byId("recordingIcon"), "");
        if (recBadge) {
          recBadge.className = "badge-soft muted";
          recBadge.innerHTML = `<span class="status-dot status-dot-muted"></span>${recording.mode === "off" ? "Recording off" : "Standby"}`;
        }
      }
      byId("recordingEncoder").textContent = recording.encoder || "—";
      updateMotion(primary.motion || {});
      if (primary.last_frame_age_s === null || primary.last_frame_age_s === undefined) {
        byId("lastFrame_primary").textContent = "—";
      } else {
        byId("lastFrame_primary").textContent = `${Number(primary.last_frame_age_s).toFixed(1)}s`;
      }
    } catch (error) {
      setConnection("danger", "Status unavailable", error.message);
    }
  }

  function clock() {
    const text = new Intl.DateTimeFormat(undefined, {
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    }).format(new Date());
    for (const feed of Object.values(activeFeeds)) {
      if (feed.clockLabel) feed.clockLabel.textContent = text;
    }
  }

  function renderLoop() {
    if (stopped) return;
    if (!document.hidden) {
      const now = performance.now() / 1000;
      for (const feed of Object.values(activeFeeds)) feed.draw(now);
    }
    requestAnimationFrame(renderLoop);
  }

  byId("audioBtn").addEventListener("click", toggleAudio);
  byId("talkBtn")?.addEventListener("click", toggleTalk);
  byId("qualityBtn").addEventListener("click", toggleQuality);
  byId("pageSnapshotBtn").addEventListener("click", (event) => saveSnapshot("primary", event.currentTarget));
  byId("quickSnapshot").addEventListener("click", (event) => saveSnapshot("primary", event.currentTarget));
  byId("quickFullscreen").addEventListener("click", () => toggleFullscreen("primary"));
  byId("restartCamera").addEventListener("click", (event) => restartCamera(event.currentTarget));
  document.querySelectorAll("[data-snapshot]").forEach((button) => {
    button.addEventListener("click", (event) =>
      saveSnapshot(event.currentTarget.dataset.snapshot, event.currentTarget)
    );
  });
  document.querySelectorAll("[data-zoom]").forEach((button) => {
    button.addEventListener("click", () => {
      const feed = activeFeeds[button.dataset.zoom];
      if (!feed) return;
      const levels = [1, 1.5, 2, 3, 4];
      const next = levels.find((level) => level > feed.zoom + 0.05) || levels[0];
      feed.setZoom(next);
    });
  });
  document.querySelectorAll("[data-fullscreen]").forEach((button) => {
    button.addEventListener("click", (event) =>
      toggleFullscreen(event.currentTarget.dataset.fullscreen)
    );
  });

  byId("recentEvents").addEventListener("click", async (event) => {
    const imageButton = event.target.closest("[data-image]");
    if (imageButton) {
      ctx.openImageModal(imageButton.dataset.image, imageButton.dataset.title || "Motion snapshot", imageButton.dataset.image);
      return;
    }
    const playButton = event.target.closest("[data-play]");
    if (playButton) {
      try {
        const recording = await ctx.api(`/api/recordings/${playButton.dataset.play}`);
        if (recording.file_url) {
          ctx.openVideoModal(recording.file_url, `Motion recording · ${ctx.formatShortDate(recording.started_at)}`, `${recording.duration_human} · ${recording.size_human}${recording.has_audio ? " · audio" : ""}`);
        } else {
          ctx.toast("The recording file is not available.", "warning");
        }
      } catch (error) {
        ctx.toast(error.message, "danger");
      }
    }
  });

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) {
      refreshStatus();
      loadRecentEvents(true);
    }
  });

  window.addEventListener("pagehide", () => {
    stopped = true;
    clearTimeout(reconnectTimer);
    clearInterval(pingTimer);
    for (const feed of Object.values(activeFeeds)) feed.closeQueue();
    try {
      socket?.close(1000, "page hidden");
    } catch (error) {
      /* ignore */
    }
    socket = null;
  });

  updateQualityButton();
  updateAudioButton();
  clock();
  setInterval(clock, 1000);
  setInterval(() => {
    for (const feed of Object.values(activeFeeds)) feed.updateStats(latencyMs);
  }, 1000);
  setInterval(refreshStatus, 5000);
  setInterval(() => loadRecentEvents(false), 20000);
  requestAnimationFrame(renderLoop);
  connect();
  refreshStatus();
  loadRecentEvents(true);
}
