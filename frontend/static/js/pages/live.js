/* Live view: timestamped WebSocket A/V, motion status and quick actions. */

const SYNC_DELAY = 0.14;
const MAX_FRAME_QUEUE = 8;

function byId(id) {
  return document.getElementById(id);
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

export async function init(ctx) {
  const content = byId("pageContent");
  const isAdmin = ctx.user.role === "admin";
  content.innerHTML = `
    <section class="page-head">
      <div>
        <h2>Live view</h2>
        <p>Real-time video and synchronized audio from <strong id="pageCameraName">the camera</strong>.</p>
      </div>
      <div class="head-actions">
        <button class="btn btn-ghost" type="button" id="pageSnapshotBtn"><i class="bi bi-camera me-2"></i>Snapshot</button>
        <a class="btn btn-ghost" href="/recordings"><i class="bi bi-camera-replay me-2"></i>Recordings</a>
        <a class="btn btn-primary" href="/events"><i class="bi bi-activity me-2"></i>Motion events</a>
      </div>
    </section>

    <div class="live-layout">
      <div class="live-main">
        <div class="video-card">
          <div class="video-stage" id="videoStage">
            <canvas id="videoCanvas" width="1280" height="720" aria-label="Live camera video"></canvas>
            <div class="video-idle" id="videoIdle">
              <div class="idle-icon"><i class="bi bi-camera-video"></i></div>
              <h3>Connecting to the camera</h3>
              <p id="videoIdleText">The live stream will appear here as soon as the camera produces frames.</p>
            </div>
            <div class="video-top">
              <span class="badge-soft muted" id="liveBadge"><span class="status-dot status-dot-muted"></span>Connecting</span>
              <span class="badge-soft muted" id="videoCameraBadge">Camera</span>
              <span class="badge-soft muted" id="videoRecBadge"><span class="status-dot status-dot-muted"></span>Idle</span>
              <div class="video-top-spacer"></div>
              <span class="badge-soft muted" id="videoClock">--:--:--</span>
            </div>
            <div class="video-controls">
              <button class="video-btn" type="button" id="audioBtn" aria-pressed="false" title="Enable live audio">
                <i class="bi bi-volume-mute"></i><span class="label">Audio off</span>
              </button>
              <button class="video-btn" type="button" id="qualityBtn" title="Switch between high and low bandwidth">
                <i class="bi bi-badge-hd"></i><span class="label" id="qualityLabel">HD</span>
              </button>
              <button class="video-btn" type="button" id="snapshotBtn" title="Save a snapshot">
                <i class="bi bi-camera"></i><span class="label">Snapshot</span>
              </button>
              <span class="spacer"></span>
              <button class="video-btn" type="button" id="fullscreenBtn" title="Toggle full screen">
                <i class="bi bi-arrows-fullscreen"></i><span class="label">Full screen</span>
              </button>
            </div>
          </div>
          <div class="live-statusbar">
            <span><strong id="statFps">0</strong> fps</span>
            <span class="divider"></span>
            <span>Latency <strong id="statLatency">—</strong></span>
            <span class="divider"></span>
            <span>Bitrate <strong id="statBitrate">—</strong></span>
            <span class="divider"></span>
            <span>Viewers <strong id="statViewers">—</strong></span>
            <span class="ms-auto" id="statResolution">—</span>
          </div>
        </div>

        <div class="panel mt-3">
          <div class="section-head">
            <div>
              <h2>Recent motion</h2>
              <p>Latest activity captured by the motion detector.</p>
            </div>
            <a class="btn btn-ghost btn-sm" href="/events">View all</a>
          </div>
          <div class="event-feed" id="recentEvents">
            <div class="feed-placeholder">Loading recent events…</div>
          </div>
        </div>
      </div>

      <aside class="live-side">
        <div class="panel side-panel">
          <div class="side-panel-title"><span>Camera status</span><span class="badge-soft muted" id="cameraStateBadge">Unknown</span></div>
          <div class="status-list">
            <div class="status-row">
              <div class="icon" id="cameraIcon"><i class="bi bi-camera-video"></i></div>
              <div class="text"><div class="label">Camera</div><div class="value" id="cameraName">—</div></div>
            </div>
            <div class="status-row">
              <div class="icon" id="resolutionIcon"><i class="bi bi-aspect-ratio"></i></div>
              <div class="text"><div class="label">Resolution</div><div class="value" id="cameraResolution">—</div></div>
              <span class="badge-soft muted" id="cameraFps">— fps</span>
            </div>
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

        <div class="panel side-panel">
          <div class="side-panel-title"><span>Motion detection</span><span class="badge-soft muted" id="motionBadge">—</span></div>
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
            <div class="status-row">
              <div class="icon"><i class="bi bi-clock-history"></i></div>
              <div class="text"><div class="label">Last frame</div><div class="value" id="lastFrameAge">—</div></div>
            </div>
          </div>
        </div>

        <div class="panel side-panel">
          <div class="side-panel-title"><span>Quick actions</span></div>
          <div class="quick-grid">
            <button class="quick-btn" type="button" id="quickSnapshot"><i class="bi bi-camera"></i>Snapshot</button>
            <button class="quick-btn" type="button" id="quickFullscreen"><i class="bi bi-arrows-fullscreen"></i>Full screen</button>
            <a class="quick-btn" href="/recordings"><i class="bi bi-camera-replay"></i>Recordings</a>
            <a class="quick-btn" href="/events"><i class="bi bi-activity"></i>Events</a>
            <a class="quick-btn" href="/settings"><i class="bi bi-sliders"></i>Settings</a>
            <button class="quick-btn" type="button" id="restartCamera" ${isAdmin ? "" : "hidden"}>
              <i class="bi bi-arrow-repeat"></i>Restart camera
            </button>
          </div>
        </div>
      </aside>
    </div>`;

  const canvas = byId("videoCanvas");
  const drawing = canvas.getContext("2d", { alpha: false });
  const stage = byId("videoStage");
  const idle = byId("videoIdle");
  const idleText = byId("videoIdleText");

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
  const renderQueue = [];
  let decodeCount = 0;
  let dropped = 0;
  let drawn = 0;
  let drawnWindowStart = performance.now();
  let receivedBytes = 0;
  let bytesWindowStart = performance.now();
  let lastDrawnAt = 0;
  let currentResolution = "";
  let audioAvailable = false;
  let motionActive = false;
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

  function setIdle(visible, title, message) {
    if (!idle) return;
    idle.classList.toggle("hidden", !visible);
    if (visible && title) {
      const heading = idle.querySelector("h3");
      if (heading) heading.textContent = title;
    }
    if (visible && message && idleText) idleText.textContent = message;
  }

  function updateStreamBadge(state, tone) {
    setBadge(byId("liveBadge"), tone, state);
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

  function dropStaleFrames() {
    while (renderQueue.length > MAX_FRAME_QUEUE) {
      const frame = renderQueue.shift();
      closeFrame(frame.bitmap);
      dropped += 1;
    }
  }

  async function queueVideo(blob, timestamp, size) {
    if (decodeCount >= 2) {
      dropped += 1;
      return;
    }
    decodeCount += 1;
    try {
      const bitmap = await decodeFrame(blob);
      if (stopped || socket === null) {
        closeFrame(bitmap);
        return;
      }
      const performanceNow = performance.now() / 1000;
      let target = performanceNow + Math.max(0, timestamp - serverNow()) + SYNC_DELAY;
      if (target < performanceNow + 0.01) target = performanceNow + 0.01;
      if (target > performanceNow + 0.75) target = performanceNow + 0.2;
      renderQueue.push({ bitmap, target, size });
      dropStaleFrames();
    } catch (error) {
      dropped += 1;
    } finally {
      decodeCount -= 1;
    }
  }

  function drawQueued() {
    const now = performance.now() / 1000;
    let chosen = null;
    while (renderQueue.length && renderQueue[0].target <= now + 0.004) {
      if (chosen) closeFrame(chosen.bitmap);
      chosen = renderQueue.shift();
    }
    if (!chosen) return;
    const bitmap = chosen.bitmap;
    const width = bitmap.width || bitmap.naturalWidth || canvas.width;
    const height = bitmap.height || bitmap.naturalHeight || canvas.height;
    if (canvas.width !== width || canvas.height !== height) {
      canvas.width = width;
      canvas.height = height;
    }
    drawing.drawImage(bitmap, 0, 0, width, height);
    closeFrame(bitmap);
    drawn += 1;
    receivedBytes += chosen.size;
    lastDrawnAt = performance.now();
    const resolution = `${width} × ${height}`;
    if (resolution !== currentResolution) {
      currentResolution = resolution;
      const label = byId("statResolution");
      if (label) label.textContent = resolution;
      const cameraLabel = byId("cameraResolution");
      if (cameraLabel) cameraLabel.textContent = resolution;
    }
    setIdle(false);
    updateStreamBadge("Live", "ok");
  }

  function renderLoop() {
    if (stopped) return;
    if (!document.hidden) drawQueued();
    requestAnimationFrame(renderLoop);
  }

  function updateStreamStats() {
    const now = performance.now();
    const seconds = Math.max(1, (now - drawnWindowStart) / 1000);
    if (seconds >= 1) {
      const fps = drawn / seconds;
      byId("statFps").textContent = fps.toFixed(1).replace(/\.0$/, "");
      const bitrate = (receivedBytes * 8) / seconds / 1000;
      byId("statBitrate").textContent = bitrate >= 1000 ? `${(bitrate / 1000).toFixed(1)} Mbps` : `${Math.round(bitrate)} kbps`;
      drawn = 0;
      receivedBytes = 0;
      drawnWindowStart = now;
      bytesWindowStart = now;
    }
    const latency = byId("statLatency");
    if (latency) latency.textContent = latencyMs === null ? "—" : `${Math.round(latencyMs)} ms`;
    const lastFrame = byId("lastFrameAge");
    if (lastFrame) {
      if (!lastDrawnAt) lastFrame.textContent = "—";
      else {
        const age = (now - lastDrawnAt) / 1000;
        lastFrame.textContent = age < 1.5 ? `${age.toFixed(1)}s ago` : `${Math.round(age)}s ago`;
      }
    }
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
    if (kind === "V" && data.byteLength > 17) {
      const timestamp = view.getFloat64(1, false);
      const jpeg = new Blob([data.slice(17)], { type: "image/jpeg" });
      queueVideo(jpeg, timestamp, data.byteLength - 17);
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
      const camera = payload.camera || {};
      const name = camera.name || "Camera";
      byId("pageCameraName").textContent = name;
      byId("cameraName").textContent = name;
      byId("videoCameraBadge").textContent = camera.simulated ? `${name} · simulator` : name;
      if (camera.width && camera.height) {
        currentResolution = `${camera.width} × ${camera.height}`;
        const resolution = byId("cameraResolution");
        const statResolution = byId("statResolution");
        if (resolution) resolution.textContent = currentResolution;
        if (statResolution) statResolution.textContent = currentResolution;
      }
      if (camera.fps) byId("cameraFps").textContent = `${camera.fps} fps`;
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
      const viewers = byId("statViewers");
      if (viewers) viewers.textContent = "—";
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
    ctx.toast(profile === "hi" ? "High quality stream selected." : "Low bandwidth stream selected.", "info");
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
    updateStreamBadge("Connecting", "muted");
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
      closeAllQueued();
      updateStreamBadge("Offline", "danger");
      setIdle(true, "Stream disconnected", "Attempting to reconnect to the camera stream…");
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

  function closeAllQueued() {
    while (renderQueue.length) closeFrame(renderQueue.pop().bitmap);
  }

  async function saveSnapshot(button) {
    if (button) ctx.setBusy(button, true, "Saving…");
    try {
      const response = await fetch("/api/stream/snapshot.jpg?quality=92", { credentials: "same-origin" });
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
      anchor.download = `laptop-cctv-${stamp}.jpg`;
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

  async function toggleFullscreen() {
    try {
      if (document.fullscreenElement) {
        await document.exitFullscreen();
      } else {
        await stage.requestFullscreen();
      }
    } catch (error) {
      ctx.toast("Full screen is not available in this browser.", "warning");
    }
  }

  async function restartCamera(button) {
    const confirmed = await ctx.confirmDialog({
      title: "Restart the camera?",
      message: "The capture device will be reopened. Live view and recording pause for a few seconds.",
      confirmText: "Restart",
    });
    if (!confirmed) return;
    if (button) ctx.setBusy(button, true, "Restarting…");
    try {
      await ctx.api("/api/camera/restart", { method: "POST" });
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
    setStatusIcon(byId("cameraIcon"), motionActive ? "warn" : "");
    motionActive = active;
    if (active) updateStreamBadge("Motion", "warning");
    else updateStreamBadge("Live", "ok");
  }

  async function refreshStatus() {
    try {
      const status = await ctx.api("/api/status");
      const camera = status.camera || {};
      const audio = status.audio || {};
      const recording = status.recording || {};
      const hub = status.hub || {};
      byId("pageCameraName").textContent = camera.name || "Camera";
      byId("cameraName").textContent = `${camera.name || "Camera"}${camera.simulated ? " (simulator)" : ""}`;
      byId("cameraFps").textContent = `${camera.fps ?? 0} fps`;
      byId("cameraResolution").textContent = camera.width && camera.height ? `${camera.width} × ${camera.height}` : "—";
      setBadge(byId("cameraStateBadge"), camera.online ? "ok" : "danger", camera.online ? "Online" : "Offline");
      setStatusIcon(byId("cameraIcon"), camera.online ? "ok" : "danger");
      if (!camera.online) {
        setIdle(true, camera.error ? "Camera unavailable" : "No camera signal", camera.error || "The camera is offline. Check the device and restart the camera from Settings.");
        updateStreamBadge("Offline", "danger");
      } else {
        setIdle(false);
      }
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
      if (recording.active) {
        const mode = String(recording.mode || "").toLowerCase();
        byId("recordingState").textContent = mode === "continuous" ? "Continuous" : "Motion segment";
        setBadge(byId("recordingBadge"), "danger", "Recording");
        setStatusIcon(byId("recordingIcon"), "danger");
        byId("videoRecBadge").className = "badge-soft danger recording-blink";
        byId("videoRecBadge").innerHTML = `<span class="status-dot status-dot-danger"></span>Rec ${ctx.esc(ctx.formatDuration(recording.duration_s || 0))}`;
      } else {
        byId("recordingState").textContent = recording.mode === "off" ? "Disabled" : "Standby";
        setBadge(byId("recordingBadge"), "muted", recording.mode === "off" ? "Off" : "Idle");
        setStatusIcon(byId("recordingIcon"), "");
        byId("videoRecBadge").className = "badge-soft muted";
        byId("videoRecBadge").innerHTML = `<span class="status-dot status-dot-muted"></span>${recording.mode === "off" ? "Recording off" : "Standby"}`;
      }
      byId("recordingEncoder").textContent = recording.encoder || "—";
      byId("statViewers").textContent = String(hub.viewers ?? 0);
      updateMotion(camera.motion || {});
      if (camera.last_frame_age_s === null || camera.last_frame_age_s === undefined) {
        byId("lastFrameAge").textContent = "—";
      } else {
        byId("lastFrameAge").textContent = `${Number(camera.last_frame_age_s).toFixed(1)}s`;
      }
    } catch (error) {
      setConnection("danger", "Status unavailable", error.message);
    }
  }

  function clock() {
    const label = byId("videoClock");
    if (label) {
      label.textContent = new Intl.DateTimeFormat(undefined, {
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit",
      }).format(new Date());
    }
  }

  byId("audioBtn").addEventListener("click", toggleAudio);
  byId("qualityBtn").addEventListener("click", toggleQuality);
  byId("snapshotBtn").addEventListener("click", (event) => saveSnapshot(event.currentTarget));
  byId("pageSnapshotBtn").addEventListener("click", (event) => saveSnapshot(event.currentTarget));
  byId("quickSnapshot").addEventListener("click", (event) => saveSnapshot(event.currentTarget));
  byId("fullscreenBtn").addEventListener("click", toggleFullscreen);
  byId("quickFullscreen").addEventListener("click", toggleFullscreen);
  byId("restartCamera").addEventListener("click", (event) => restartCamera(event.currentTarget));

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
    closeAllQueued();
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
  setInterval(updateStreamStats, 1000);
  setInterval(refreshStatus, 5000);
  setInterval(() => loadRecentEvents(false), 20000);
  requestAnimationFrame(renderLoop);
  connect();
  refreshStatus();
  loadRecentEvents(true);
}
