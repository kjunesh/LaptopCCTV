/* Administrator settings: camera, audio, recording, motion, security, alerts, DDNS, server. */

function byId(id) {
  return document.getElementById(id);
}

const EXTRA_CAMERA_IDS = ["camera3", "camera4"];
const RECORDING_TIMER_IDS = {
  start: "recording_timer_start",
  end: "recording_timer_end",
};

function browserTimezone() {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  } catch (_) {
    return "UTC";
  }
}

function timeToCron(value) {
  const parts = String(value || "00:00").split(":");
  const hour = Math.max(0, Math.min(23, Number(parts[0]) || 0));
  const minute = Math.max(0, Math.min(59, Number(parts[1]) || 0));
  return `${minute} ${hour} * * *`;
}

function cronToTime(expression) {
  const parts = String(expression || "").trim().split(/\s+/);
  if (parts.length < 2) return "";
  const hour = Math.max(0, Math.min(23, Number(parts[1]) || 0));
  const minute = Math.max(0, Math.min(59, Number(parts[0]) || 0));
  return `${String(hour).padStart(2, "0")}:${String(minute).padStart(2, "0")}`;
}

function pathId(path) {
  return `set_${path.replace(/[^a-zA-Z0-9]/g, "_")}`;
}

function getPath(object, path) {
  return path.split(".").reduce((current, part) => (current && typeof current === "object" ? current[part] : undefined), object);
}

function setPath(object, path, value) {
  const parts = path.split(".");
  let current = object;
  for (const part of parts.slice(0, -1)) {
    if (!current[part] || typeof current[part] !== "object") current[part] = {};
    current = current[part];
  }
  current[parts[parts.length - 1]] = value;
}

function numField(path, label, min, max, step, help = "", type = "int", col = "col-sm-6 col-xl-4") {
  const id = pathId(path);
  return `<div class="${col}">
    <label class="form-label" for="${id}">${label}</label>
    <input class="form-control" id="${id}" type="number" data-setting="${path}" data-type="${type}" min="${min}" max="${max}" step="${step}">
    ${help ? `<div class="form-text">${help}</div>` : ""}
  </div>`;
}

function textField(path, label, help = "", placeholder = "", col = "col-sm-6 col-xl-4", type = "text") {
  const id = pathId(path);
  return `<div class="${col}">
    <label class="form-label" for="${id}">${label}</label>
    <input class="form-control" id="${id}" type="${type}" data-setting="${path}" data-type="str" placeholder="${placeholder}" autocomplete="off" spellcheck="false">
    ${help ? `<div class="form-text">${help}</div>` : ""}
  </div>`;
}

function selectField(path, label, options, help = "", col = "col-sm-6 col-xl-4") {
  const id = pathId(path);
  return `<div class="${col}">
    <label class="form-label" for="${id}">${label}</label>
    <select class="form-select" id="${id}" data-setting="${path}" data-type="str">
      ${options.map((option) => `<option value="${option.value}">${option.label}</option>`).join("")}
    </select>
    ${help ? `<div class="form-text">${help}</div>` : ""}
  </div>`;
}

function checkField(path, label, help = "", col = "col-sm-6 col-xl-4") {
  const id = pathId(path);
  return `<div class="${col}">
    <div class="form-check form-switch mt-4 pt-1">
      <input class="form-check-input" id="${id}" type="checkbox" role="switch" data-setting="${path}" data-type="bool">
      <label class="form-check-label" for="${id}">${label}</label>
    </div>
    ${help ? `<div class="form-text">${help}</div>` : ""}
  </div>`;
}

function rangeField(path, label, min, max, step, help = "", col = "col-sm-6 col-xl-4") {
  const id = pathId(path);
  return `<div class="${col}">
    <label class="form-label" for="${id}">${label}</label>
    <div class="d-flex align-items-center gap-2">
      <input class="form-range flex-grow-1" id="${id}" type="range" data-setting="${path}" data-type="int" min="${min}" max="${max}" step="${step}">
      <span class="range-value" id="${id}_value">—</span>
    </div>
    ${help ? `<div class="form-text">${help}</div>` : ""}
  </div>`;
}

function extraCameraSection(camId, label) {
  const p = `cameras.${camId}`;
  return `<hr class="hr-soft my-3">
    <div class="section-head">
      <div><h3>${label}</h3><p>Optional camera. Like the primary, it records, raises motion events and appears in Live view.</p></div>
      <button class="btn btn-ghost btn-sm" type="button" data-restart-camera="${camId}"><i class="bi bi-arrow-repeat me-2"></i>Restart ${label.toLowerCase()}</button>
    </div>
    <div class="row g-3">
      <input type="hidden" data-setting="${p}.type" data-type="str">
      ${checkField(`${p}.enabled`, `Enable ${label.toLowerCase()}`, "Starts this camera for live view, recording and motion detection.", "col-sm-6 col-xl-3")}
      ${textField(`${p}.name`, "Camera name", "Shown in Live view, recordings and alerts.", label)}
      ${textField(`${p}.source`, "Video source", "A different device index from the other cameras, an RTSP/HTTP URL, or simulator.", "2")}
      ${selectField(`${p}.backend`, "Capture backend", [
        { value: "auto", label: "Auto (recommended)" },
        { value: "dshow", label: "DirectShow" },
        { value: "msmf", label: "Media Foundation" },
      ], "DirectShow is often the most compatible with USB webcams.")}
      ${numField(`${p}.width`, "Width", 320, 3840, 2, "Pixels; rounded down to an even number.")}
      ${numField(`${p}.height`, "Height", 240, 2160, 2, "Pixels; rounded down to an even number.")}
      ${numField(`${p}.fps`, "Camera FPS", 1, 60, 1, "Keep every camera within the laptop's USB and CPU budget.")}
      ${textField(`${p}.fourcc`, "Pixel format (fourcc)", "MJPG is recommended for high resolutions.", "MJPG")}
      ${numField(`${p}.stream_fps`, "Live stream FPS", 1, 30, 1)}
      ${numField(`${p}.jpeg_quality`, "Live JPEG quality", 40, 95, 1)}
      ${numField(`${p}.low_stream_width`, "Low-bandwidth width", 320, 1280, 2)}
      ${numField(`${p}.low_stream_fps`, "Low-bandwidth FPS", 1, 15, 1)}
      ${numField(`${p}.low_stream_quality`, "Low-bandwidth quality", 30, 90, 1)}
      ${numField(`${p}.snapshot_quality`, "Snapshot quality", 50, 95, 1)}
      ${numField(`${p}.brightness`, "Brightness", 50, 200, 1, "100 is normal.")}
      <div class="col-12"><hr class="hr-soft my-2"></div>
      <div class="col-12"><h4 class="h6 mb-1"><i class="bi bi-moon-stars me-2"></i>Low-light boost</h4></div>
      ${checkField(`${p}.night_vision_enabled`, "Enable low-light boost", "Fades in automatically when this scene is dim.", "col-sm-6 col-xl-4")}
      ${selectField(`${p}.night_vision_mode`, "Night look", [
        { value: "auto", label: "Auto colour" },
        { value: "mono", label: "Black & white" },
        { value: "green", label: "Green night vision" },
      ], "", "col-sm-6 col-xl-4")}
      ${rangeField(`${p}.night_vision_strength`, "Enhancement strength", 0, 100, 5, "", "col-sm-6 col-xl-4")}
      ${numField(`${p}.night_vision_threshold`, "Activate below brightness", 0, 120, 1, "Average scene brightness from 0 to 255.", "int", "col-sm-6 col-xl-4")}
    </div>
    <div class="readonly-grid" id="cameraStatusGrid_${camId}"></div>
    <div id="cameraStatusError_${camId}"></div>`;
}

function secretField(path, label, help = "") {
  const id = pathId(path);
  return `<div class="col-md-6">
    <label class="form-label" for="${id}">${label}</label>
    <div class="secret-row">
      <input class="form-control" id="${id}" type="password" data-setting="${path}" data-secret="1" autocomplete="new-password" spellcheck="false" placeholder="Not configured">
      <button class="btn btn-ghost btn-sm clear-secret" type="button" data-secret-clear="${path}">Clear</button>
    </div>
    <div class="form-text"><span class="badge-soft muted" data-secret-badge="${path}">Not configured</span> ${help}</div>
  </div>`;
}

function textareaField(path, label, help = "", rows = 4, col = "col-12") {
  const id = pathId(path);
  return `<div class="${col}">
    <label class="form-label" for="${id}">${label}</label>
    <textarea class="form-control" id="${id}" rows="${rows}" data-setting="${path}" data-type="list" spellcheck="false"></textarea>
    ${help ? `<div class="form-text">${help}</div>` : ""}
  </div>`;
}

function readonlyItem(label, value) {
  return `<div class="readonly-item"><div class="label">${label}</div><div class="value">${value}</div></div>`;
}

export async function init(ctx) {
  const content = byId("pageContent");
  let mask = "********";
  let secretStatus = {};
  let loading = true;
  let dirty = false;
  let ffmpegPath = "";
  let currentSettings = {};
  let currentCameraStatuses = [];

  content.innerHTML = `
    <section class="page-head">
      <div>
        <h2>Settings</h2>
        <p>Changes are validated and applied to the camera, recorder and services immediately.</p>
      </div>
      <div class="head-actions">
        <a class="btn btn-ghost" href="/system"><i class="bi bi-cpu me-2"></i>System information</a>
      </div>
    </section>

    <form id="settingsForm" novalidate>
      <div class="settings-layout">
        <nav class="settings-nav panel" aria-label="Settings sections">
          <button type="button" data-section="camera"><i class="bi bi-camera-video"></i>Camera</button>
          <button type="button" data-section="audio"><i class="bi bi-mic"></i>Audio</button>
          <button type="button" data-section="recording"><i class="bi bi-record-circle"></i>Recording</button>
          <button type="button" data-section="motion"><i class="bi bi-radar"></i>Motion</button>
          <button type="button" data-section="security"><i class="bi bi-shield-lock"></i>Security</button>
          <button type="button" data-section="alerts"><i class="bi bi-bell"></i>Alerts</button>
          <button type="button" data-section="ddns"><i class="bi bi-globe2"></i>Dynamic DNS</button>
          <button type="button" data-section="server"><i class="bi bi-hdd-network"></i>Server &amp; HTTPS</button>
        </nav>

        <div class="settings-content">
          <div class="settings-card settings-section" data-section="camera">
            <div class="settings-card-head">
              <h3><i class="bi bi-camera-video me-2"></i>Camera</h3>
              <p>Capture device, resolution and stream quality. Changes reopen the camera automatically.</p>
            </div>
            <div class="camera-discovery mb-3">
              <div class="d-flex flex-wrap align-items-center gap-2">
                <button class="btn btn-ghost btn-sm" type="button" id="cameraDetectBtn"><i class="bi bi-search me-2"></i>Detect cameras</button>
                <span class="small text-muted-soft" id="cameraDetectStatus">Find the source numbers for built-in and USB cameras.</span>
              </div>
              <div class="camera-device-list mt-2" id="cameraDeviceList"></div>
            </div>
            <div class="camera-discovery mb-3">
              <div class="d-flex flex-wrap align-items-center gap-2">
                <button class="btn btn-ghost btn-sm" type="button" id="onvifDetectBtn"><i class="bi bi-broadcast me-2"></i>Detect ONVIF</button>
                <input class="form-control form-control-sm" id="onvifUser" type="text" placeholder="ONVIF username" autocomplete="off" style="max-width:180px">
                <input class="form-control form-control-sm" id="onvifPass" type="password" placeholder="ONVIF password" autocomplete="off" style="max-width:180px">
                <span class="small text-muted-soft" id="onvifStatus">Find network cameras and their RTSP streams.</span>
              </div>
              <div class="camera-device-list mt-2" id="onvifDeviceList"></div>
            </div>
            <input type="hidden" data-setting="camera.type" data-type="str">
            <input type="hidden" data-setting="secondary_camera.type" data-type="str">
            <div class="row g-3">
              ${textField("camera.name", "Camera name", "Shown in the dashboard, recordings and alerts.", "Front Door")}
              ${textField("camera.source", "Video source", "0 = default webcam, 1+ = USB cameras, an RTSP/HTTP URL, or simulator.", "0")}
              ${selectField("camera.backend", "Capture backend", [
                { value: "auto", label: "Auto (recommended)" },
                { value: "dshow", label: "DirectShow" },
                { value: "msmf", label: "Media Foundation" },
                { value: "any", label: "Any" },
              ], "DirectShow is often the most compatible with USB webcams.")}
              ${checkField("camera.auto_fallback", "Auto-detect another camera", "If this source is missing, use the next detected built-in or USB camera.", "col-sm-6 col-xl-4")}
              <div class="col-sm-6 col-xl-4">
                <label class="form-label" for="cameraPreset">Resolution preset</label>
                <select class="form-select" id="cameraPreset"></select>
                <div class="form-text">Choose a preset or enter a custom width and height.</div>
              </div>
              ${numField("camera.width", "Width", 320, 3840, 2, "Pixels; rounded down to an even number.")}
              ${numField("camera.height", "Height", 240, 2160, 2, "Pixels; rounded down to an even number.")}
              ${numField("camera.fps", "Camera FPS", 1, 60, 1, "The webcam's capture rate.")}
              ${textField("camera.fourcc", "Pixel format (fourcc)", "MJPG is recommended for high resolutions. Leave empty to use the driver default.", "MJPG")}
              ${numField("camera.stream_fps", "Live stream FPS", 1, 30, 1, "Frames sent to live viewers.")}
              ${numField("camera.jpeg_quality", "Live JPEG quality", 40, 95, 1, "Higher quality uses more bandwidth.")}
              ${numField("camera.low_stream_width", "Low-bandwidth width", 320, 1280, 2, "Width for phone / slow-network viewers.")}
              ${numField("camera.low_stream_fps", "Low-bandwidth FPS", 1, 15, 1)}
              ${numField("camera.low_stream_quality", "Low-bandwidth quality", 30, 90, 1)}
              ${numField("camera.snapshot_quality", "Snapshot quality", 50, 95, 1, "JPEG quality for snapshots and thumbnails.")}
              ${numField("camera.brightness", "Brightness", 50, 200, 1, "100 is normal. Higher values brighten the live view, snapshots and recordings.")}
              <div class="col-12"><hr class="hr-soft my-2"></div>
              <div class="col-12">
                <h4 class="h6 mb-1"><i class="bi bi-moon-stars me-2"></i>Low-light / night vision</h4>
                <p class="small text-muted-soft mb-0">Adaptive enhancement for dim scenes. It lifts the light the sensor captured; it cannot create light in total darkness.</p>
              </div>
              ${checkField("camera.night_vision_enabled", "Enable low-light boost", "Fades in automatically when the scene is darker than the threshold.", "col-sm-6 col-xl-4")}
              ${selectField("camera.night_vision_mode", "Night look", [
                { value: "auto", label: "Auto colour" },
                { value: "mono", label: "Black & white" },
                { value: "green", label: "Green night vision" },
              ], "Mono and green hide colour noise in very dim light.", "col-sm-6 col-xl-4")}
              ${rangeField("camera.night_vision_strength", "Enhancement strength", 0, 100, 5, "Higher values lift shadows more, with more visible grain.", "col-sm-6 col-xl-4")}
              ${numField("camera.night_vision_threshold", "Activate below brightness", 0, 120, 1, "Average scene brightness from 0 to 255. 50 suits a dim room.", "int", "col-sm-6 col-xl-4")}
              <div class="col-12">
                <div class="hint-box"><i class="bi bi-lightbulb"></i><span>Logitech C920 has a permanent IR-cut filter, so an IR illuminator will not help it. Use a visible-light lamp, lower the camera FPS to allow a longer exposure, or use an IR-capable camera with an IR light for true night vision.</span></div>
              </div>
            </div>

            <hr class="hr-soft my-3">
            <div class="settings-card-head">
              <h3><i class="bi bi-camera-video-fill me-2"></i>Secondary camera</h3>
              <p>Optional second feed shown beside the primary camera in Live view. Recording, motion events, alerts and audio stay on the primary camera.</p>
            </div>
            <div class="row g-3">
              ${checkField("secondary_camera.enabled", "Enable secondary camera", "Starts a second capture device for live view.", "col-sm-6 col-xl-3")}
              ${textField("secondary_camera.name", "Camera name", "Shown on the secondary live tile.", "Laptop Webcam")}
              ${textField("secondary_camera.source", "Video source", "Use a different device index from the primary camera (for example 0 or 2).", "1")}
              ${selectField("secondary_camera.backend", "Capture backend", [
                { value: "auto", label: "Auto (recommended)" },
                { value: "dshow", label: "DirectShow" },
                { value: "msmf", label: "Media Foundation" },
                { value: "any", label: "Any" },
              ], "DirectShow is often the most compatible with USB webcams.")}
              ${checkField("secondary_camera.auto_fallback", "Auto-detect another camera", "If this source is missing, use the next detected camera that is not already in use.", "col-sm-6 col-xl-4")}
              <div class="col-sm-6 col-xl-4">
                <label class="form-label" for="secondaryCameraPreset">Resolution preset</label>
                <select class="form-select" id="secondaryCameraPreset"></select>
                <div class="form-text">Choose a preset or enter a custom width and height.</div>
              </div>
              ${numField("secondary_camera.width", "Width", 320, 3840, 2, "Pixels; rounded down to an even number.")}
              ${numField("secondary_camera.height", "Height", 240, 2160, 2, "Pixels; rounded down to an even number.")}
              ${numField("secondary_camera.fps", "Camera FPS", 1, 60, 1, "Keep both cameras within the laptop's USB and CPU budget.")}
              ${textField("secondary_camera.fourcc", "Pixel format (fourcc)", "MJPG is recommended for high resolutions. Leave empty to use the driver default.", "MJPG")}
              ${numField("secondary_camera.stream_fps", "Live stream FPS", 1, 30, 1, "Frames sent to live viewers.")}
              ${numField("secondary_camera.jpeg_quality", "Live JPEG quality", 40, 95, 1, "Higher quality uses more bandwidth.")}
              ${numField("secondary_camera.low_stream_width", "Low-bandwidth width", 320, 1280, 2, "Width for phone / slow-network viewers.")}
              ${numField("secondary_camera.low_stream_fps", "Low-bandwidth FPS", 1, 15, 1)}
              ${numField("secondary_camera.low_stream_quality", "Low-bandwidth quality", 30, 90, 1)}
              ${numField("secondary_camera.snapshot_quality", "Snapshot quality", 50, 95, 1, "JPEG quality for secondary snapshots.")}
              ${numField("secondary_camera.brightness", "Brightness", 50, 200, 1, "100 is normal. Higher values brighten the secondary live view.")}
              <div class="col-12"><hr class="hr-soft my-2"></div>
              <div class="col-12">
                <h4 class="h6 mb-1"><i class="bi bi-moon-stars me-2"></i>Secondary low-light / night vision</h4>
                <p class="small text-muted-soft mb-0">Same adaptive enhancement as the primary camera. It needs some light; see the primary camera note for hardware limits.</p>
              </div>
              ${checkField("secondary_camera.night_vision_enabled", "Enable low-light boost", "Fades in automatically when the secondary scene is dim.", "col-sm-6 col-xl-4")}
              ${selectField("secondary_camera.night_vision_mode", "Night look", [
                { value: "auto", label: "Auto colour" },
                { value: "mono", label: "Black & white" },
                { value: "green", label: "Green night vision" },
              ], "Mono and green hide colour noise in very dim light.", "col-sm-6 col-xl-4")}
              ${rangeField("secondary_camera.night_vision_strength", "Enhancement strength", 0, 100, 5, "Higher values lift shadows more, with more visible grain.", "col-sm-6 col-xl-4")}
              ${numField("secondary_camera.night_vision_threshold", "Activate below brightness", 0, 120, 1, "Average scene brightness from 0 to 255. 50 suits a dim room.", "int", "col-sm-6 col-xl-4")}
            </div>
            <div class="hint-box mt-3"><i class="bi bi-info-circle"></i><span>All enabled cameras must use different sources, up to four cameras in total. A USB webcam that is open in the Windows Camera app cannot be used by the service.</span></div>

            ${EXTRA_CAMERA_IDS.map((id, index) => extraCameraSection(id, `Camera ${index + 3}`)).join("")}

            <hr class="hr-soft my-3">
            <div class="section-head">
              <div><h3>Primary pipeline status</h3><p>Live state of the recording camera and video encoder.</p></div>
              <button class="btn btn-ghost btn-sm" type="button" id="settingsRestartCamera"><i class="bi bi-arrow-repeat me-2"></i>Restart primary</button>
            </div>
            <div class="readonly-grid" id="cameraStatusGrid"></div>
            <div id="cameraStatusError"></div>
            <div class="section-head mt-3">
              <div><h3>Secondary pipeline status</h3><p>Live state of the second capture device.</p></div>
              <button class="btn btn-ghost btn-sm" type="button" id="settingsRestartSecondaryCamera"><i class="bi bi-arrow-repeat me-2"></i>Restart secondary</button>
            </div>
            <div class="readonly-grid" id="secondaryCameraStatusGrid"></div>
            <div id="secondaryCameraStatusError"></div>
          </div>

          <div class="settings-card settings-section" data-section="audio">
            <div class="settings-card-head">
              <h3><i class="bi bi-mic me-2"></i>Audio</h3>
              <p>Microphone capture for live listening and synchronized recordings.</p>
            </div>
            <div class="row g-3">
              ${checkField("audio.enabled", "Enable microphone", "Turns on audio capture for live view and recordings.", "col-sm-6 col-xl-3")}
              ${checkField("audio.live_enabled", "Live audio for viewers", "Allow signed-in viewers to listen to the camera.", "col-sm-6 col-xl-3")}
              ${checkField("audio.record", "Record audio", "Mux microphone audio into recordings (AAC).", "col-sm-6 col-xl-3")}
              <div class="col-sm-6 col-xl-3">
                <label class="form-label" for="set_audio_device">Input device</label>
                <select class="form-select" id="set_audio_device" data-setting="audio.device" data-type="str">
                  <option value="">Default input device</option>
                </select>
                <div class="form-text">Detected Windows recording devices.</div>
              </div>
              ${numField("audio.gain_db", "Software gain (dB)", -20, 20, 0.5, "Positive values amplify quiet microphones.", "float")}
              ${numField("audio.high_pass_hz", "Low-cut filter (Hz)", 0, 500, 10, "Removes fan and rumble below this frequency. 150 is a good default; 0 disables.", "int")}
              ${checkField("audio.noise_gate_enabled", "Noise gate", "Softens steady hiss between sounds instead of amplifying it.", "col-sm-6 col-xl-4")}
              ${numField("audio.noise_gate_threshold_db", "Gate threshold (dB)", -80, -10, 1, "Blocks quieter than this are attenuated. -40 is a good start.", "float")}
            </div>
            <hr class="hr-soft my-3">
            <div class="readonly-grid" id="audioStatusGrid"></div>
            <div id="audioStatusError"></div>
          </div>

          <div class="settings-card settings-section" data-section="recording">
            <div class="settings-card-head">
              <h3><i class="bi bi-record-circle me-2"></i>Recording &amp; retention</h3>
              <p>When to record, how long to keep footage and how much disk space to use.</p>
            </div>
            <div class="row g-3">
              ${selectField("recording.mode", "Recording mode", [
                { value: "motion", label: "Motion detection" },
                { value: "continuous", label: "Continuous" },
                { value: "off", label: "Off" },
              ], "Motion mode records only while activity is detected.")}
              ${numField("recording.fps", "Recording FPS", 1, 30, 1, "Lower rates save CPU and disk space.")}
              ${numField("recording.segment_minutes", "Segment length (minutes)", 1, 120, 1, "Files are split at this interval.")}
              ${numField("recording.retention_days", "Keep recordings (days)", 1, 3650, 1, "Older files are deleted automatically.")}
              ${numField("recording.event_retention_days", "Keep events (days)", 1, 3650, 1, "Older motion events and snapshots are purged.")}
              ${numField("recording.max_storage_gb", "Storage cap (GB)", 0.5, 10000, 0.5, "Oldest footage is removed when this limit is exceeded.", "float")}
              ${numField("recording.bitrate_mbps", "Average bitrate per camera (Mbps)", 0.1, 50, 0.1, "Measured H.264 bitrate used for the storage estimate below.", "float")}
              ${textField("recording.directory", "Recording subdirectory", "Relative to the data directory. Leave empty for recordings/.", "recordings")}
            </div>
            <hr class="hr-soft my-3">
            <div class="section-head">
              <div><h4 class="h6 mb-1"><i class="bi bi-clock-history me-2"></i>Continuous recording timer</h4>
                <p class="small text-muted-soft mb-0">Switch to continuous recording inside a daily window, then back to the mode you choose outside it. Applies to every enabled camera.</p></div>
            </div>
            <div class="row g-3">
              <div class="col-sm-6 col-xl-3">
                <div class="form-check form-switch mt-4 pt-1">
                  <input class="form-check-input" id="recordingScheduleEnabled" type="checkbox" role="switch">
                  <label class="form-check-label" for="recordingScheduleEnabled">Enable timer</label>
                </div>
                <div class="form-text">Turns the daily window on or off.</div>
              </div>
              <div class="col-sm-6 col-xl-3">
                <label class="form-label" for="recordingStart">Continuous from</label>
                <input class="form-control" id="recordingStart" type="time" value="18:00">
              </div>
              <div class="col-sm-6 col-xl-3">
                <label class="form-label" for="recordingEnd">Continuous until</label>
                <input class="form-control" id="recordingEnd" type="time" value="06:00">
                <div class="form-text">An end time before the start runs past midnight.</div>
              </div>
              <div class="col-sm-6 col-xl-3">
                <label class="form-label" for="recordingOutsideMode">Outside the window</label>
                <select class="form-select" id="recordingOutsideMode">
                  <option value="motion">Motion detection</option>
                  <option value="off">No video files</option>
                  <option value="continuous">Continuous</option>
                </select>
              </div>
              <div class="col-sm-6 col-xl-3">
                <label class="form-label" for="recordingTimezone">Timezone (IANA)</label>
                <input class="form-control" id="recordingTimezone" type="text" placeholder="Asia/Kolkata" spellcheck="false">
                <div class="form-text">Leave blank to use this browser's timezone.</div>
              </div>
              <div class="col-sm-6 col-xl-3 d-flex align-items-end">
                <button class="btn btn-primary" type="button" id="recordingScheduleSave"><i class="bi bi-clock me-2"></i>Save timer</button>
              </div>
              <div class="col-12"><div id="recordingScheduleStatus" class="form-text"></div></div>
            </div>
            <hr class="hr-soft my-3">
            <div class="section-head">
              <div><h4 class="h6 mb-1"><i class="bi bi-hdd me-2"></i>Storage estimate</h4>
                <p class="small text-muted-soft mb-0">Based on average bitrate, enabled cameras and the hours actually recorded.</p></div>
            </div>
            <div class="readonly-grid" id="storageEstimateGrid"></div>
            <div class="hint-box mt-3"><i class="bi bi-info-circle"></i><span>Recordings are stored under the data directory only. The installer configures a writable ProgramData location so the Windows service can record without a signed-in user.</span></div>
          </div>

          <div class="settings-card settings-section" data-section="motion">
            <div class="settings-card-head">
              <h3><i class="bi bi-radar me-2"></i>Motion detection</h3>
              <p>Tune sensitivity and event timing for your scene and lighting.</p>
            </div>
            <div class="row g-3">
              ${checkField("motion.enabled", "Enable motion detection", "Disabling this stops motion events and motion-triggered recording.", "col-sm-6 col-xl-3")}
              ${checkField("motion.save_snapshots", "Save event snapshots", "Store a JPEG for every motion event.", "col-sm-6 col-xl-3")}
              ${rangeField("motion.sensitivity", "Sensitivity", 1, 100, 1, "Higher values detect smaller brightness changes.")}
              ${numField("motion.min_area_percent", "Minimum motion area (%)", 0.05, 25, 0.05, "Percentage of the frame that must change.", "float")}
              ${numField("motion.cooldown_seconds", "Event cooldown (seconds)", 1, 300, 1, "Minimum gap between new motion events.")}
              ${numField("motion.post_roll_seconds", "Continue recording (seconds)", 1, 60, 1, "Extra footage recorded after motion stops.")}
              ${numField("motion.consecutive_frames", "Consecutive frames", 1, 10, 1, "Detections required before an event is raised.")}
            </div>
            <hr class="hr-soft my-3">
            <div class="readonly-grid" id="motionStatusGrid"></div>
          </div>

          <div class="settings-card settings-section" data-section="security">
            <div class="settings-card-head">
              <h3><i class="bi bi-shield-lock me-2"></i>Security</h3>
              <p>Access control, login throttling and session lifetime.</p>
            </div>
            <div class="row g-3">
              ${textareaField("security.ip_whitelist", "IP allow-list", "One address or CIDR per line. Leave empty to allow any address. Loopback is always allowed.", 4)}
              ${numField("security.login_max_attempts", "Failed logins before lockout", 1, 100, 1, "Per client IP within the window below.")}
              ${numField("security.login_window_minutes", "Lockout window (minutes)", 1, 1440, 1)}
              ${numField("security.session_hours", "Session lifetime (hours)", 1, 168, 1, "Sessions also expire after 7 days maximum.")}
            </div>
            <div class="hint-box warning mt-3"><i class="bi bi-exclamation-triangle"></i><span>If you enable an allow-list, add your current network first. Requests from loopback (the laptop itself) are always allowed so you cannot lock yourself out locally.</span></div>
          </div>

          <div class="settings-card settings-section" data-section="alerts">
            <div class="settings-card-head">
              <h3><i class="bi bi-bell me-2"></i>Motion alerts</h3>
              <p>Send alerts through your WhatsApp webhook, Telegram or email. Email supports provider presets, app passwords and clear error diagnostics.</p>
            </div>
            <div class="row g-3">
              ${checkField("alerts.telegram_enabled", "Telegram alerts", "Requires a bot token and chat ID from @BotFather.", "col-sm-6 col-xl-3")}
              ${checkField("alerts.email_enabled", "Email alerts", "Send through your SMTP provider.", "col-sm-6 col-xl-3")}
              ${checkField("alerts.whatsapp_enabled", "WhatsApp webhook", "POST the motion event to your own flow (n8n, Home Assistant, make.com) which sends it to WhatsApp.", "col-sm-6 col-xl-3")}
              ${checkField("alerts.attach_snapshot", "Attach snapshot", "Include the motion JPEG with alerts and webhooks.", "col-sm-6 col-xl-3")}
              ${numField("alerts.cooldown_seconds", "Alert cooldown (seconds)", 30, 86400, 1, "Minimum gap between alerts.")}
              ${secretField("alerts.telegram_token", "Telegram bot token", "Stored encrypted at rest only as a secret value; masked in this UI.")}
              ${textField("alerts.telegram_chat_id", "Telegram chat ID", "Your numeric chat ID or @channel name.", "123456789")}
              ${textField("alerts.whatsapp_webhook_url", "WhatsApp webhook URL", "Your automation endpoint. It receives JSON with the event, dashboard link and a base64 snapshot.", "https://hooks.example.com/whatsapp", "col-12", "url")}
              ${secretField("alerts.whatsapp_webhook_secret", "Webhook signing secret", "Optional. Adds an X-Lycandrone-Signature HMAC header so your flow can verify the request.")}
              <div class="col-12"><hr class="hr-soft my-1"></div>
              ${selectField("alerts.smtp_provider", "Mail provider", [
                { value: "custom", label: "Custom SMTP" },
                { value: "gmail", label: "Gmail (app password)" },
                { value: "outlook", label: "Microsoft 365 / Outlook (OAuth2 required)" },
                { value: "yahoo", label: "Yahoo Mail (app password)" },
                { value: "zoho", label: "Zoho Mail" },
              ], "Selecting a provider fills in its SMTP host, port and security.", "col-12")}
              ${textField("alerts.smtp_host", "SMTP host", "", "smtp.example.com")}
              ${numField("alerts.smtp_port", "SMTP port", 1, 65535, 1, "587 for STARTTLS, 465 for SSL.")}
              ${selectField("alerts.smtp_security", "SMTP security", [
                { value: "starttls", label: "STARTTLS (587)" },
                { value: "ssl", label: "SSL/TLS (465)" },
                { value: "none", label: "None (not recommended)" },
              ])}
              ${textField("alerts.smtp_user", "SMTP username", "", "alerts@example.com")}
              ${secretField("alerts.smtp_password", "SMTP password / app password", "Gmail and Yahoo require an app password. Microsoft 365 retired SMTP basic auth and needs OAuth2.")}
              ${textField("alerts.smtp_from", "From address", "", "cctv@example.com", "col-sm-6 col-xl-4", "email")}
              ${textField("alerts.smtp_to", "Recipients", "Comma-separated email addresses.", "you@example.com", "col-12")}
            </div>
            <div class="d-flex flex-wrap gap-2 mt-3">
              <button class="btn btn-ghost btn-sm" type="button" data-test-alert="telegram"><i class="bi bi-send me-2"></i>Send test Telegram</button>
              <button class="btn btn-ghost btn-sm" type="button" data-test-alert="whatsapp"><i class="bi bi-whatsapp me-2"></i>Send test WhatsApp webhook</button>
              <button class="btn btn-ghost btn-sm" type="button" data-test-alert="email"><i class="bi bi-envelope me-2"></i>Send test email</button>
            </div>
          </div>

          <div class="settings-card settings-section" data-section="ddns">
            <div class="settings-card-head">
              <h3><i class="bi bi-globe2 me-2"></i>Dynamic DNS</h3>
              <p>Keep a hostname pointed at this laptop when your public IP changes.</p>
            </div>
            <div class="row g-3">
              ${checkField("ddns.enabled", "Enable Dynamic DNS", "Updates run in the background at the chosen interval.", "col-sm-6 col-xl-3")}
              ${selectField("ddns.provider", "Provider", [
                { value: "duckdns", label: "DuckDNS" },
                { value: "noip", label: "No-IP" },
                { value: "custom", label: "Custom HTTP endpoint" },
              ])}
              ${textField("ddns.domain", "Domain / hostname", "Example: mylaptop.duckdns.org", "mylaptop.duckdns.org")}
              ${numField("ddns.interval_minutes", "Update interval (minutes)", 5, 1440, 1, "Checked at least every 5 minutes.")}
              ${secretField("ddns.token", "DuckDNS token", "Required for DuckDNS.")}
              ${textField("ddns.username", "Username", "No-IP or custom endpoint (optional).")}
              ${secretField("ddns.password", "Password", "No-IP or custom endpoint (optional).")}
              ${textField("ddns.custom_url", "Custom update URL", "Must contain {ip}; {domain} is optional.", "https://dns.example.com/update?host={domain}&ip={ip}", "col-12")}
            </div>
            <div class="d-flex flex-wrap gap-2 mt-3">
              <button class="btn btn-ghost btn-sm" type="button" id="ddnsUpdateBtn"><i class="bi bi-arrow-repeat me-2"></i>Update now</button>
            </div>
            <hr class="hr-soft my-3">
            <div class="readonly-grid" id="ddnsStatusGrid"></div>
          </div>

          <div class="settings-card settings-section" data-section="server">
            <div class="settings-card-head">
              <h3><i class="bi bi-hdd-network me-2"></i>Server, HTTPS &amp; maintenance</h3>
              <p>Startup-only options live in <span class="mono">config/config.json</span>. Restart the service after editing them.</p>
            </div>
            <div class="row g-3">
              ${checkField("system.public_ip_enabled", "Discover public IP", "Used for the dashboard connection panel, DDNS and QR codes.", "col-sm-6 col-xl-3")}
              ${numField("system.public_ip_interval_minutes", "Public IP refresh (minutes)", 5, 1440, 1)}
            </div>
            <hr class="hr-soft my-3">
            <div class="section-head">
              <div><h3>Online access &amp; updates</h3><p>Internet checks and release announcements for this server.</p></div>
            </div>
            <div class="row g-3">
              ${checkField("system.update_check_enabled", "Check online for updates", "Allows the System page to check your release manifest and show new versions.", "col-sm-6 col-xl-3")}
              ${textField("system.update_manifest_url", "Release manifest URL", "HTTPS JSON manifest or GitHub releases API URL. Leave blank to turn update checks off.", "https://example.com/lycandrone-release.json", "col-12")}
            </div>
            <div class="hint-box mt-3"><i class="bi bi-globe2"></i><span>The manifest can be a small JSON file with <span class="mono">version</span>, <span class="mono">download_url</span> and <span class="mono">notes</span>, or a GitHub <span class="mono">releases/latest</span> API response. Downloads are never installed automatically; the System page links to the installer so you can run it when convenient.</span></div>
            <hr class="hr-soft my-3">
            <div class="section-head"><div><h3>Startup configuration</h3><p>Read-only here; edit the JSON file and restart the service.</p></div></div>
            <div class="readonly-grid" id="serverConfigGrid"></div>
            <div class="hint-box warning mt-3"><i class="bi bi-exclamation-triangle"></i><span>HTTPS certificates, listening address, public URL, trusted proxies and allowed hosts are startup settings. Changing them takes effect after a service restart.</span></div>
            <hr class="hr-soft my-3">
            <div class="section-head">
              <div><h3>Network</h3><p>Addresses where this dashboard can be reached.</p></div>
              <button class="btn btn-ghost btn-sm" type="button" id="networkRefreshBtn"><i class="bi bi-arrow-repeat me-2"></i>Refresh public IP</button>
            </div>
            <div class="readonly-grid" id="networkGrid"></div>
            <hr class="hr-soft my-3">
            <div class="section-head">
              <div><h3>Maintenance</h3><p>Apply retention policies immediately.</p></div>
              <button class="btn btn-danger-soft btn-sm" type="button" id="cleanupBtn"><i class="bi bi-trash3 me-2"></i>Run cleanup</button>
            </div>
            <div class="hint-box"><i class="bi bi-info-circle"></i><span>Cleanup deletes recordings and motion events older than the retention settings, and enforces the storage cap.</span></div>
          </div>
        </div>
      </div>

      <div class="settings-actions" id="settingsActions">
        <span class="dirty-indicator"><i class="bi bi-circle-fill me-1"></i>Unsaved changes</span>
        <span class="text-danger small me-auto" id="settingsError"></span>
        <button class="btn btn-ghost" type="button" id="settingsDiscard">Discard</button>
        <button class="btn btn-primary" type="submit" id="settingsSave"><i class="bi bi-check2 me-2"></i>Save changes</button>
      </div>
    </form>`;

  const form = byId("settingsForm");
  const saveButton = byId("settingsSave");
  const errorBox = byId("settingsError");

  function markDirty(value) {
    dirty = value;
    byId("settingsActions").classList.toggle("dirty", value);
    if (!value) errorBox.textContent = "";
  }

  function updateRangeValue(input) {
    const output = byId(`${input.id}_value`);
    if (output) output.textContent = input.value;
  }

  function secretInputs() {
    return Array.from(form.querySelectorAll('[data-secret="1"]'));
  }

  function updateSecretBadge(input) {
    const path = input.dataset.setting;
    const badge = form.querySelector(`[data-secret-badge="${path}"]`);
    if (!badge) return;
    const stored = input.dataset.stored === "1";
    const cleared = input.dataset.clear === "1";
    if (cleared) {
      badge.className = "badge-soft warning";
      badge.textContent = "Will be cleared";
    } else if (stored && input.value === mask) {
      badge.className = "badge-soft ok";
      badge.textContent = "Stored";
    } else if (input.value && input.value !== mask) {
      badge.className = "badge-soft info";
      badge.textContent = "New value";
    } else {
      badge.className = "badge-soft muted";
      badge.textContent = "Not configured";
    }
    const button = form.querySelector(`[data-secret-clear="${path}"]`);
    if (button) button.disabled = !stored && !input.value;
  }

  function setValues(settings) {
    form.querySelectorAll("[data-setting]").forEach((input) => {
      const path = input.dataset.setting;
      const value = getPath(settings, path);
      if (input.dataset.secret === "1") {
        const stored = Boolean(secretStatus[path]);
        input.dataset.stored = stored ? "1" : "0";
        input.dataset.clear = "0";
        input.value = stored ? mask : "";
        input.placeholder = stored ? "Stored securely — type to replace" : "Not configured";
        updateSecretBadge(input);
        return;
      }
      if (input.type === "checkbox") input.checked = Boolean(value);
      else if (input.dataset.type === "list") input.value = Array.isArray(value) ? value.join("\n") : "";
      else input.value = value ?? "";
      if (input.type === "range") updateRangeValue(input);
    });
  }

  function collect() {
    const payload = {};
    const clearSecrets = [];
    form.querySelectorAll("[data-setting]").forEach((input) => {
      if (input.dataset.secret === "1") return;
      const path = input.dataset.setting;
      let value;
      switch (input.dataset.type) {
        case "bool":
          value = input.checked;
          break;
        case "int": {
          const parsed = Number.parseInt(input.value, 10);
          value = Number.isFinite(parsed) ? parsed : 0;
          break;
        }
        case "float": {
          const parsed = Number.parseFloat(input.value);
          value = Number.isFinite(parsed) ? parsed : 0;
          break;
        }
        case "list":
          value = input.value
            .split(/\r?\n/)
            .map((line) => line.trim())
            .filter(Boolean);
          break;
        default:
          value = input.value.trim();
      }
      setPath(payload, path, value);
    });
    secretInputs().forEach((input) => {
      const path = input.dataset.setting;
      const stored = input.dataset.stored === "1";
      if (input.dataset.clear === "1") {
        setPath(payload, path, "");
        clearSecrets.push(path);
      } else if (!input.value || input.value === mask) {
        if (stored) setPath(payload, path, mask);
        else setPath(payload, path, "");
      } else {
        setPath(payload, path, input.value);
      }
    });
    if (clearSecrets.length) payload.clear_secrets = clearSecrets;
    return payload;
  }

  const knownSections = ["camera", "audio", "recording", "motion", "security", "alerts", "ddns", "server"];
  function showSection(name, updateHash = true) {
    const section = knownSections.includes(name) ? name : "camera";
    document.querySelectorAll(".settings-section").forEach((element) => {
      element.classList.toggle("active", element.dataset.section === section);
    });
    document.querySelectorAll(".settings-nav [data-section]").forEach((button) => {
      const active = button.dataset.section === section;
      button.classList.toggle("active", active);
      button.setAttribute("aria-current", active ? "page" : "false");
    });
    if (updateHash) {
      try {
        history.replaceState(null, "", `#${section}`);
      } catch (error) {
        /* ignore */
      }
    }
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  function renderCameraStatus(camera, gridId = "cameraStatusGrid", errorId = "cameraStatusError") {
    const grid = byId(gridId);
    if (!grid) return;
    const enabled = camera.enabled !== false;
    const online = enabled && Boolean(camera.online);
    const fallback = Boolean(camera.fallback_active);
    const activeSource = camera.source_active || camera.source || "—";
    const ffmpeg = camera.ffmpeg || ffmpegPath || "—";
    let state;
    if (!enabled) {
      state = '<span class="badge-soft muted">Disabled</span>';
    } else if (online) {
      state = '<span class="badge-soft ok"><span class="status-dot status-dot-ok"></span>Online</span>';
    } else {
      state = '<span class="badge-soft danger"><span class="status-dot status-dot-danger"></span>Offline</span>';
    }
    const sourceValue = fallback
      ? `<span class="mono">${ctx.esc(camera.source)}</span> <i class="bi bi-arrow-right"></i> <span class="mono">${ctx.esc(activeSource)}</span> <span class="badge-soft warning">Auto</span>`
      : `<span class="mono">${ctx.esc(activeSource)}</span>`;
    grid.innerHTML = [
      readonlyItem("State", state),
      readonlyItem("Device", ctx.esc(camera.simulated ? `${camera.name} (simulator)` : camera.name || "—")),
      readonlyItem("Source", sourceValue),
      readonlyItem("Resolution", ctx.esc(`${camera.width || "—"} × ${camera.height || "—"}`)),
      readonlyItem("Measured FPS", ctx.esc(camera.fps ?? "—")),
      readonlyItem("Night vision", (() => {
        const night = camera.night_vision;
        if (!night || !night.enabled) return '<span class="badge-soft muted">Off</span>';
        if (night.too_dark) return '<span class="badge-soft warning">Too dark — add light</span>';
        if (night.active) return `<span class="badge-soft ok">Active · ${ctx.esc(night.level ?? 1)}</span>`;
        return '<span class="badge-soft muted">Standby</span>';
      })()),
      readonlyItem("Reconnects", ctx.esc(camera.reconnects ?? 0)),
      readonlyItem("Last frame", camera.last_frame_age_s === null || camera.last_frame_age_s === undefined ? "—" : `${ctx.esc(camera.last_frame_age_s)}s ago`),
      readonlyItem("Video encoder", ctx.esc(ffmpeg)),
    ].join("");
    const error = byId(errorId);
    if (error) {
      let html = "";
      if (!enabled) {
        html = '<div class="hint-box mt-3"><i class="bi bi-info-circle"></i><span>Enable this camera above to start the second live feed.</span></div>';
      } else {
        if (fallback) {
          html += `<div class="hint-box mt-3"><i class="bi bi-lightbulb"></i><span>Source ${ctx.esc(camera.source)} was unavailable, so this camera is using source ${ctx.esc(activeSource)}. Choose the detected device in the list above and save to make it permanent.</span></div>`;
        }
        if (camera.error) {
          html += `<div class="hint-box warning mt-3"><i class="bi bi-exclamation-triangle"></i><span>${ctx.esc(camera.error)}</span></div>`;
        }
      }
      error.innerHTML = html;
    }
  }

  function renderCameraDevices(payload) {
    const list = byId("cameraDeviceList");
    const status = byId("cameraDetectStatus");
    if (!list || !status) return;
    const devices = Array.isArray(payload.devices) ? payload.devices : [];
    if (!devices.length) {
      list.innerHTML = "";
      status.innerHTML = payload.error
        ? `<span class="text-warning">${ctx.esc(payload.error)}</span>`
        : "No cameras reported. Connect a USB camera and try again.";
      return;
    }
    const configured = payload.configured?.cameras || {};
    const active = payload.active?.cameras || {};
    const targets = [
      { id: "primary", label: "primary" },
      { id: "secondary", label: "secondary" },
      ...EXTRA_CAMERA_IDS.map((id, index) => ({ id, label: `camera ${index + 3}` })),
    ];
    status.textContent = `${devices.length} camera${devices.length === 1 ? "" : "s"} detected with ${payload.backend || "DirectShow"}.`;
    list.innerHTML = devices.map((device) => {
      const source = String(device.source ?? device.index);
      const tags = [];
      for (const target of targets) {
        const configuredSource = String(configured[target.id] ?? "");
        const activeSource = String(active[target.id] ?? "");
        if (configuredSource && source === configuredSource) tags.push(`<span class="badge-soft info">${ctx.esc(target.label)} source</span>`);
        if (activeSource && source === activeSource) tags.push(`<span class="badge-soft ok">Live ${ctx.esc(target.label)}</span>`);
      }
      const kind = device.kind === "built-in"
        ? '<span class="badge-soft muted">Built-in</span>'
        : device.kind === "virtual"
          ? '<span class="badge-soft warning">Virtual</span>'
          : '<span class="badge-soft muted">USB</span>';
      return `<div class="camera-device">
        <div class="device-icon"><i class="bi bi-camera-video"></i></div>
        <div class="min-w-0">
          <div class="device-name">${ctx.esc(device.name || `Camera ${source}`)}</div>
          <div class="device-meta">Source <span class="mono">${ctx.esc(source)}</span> · ${ctx.esc(device.backend || "dshow")}</div>
        </div>
        <div class="device-tags">${kind}${tags.join("")}</div>
        <div class="device-actions">
          ${targets.map((target) => `<button class="btn btn-ghost btn-sm" type="button" data-use-camera="${target.id}" data-index="${ctx.esc(source)}">Use as ${ctx.esc(target.label)}</button>`).join("")}
        </div>
      </div>`;
    }).join("");
  }

  async function detectCameras() {
    const button = byId("cameraDetectBtn");
    const status = byId("cameraDetectStatus");
    const backendInput = form.querySelector('[data-setting="camera.backend"]');
    const backend = backendInput ? backendInput.value : "auto";
    if (status) status.textContent = "Looking for cameras…";
    ctx.setBusy(button, true, "Detecting…");
    try {
      const payload = await ctx.api(`/api/camera/devices?backend=${encodeURIComponent(backend)}`);
      renderCameraDevices(payload);
      if (!payload.devices?.length && payload.error) ctx.toast(payload.error, "warning");
    } catch (error) {
      if (status) status.innerHTML = `<span class="text-warning">${ctx.esc(error.message)}</span>`;
      ctx.toast(error.message, "danger");
    } finally {
      ctx.setBusy(button, false);
    }
  }

  function applyDetectedDevice(index, target) {
    const allTargets = [
      { id: "primary", label: "primary", path: "camera" },
      { id: "secondary", label: "secondary", path: "secondary_camera" },
      ...EXTRA_CAMERA_IDS.map((id, i) => ({ id, label: `camera ${i + 3}`, path: `cameras.${id}` })),
    ];
    const chosen = allTargets.find((item) => item.id === target) || allTargets[0];
    const sourceInput = form.querySelector(`[data-setting="${chosen.path}.source"]`);
    const enabledInput = form.querySelector(`[data-setting="${chosen.path}.enabled"]`);
    if (!sourceInput) return;
    for (const item of allTargets) {
      if (item.id === chosen.id) continue;
      const otherEnabled = form.querySelector(`[data-setting="${item.path}.enabled"]`);
      const otherSource = form.querySelector(`[data-setting="${item.path}.source"]`);
      if (otherEnabled?.checked && otherSource && String(otherSource.value).trim() === String(index)) {
        ctx.toast(`That source is already enabled for the ${item.label} camera.`, "warning");
        return;
      }
    }
    sourceInput.value = String(index);
    if (enabledInput) enabledInput.checked = true;
    const typeInput = form.querySelector(`[data-setting="${chosen.path}.type"]`);
    if (typeInput) typeInput.value = "local";
    markDirty(true);
    showSection("camera");
    ctx.toast(
      `Source ${index} selected for the ${chosen.label} camera. Save changes to apply.`,
      "info"
    );
  }

  function onvifTargets() {
    return [
      { id: "primary", label: "primary", path: "camera" },
      { id: "secondary", label: "secondary", path: "secondary_camera" },
      ...EXTRA_CAMERA_IDS.map((id, i) => ({ id, label: `camera ${i + 3}`, path: `cameras.${id}` })),
    ];
  }

  let onvifDevices = [];

  async function detectOnvif() {
    const button = byId("onvifDetectBtn");
    const status = byId("onvifStatus");
    if (status) status.textContent = "Searching the network for ONVIF cameras…";
    ctx.setBusy(button, true, "Searching…");
    try {
      const payload = await ctx.api("/api/camera/onvif/discover", { method: "POST", body: { timeout: 4 } });
      onvifDevices = Array.isArray(payload.devices) ? payload.devices : [];
      renderOnvifDevices();
      if (!onvifDevices.length && status) {
        status.textContent = "No ONVIF cameras answered. Check that the camera is on this LAN and that UDP 3702 is allowed.";
      }
    } catch (error) {
      if (status) status.innerHTML = `<span class="text-warning">${ctx.esc(error.message)}</span>`;
      ctx.toast(error.message, "danger");
    } finally {
      ctx.setBusy(button, false);
    }
  }

  function renderOnvifDevices() {
    const list = byId("onvifDeviceList");
    const status = byId("onvifStatus");
    if (!list) return;
    if (status) status.textContent = `${onvifDevices.length} ONVIF camera${onvifDevices.length === 1 ? "" : "s"} found.`;
    list.innerHTML = onvifDevices.map((device, index) => `
      <div class="camera-device">
        <div class="device-icon"><i class="bi bi-broadcast"></i></div>
        <div class="min-w-0">
          <div class="device-name">${ctx.esc(device.name || device.address || "ONVIF camera")}</div>
          <div class="device-meta"><span class="mono">${ctx.esc(device.xaddr || `${device.address}:${device.port}`)}</span></div>
        </div>
        <div class="device-actions">
          <button class="btn btn-ghost btn-sm" type="button" data-onvif-probe="${index}">Get streams</button>
        </div>
        <div class="w-100 mt-2" data-onvif-profiles="${index}"></div>
      </div>`).join("");
  }

  async function probeOnvif(index) {
    const device = onvifDevices[index];
    if (!device) return;
    const container = document.querySelector(`[data-onvif-profiles="${index}"]`);
    const button = document.querySelector(`[data-onvif-probe="${index}"]`);
    const username = byId("onvifUser")?.value || "";
    const password = byId("onvifPass")?.value || "";
    ctx.setBusy(button, true, "Contacting…");
    try {
      const payload = await ctx.api("/api/camera/onvif/probe", {
        method: "POST",
        body: { xaddr: device.xaddr, username, password, timeout: 8 },
      });
      renderOnvifProfiles(container, payload.device || {});
    } catch (error) {
      if (container) container.innerHTML = `<div class="small text-warning">${ctx.esc(error.message)}</div>`;
      ctx.toast(error.message, "danger");
    } finally {
      ctx.setBusy(button, false);
    }
  }

  function renderOnvifProfiles(container, device) {
    if (!container) return;
    const profiles = Array.isArray(device.profiles) ? device.profiles : [];
    if (!profiles.length) {
      container.innerHTML = '<div class="small text-muted-soft">No video profiles reported. Check the ONVIF username and password.</div>';
      return;
    }
    const options = profiles.map((profile, index) => {
      const size = profile.width && profile.height ? ` ${profile.width}×${profile.height}` : "";
      const fps = profile.fps ? ` @ ${profile.fps}fps` : "";
      const stream = profile.stream_uri ? "" : " (no stream URI)";
      return `<option value="${index}">${ctx.esc(profile.name || profile.token)} · ${ctx.esc(profile.encoding || "?")}${size}${fps}${stream}</option>`;
    }).join("");
    container.dataset.profiles = JSON.stringify(profiles);
    container.innerHTML = `
      <div class="row g-2 align-items-end">
        <div class="col-md-5">
          <label class="form-label">Stream profile</label>
          <select class="form-select form-select-sm" data-onvif-profile-select>${options}</select>
        </div>
        <div class="col-md-4">
          <label class="form-label">Assign to</label>
          <select class="form-select form-select-sm" data-onvif-target-select>
            ${onvifTargets().map((target) => `<option value="${target.id}">${ctx.esc(target.label)}</option>`).join("")}
          </select>
        </div>
        <div class="col-md-3">
          <button class="btn btn-primary btn-sm w-100" type="button" data-onvif-apply>Use stream</button>
        </div>
      </div>`;
  }

  function applyOnvifStream(container) {
    const profiles = JSON.parse(container?.dataset.profiles || "[]");
    const profileIndex = Number(container?.querySelector("[data-onvif-profile-select]")?.value || 0);
    const targetId = container?.querySelector("[data-onvif-target-select]")?.value || "primary";
    const profile = profiles[profileIndex];
    if (!profile?.stream_uri) {
      ctx.toast("This profile has no RTSP stream URI.", "warning");
      return;
    }
    const target = onvifTargets().find((item) => item.id === targetId);
    if (!target) return;
    const uri = profile.stream_uri;
    for (const item of onvifTargets()) {
      if (item.id === target.id) continue;
      const otherEnabled = form.querySelector(`[data-setting="${item.path}.enabled"]`);
      const otherSource = form.querySelector(`[data-setting="${item.path}.source"]`);
      if (otherEnabled?.checked && otherSource && String(otherSource.value).trim() === uri) {
        ctx.toast(`That stream is already enabled for the ${item.label} camera.`, "warning");
        return;
      }
    }
    const sourceInput = form.querySelector(`[data-setting="${target.path}.source"]`);
    const typeInput = form.querySelector(`[data-setting="${target.path}.type"]`);
    const enabledInput = form.querySelector(`[data-setting="${target.path}.enabled"]`);
    if (!sourceInput) return;
    sourceInput.value = uri;
    if (typeInput) typeInput.value = "ip";
    if (enabledInput) enabledInput.checked = true;
    markDirty(true);
    showSection("camera");
    ctx.toast(`ONVIF stream assigned to the ${target.label} camera. Save changes to apply.`, "info");
  }

  function renderAudioStatus(audio) {
    const grid = byId("audioStatusGrid");
    if (!grid) return;
    grid.innerHTML = [
      readonlyItem("State", audio.enabled
        ? audio.capturing
          ? '<span class="badge-soft ok"><span class="status-dot status-dot-ok"></span>Capturing</span>'
          : '<span class="badge-soft warning"><span class="status-dot status-dot-warn"></span>Unavailable</span>'
        : '<span class="badge-soft muted">Disabled</span>'),
      readonlyItem("Device", ctx.esc(audio.device || "Default microphone")),
      readonlyItem("Sample rate", audio.sample_rate ? `${ctx.esc(audio.sample_rate)} Hz` : "—"),
      readonlyItem("Recording sinks", ctx.esc(audio.recording_sinks ?? 0)),
      readonlyItem("Packets sent", ctx.esc(audio.packets_sent ?? 0)),
    ].join("");
    const error = byId("audioStatusError");
    if (error) {
      error.innerHTML = audio.error ? `<div class="hint-box warning mt-3"><i class="bi bi-exclamation-triangle"></i><span>${ctx.esc(audio.error)}</span></div>` : "";
    }
  }

  function renderMotionStatus(motion) {
    const grid = byId("motionStatusGrid");
    if (!grid) return;
    grid.innerHTML = [
      readonlyItem("Detector", motion.enabled === false ? "Disabled" : motion.active ? "Motion now" : "Clear"),
      readonlyItem("Motion area", `${Number(motion.area_percent || 0).toFixed(2)}%`),
      readonlyItem("Threshold", `${Number(motion.threshold_percent || 0).toFixed(2)}%`),
      readonlyItem("Sensitivity", `${ctx.esc(motion.sensitivity ?? "—")} / 100`),
    ].join("");
  }

  function renderAudioDevices(devices, current) {
    const select = byId("set_audio_device");
    if (!select) return;
    const options = ['<option value="">Default input device</option>'];
    for (const device of devices || []) {
      options.push(`<option value="${ctx.esc(device.index)}">${ctx.esc(device.name)}${device.channels ? ` (${device.channels} ch)` : ""}</option>`);
    }
    if (current && !Array.from(select.options).some((option) => option.value === current)) {
      options.push(`<option value="${ctx.esc(current)}">${ctx.esc(current)}</option>`);
    }
    select.innerHTML = options.join("");
    select.value = current || "";
  }

  function renderServerConfig(startup) {
    const grid = byId("serverConfigGrid");
    if (!grid) return;
    grid.innerHTML = [
      readonlyItem("Listen address", `<span class="mono">${ctx.esc(startup.host)}:${ctx.esc(startup.port)}</span>`),
      readonlyItem("HTTPS", startup.tls_enabled ? '<span class="badge-soft ok">Enabled</span>' : '<span class="badge-soft muted">Disabled</span>'),
      readonlyItem("Certificate", `<span class="mono">${ctx.esc(startup.certfile || "—")}</span>`),
      readonlyItem("Private key", `<span class="mono">${ctx.esc(startup.keyfile || "—")}</span>`),
      readonlyItem("Public URL", startup.public_url ? `<span class="mono">${ctx.esc(startup.public_url)}</span>` : "—"),
      readonlyItem("Trust proxy", startup.trust_proxy ? "Yes" : "No"),
      readonlyItem("Allowed hosts", ctx.esc((startup.allowed_hosts || []).join(", ") || "—")),
      readonlyItem("Data directory", `<span class="mono">${ctx.esc(startup.data_dir || "—")}</span>`),
      readonlyItem("Config file", `<span class="mono">${ctx.esc(startup.config_path || "—")}</span>`),
    ].join("");
  }

  function renderNetwork(payload) {
    const network = payload.network || {};
    const ddns = payload.ddns || {};
    const grid = byId("networkGrid");
    if (grid) {
      const publicIp = network.public_ip || {};
      grid.innerHTML = [
        readonlyItem("Local URL", `<span class="mono">${ctx.esc(network.local_url || "—")}</span>`),
        readonlyItem("LAN URL", `<span class="mono">${ctx.esc(network.lan_url || "—")}</span>`),
        readonlyItem("Public URL", network.public_url ? `<span class="mono">${ctx.esc(network.public_url)}</span>` : "—"),
        readonlyItem("Public IP", publicIp.ip ? `<span class="mono">${ctx.esc(publicIp.ip)}</span>${publicIp.fetched_at ? `<div class="form-text">updated ${ctx.esc(ctx.timeAgo(publicIp.fetched_at))}</div>` : ""}` : publicIp.error ? `<span class="text-warning">${ctx.esc(publicIp.error)}</span>` : "—"),
        readonlyItem("Hostname", ctx.esc(network.hostname || "—")),
        readonlyItem("TLS", network.tls_enabled ? "Enabled" : "Disabled"),
      ].join("");
    }
    const ddnsGrid = byId("ddnsStatusGrid");
    if (ddnsGrid) {
      ddnsGrid.innerHTML = [
        readonlyItem("Service", ddns.enabled ? '<span class="badge-soft ok">Enabled</span>' : '<span class="badge-soft muted">Disabled</span>'),
        readonlyItem("Provider", ctx.esc(ddns.provider || "—")),
        readonlyItem("Domain", ctx.esc(ddns.domain || "—")),
        readonlyItem("Last IP", `<span class="mono">${ctx.esc(ddns.last_ip || "—")}</span>`),
        readonlyItem("Last update", ddns.last_update_at ? ctx.esc(ctx.timeAgo(ddns.last_update_at)) : "Never"),
        readonlyItem("Updates", ctx.esc(ddns.updates ?? 0)),
        readonlyItem("Last error", ddns.last_error ? `<span class="text-warning">${ctx.esc(ddns.last_error)}</span>` : "None"),
      ].join("");
    }
  }

  async function loadNetwork(refresh = false) {
    try {
      const payload = await ctx.api(`/api/system/network${refresh ? "?refresh=1" : ""}`);
      renderNetwork(payload);
    } catch (error) {
      ctx.toast(error.message, "warning");
    }
  }

  function populatePresets(selectId, options) {
    const select = byId(selectId);
    if (!select) return;
    const presets = options || [];
    select.innerHTML = ['<option value="">Custom resolution</option>']
      .concat(presets.map((preset) => `<option value="${preset.width}x${preset.height}">${ctx.esc(preset.label)}</option>`))
      .join("");
  }

  function syncPreset(selectId, camera) {
    const select = byId(selectId);
    if (!select) return;
    const match = Array.from(select.options).find(
      (option) => option.value === `${camera.width}x${camera.height}`
    );
    select.value = match ? match.value : "";
  }

  function wirePreset(selectId, prefix) {
    const select = byId(selectId);
    if (!select) return;
    select.addEventListener("change", (event) => {
      const value = event.target.value;
      if (!value) return;
      const [width, height] = value.split("x").map((item) => Number(item));
      const widthInput = form.querySelector(`[data-setting="${prefix}.width"]`);
      const heightInput = form.querySelector(`[data-setting="${prefix}.height"]`);
      if (widthInput) widthInput.value = String(width);
      if (heightInput) heightInput.value = String(height);
      markDirty(true);
    });
  }

  function renderStorageEstimate() {
    const grid = byId("storageEstimateGrid");
    if (!grid) return;
    const recording = currentSettings.recording || {};
    const bitrate = Math.max(0.1, Number(recording.bitrate_mbps) || 2);
    const cameras = currentCameraStatuses.length
      ? currentCameraStatuses.filter((camera) => camera.enabled !== false).length
      : Object.values(currentSettings.cameras || {}).filter((camera) => camera.enabled).length;
    const start = byId("recordingStart")?.value || "18:00";
    const end = byId("recordingEnd")?.value || "06:00";
    const enabled = Boolean(byId("recordingScheduleEnabled")?.checked);
    let hours = 24;
    if (enabled) {
      const minutes = (value) => {
        const parts = String(value).split(":");
        return (Number(parts[0]) || 0) * 60 + (Number(parts[1]) || 0);
      };
      const from = minutes(start);
      const to = minutes(end);
      hours = to > from ? (to - from) / 60 : to < from ? (1440 - from + to) / 60 : 24;
    }
    const gbPerDay = bitrate * 10.8 * (hours / 24) * Math.max(1, cameras);
    const cap = Number(recording.max_storage_gb) || 50;
    const retention = Number(recording.retention_days) || 14;
    const needed = gbPerDay * retention;
    const days = gbPerDay > 0 ? cap / gbPerDay : 0;
    const state = needed > cap
      ? `<span class="badge-soft warning">Cap reached in ${days.toFixed(1)} days</span>`
      : `<span class="badge-soft ok">Fits within cap (${days.toFixed(1)} days)</span>`;
    grid.innerHTML = [
      readonlyItem("Enabled cameras", ctx.esc(cameras)),
      readonlyItem("Continuous hours/day", `${hours.toFixed(1)} h`),
      readonlyItem("Estimated GB/day", gbPerDay.toFixed(1)),
      readonlyItem("Needed for retention", `${needed.toFixed(1)} GB for ${retention} days`),
      readonlyItem("Within storage cap", state),
    ].join("");
  }

  function loadRecordingTimer() {
    const schedules = currentSettings.schedules || {};
    const start = schedules[RECORDING_TIMER_IDS.start];
    const end = schedules[RECORDING_TIMER_IDS.end];
    const startEl = byId("recordingStart");
    const endEl = byId("recordingEnd");
    const enabledEl = byId("recordingScheduleEnabled");
    const outsideEl = byId("recordingOutsideMode");
    const tzEl = byId("recordingTimezone");
    if (startEl) startEl.value = start ? cronToTime(start.cron_expression) : "18:00";
    if (endEl) endEl.value = end ? cronToTime(end.cron_expression) : "06:00";
    if (enabledEl) enabledEl.checked = Boolean(start?.enabled || end?.enabled);
    if (outsideEl) outsideEl.value = end?.config?.mode || "motion";
    if (tzEl) tzEl.value = start?.timezone || browserTimezone();
    renderStorageEstimate();
  }

  async function saveRecordingTimer() {
    const button = byId("recordingScheduleSave");
    const statusBox = byId("recordingScheduleStatus");
    const enabled = Boolean(byId("recordingScheduleEnabled")?.checked);
    const timezone = (byId("recordingTimezone")?.value || "").trim() || browserTimezone();
    const startValue = byId("recordingStart")?.value || "18:00";
    const endValue = byId("recordingEnd")?.value || "06:00";
    const outside = byId("recordingOutsideMode")?.value || "motion";
    const definitions = [
      { id: RECORDING_TIMER_IDS.start, name: "Continuous recording - start", cron: timeToCron(startValue), mode: "continuous" },
      { id: RECORDING_TIMER_IDS.end, name: "Continuous recording - end", cron: timeToCron(endValue), mode: outside },
    ];
    ctx.setBusy(button, true, "Saving…");
    if (statusBox) statusBox.textContent = "";
    try {
      for (const def of definitions) {
        await ctx.api("/api/v3/schedules", {
          method: "POST",
          body: {
            id: def.id,
            name: def.name,
            type: "recording_mode",
            camera_ids: [],
            cron_expression: def.cron,
            config: { mode: def.mode },
            timezone,
            enabled: true,
          },
        });
      }
      for (const def of definitions) {
        await ctx.api(`/api/v3/schedules/${def.id}/enable?enabled=${enabled}`, { method: "POST" });
      }
      if (statusBox) {
        statusBox.textContent = enabled
          ? `Timer saved: continuous ${startValue}-${endValue} (${timezone}), then ${outside}.`
          : "Timer saved but disabled.";
      }
      ctx.toast("Recording timer saved.", "success");
      renderStorageEstimate();
    } catch (error) {
      if (statusBox) statusBox.textContent = error.message;
      ctx.toast(error.message, "danger");
    } finally {
      ctx.setBusy(button, false);
    }
  }

  async function load() {
    loading = true;
    errorBox.textContent = "";
    try {
      const data = await ctx.api("/api/settings");
      mask = data.mask || mask;
      secretStatus = data.secret_status || {};
      currentSettings = data.settings || {};
      ffmpegPath = data.status?.ffmpeg || "";
      setValues(data.settings || {});
      renderAudioDevices(data.status?.audio_devices, data.settings?.audio?.device);
      const cameras = Array.isArray(data.status?.cameras) ? data.status.cameras : [];
      currentCameraStatuses = cameras;
      const primaryStatus =
        cameras.find((camera) => camera.camera_id === "primary") || data.status?.camera || {};
      const secondaryStatus =
        cameras.find((camera) => camera.camera_id === "secondary") ||
        data.status?.secondary_camera ||
        {};
      renderCameraStatus({ ...primaryStatus, ffmpeg: data.status?.ffmpeg });
      renderCameraStatus(
        { ...secondaryStatus, ffmpeg: data.status?.ffmpeg },
        "secondaryCameraStatusGrid",
        "secondaryCameraStatusError"
      );
      for (const camId of EXTRA_CAMERA_IDS) {
        const status = cameras.find((camera) => camera.camera_id === camId) || {};
        renderCameraStatus(
          { ...status, ffmpeg: data.status?.ffmpeg },
          `cameraStatusGrid_${camId}`,
          `cameraStatusError_${camId}`
        );
        const presetId = `cameraPreset_${camId}`;
        populatePresets(presetId, data.options?.resolutions);
        syncPreset(presetId, data.settings?.cameras?.[camId] || {});
      }
      renderAudioStatus(data.status?.audio || {});
      renderMotionStatus(primaryStatus.motion || {});
      renderServerConfig(data.startup || {});
      populatePresets("cameraPreset", data.options?.resolutions);
      populatePresets("secondaryCameraPreset", data.options?.resolutions);
      syncPreset("cameraPreset", data.settings?.camera || {});
      syncPreset("secondaryCameraPreset", data.settings?.secondary_camera || {});
      loadRecordingTimer();
      markDirty(false);
      loadNetwork(false);
    } catch (error) {
      errorBox.textContent = error.message;
      ctx.toast(`Could not load settings: ${error.message}`, "danger");
    } finally {
      loading = false;
      // Always show a section, even when loading failed: otherwise every
      // section stays display:none and the page looks blank.
      showSection((location.hash || "#camera").slice(1), false);
    }
  }

  form.addEventListener("input", (event) => {
    if (loading) return;
    const target = event.target;
    if (/^recording(Schedule|Start|End|Outside|Timezone)/.test(target.id || "")) {
      renderStorageEstimate();
      return;
    }
    if (target.matches("[data-secret='1']")) {
      if (target.value === mask) {
        target.dataset.clear = "0";
      } else if (target.value === "") {
        /* wait for blur: an empty field may just be a replacement in progress */
      } else {
        target.dataset.clear = "0";
      }
      updateSecretBadge(target);
    }
    if (target.type === "range") updateRangeValue(target);
    if ((target.dataset.setting || "").startsWith("recording.")) renderStorageEstimate();
    markDirty(true);
  });

  form.addEventListener("change", (event) => {
    if (loading) return;
    if (/^recording(Schedule|Start|End|Outside|Timezone)/.test(event.target.id || "")) {
      renderStorageEstimate();
      return;
    }
    if (event.target.matches("[data-setting]")) markDirty(true);
    if ((event.target.dataset.setting || "").startsWith("recording.")) renderStorageEstimate();
    if (event.target.matches('[data-setting="alerts.smtp_provider"]')) {
      const presets = {
        gmail: { host: "smtp.gmail.com", port: 587, security: "starttls" },
        outlook: { host: "smtp.office365.com", port: 587, security: "starttls" },
        yahoo: { host: "smtp.mail.yahoo.com", port: 587, security: "starttls" },
        zoho: { host: "smtp.zoho.com", port: 587, security: "starttls" },
      };
      const preset = presets[event.target.value];
      if (preset) {
        const set = (path, value) => {
          const input = form.querySelector(`[data-setting="${path}"]`);
          if (input) input.value = value;
        };
        set("alerts.smtp_host", preset.host);
        set("alerts.smtp_port", preset.port);
        set("alerts.smtp_security", preset.security);
        markDirty(true);
      }
    }
  });

  secretInputs().forEach((input) => {
    input.addEventListener("focus", () => {
      if (input.value === mask) input.select();
    });
    input.addEventListener("blur", () => {
      if (!input.value && input.dataset.clear !== "1" && input.dataset.stored === "1") {
        input.value = mask;
      }
      updateSecretBadge(input);
    });
  });

  form.addEventListener("click", (event) => {
    const clearButton = event.target.closest("[data-secret-clear]");
    if (!clearButton) return;
    const input = form.querySelector(`[data-setting="${clearButton.dataset.secretClear}"]`);
    if (!input) return;
    input.value = "";
    input.dataset.clear = "1";
    input.dataset.stored = input.dataset.stored === "1" ? "1" : "0";
    updateSecretBadge(input);
    markDirty(true);
  });

  wirePreset("cameraPreset", "camera");
  wirePreset("secondaryCameraPreset", "secondary_camera");

  byId("cameraDetectBtn").addEventListener("click", detectCameras);
  byId("cameraDeviceList").addEventListener("click", (event) => {
    const button = event.target.closest("[data-use-camera]");
    if (!button) return;
    applyDetectedDevice(button.dataset.index, button.dataset.useCamera);
  });

  byId("onvifDetectBtn").addEventListener("click", detectOnvif);
  byId("onvifDeviceList").addEventListener("click", (event) => {
    const probe = event.target.closest("[data-onvif-probe]");
    if (probe) {
      probeOnvif(Number(probe.dataset.onvifProbe));
      return;
    }
    const apply = event.target.closest("[data-onvif-apply]");
    if (apply) {
      applyOnvifStream(apply.closest("[data-onvif-profiles]"));
    }
  });

  document.querySelectorAll(".settings-nav [data-section]").forEach((button) => {
    button.addEventListener("click", () => showSection(button.dataset.section));
  });

  async function restartPipeline(button, target) {
    const label = target === "primary" ? "primary camera"
      : target === "secondary" ? "secondary camera"
      : `${target} camera`;
    const confirmed = await ctx.confirmDialog({
      title: `Restart the ${label}?`,
      message: "The capture device is reopened. Live view and recording pause briefly.",
      confirmText: "Restart",
    });
    if (!confirmed) return;
    ctx.setBusy(button, true, "Restarting…");
    try {
      await ctx.api(`/api/camera/restart?camera=${target}`, { method: "POST" });
      ctx.toast(`${label[0].toUpperCase()}${label.slice(1)} restart requested.`, "success");
      setTimeout(async () => {
        try {
          const status = await ctx.api("/api/status");
          const cameras = Array.isArray(status.cameras) ? status.cameras : [];
          renderCameraStatus(
            { ...(cameras.find((camera) => camera.camera_id === "primary") || status.camera || {}), ffmpeg: ffmpegPath }
          );
          renderCameraStatus(
            { ...(cameras.find((camera) => camera.camera_id === "secondary") || {}), ffmpeg: ffmpegPath },
            "secondaryCameraStatusGrid",
            "secondaryCameraStatusError"
          );
          for (const camId of EXTRA_CAMERA_IDS) {
            const status = cameras.find((camera) => camera.camera_id === camId) || {};
            renderCameraStatus(
              { ...status, ffmpeg: ffmpegPath },
              `cameraStatusGrid_${camId}`,
              `cameraStatusError_${camId}`
            );
          }
        } catch (error) {
          /* ignore */
        }
      }, 2000);
    } catch (error) {
      ctx.toast(error.message, "danger");
    } finally {
      ctx.setBusy(button, false);
    }
  }

  byId("settingsRestartCamera").addEventListener("click", (event) =>
    restartPipeline(event.currentTarget, "primary")
  );
  byId("settingsRestartSecondaryCamera").addEventListener("click", (event) =>
    restartPipeline(event.currentTarget, "secondary")
  );
  document.querySelectorAll("[data-restart-camera]").forEach((button) => {
    button.addEventListener("click", (event) =>
      restartPipeline(event.currentTarget, button.dataset.restartCamera)
    );
  });
  byId("recordingScheduleSave").addEventListener("click", () => saveRecordingTimer());

  document.querySelectorAll("[data-test-alert]").forEach((button) => {
    button.addEventListener("click", async () => {
      const channel = button.dataset.testAlert;
      ctx.setBusy(button, true, "Sending…");
      try {
        const result = await ctx.api("/api/settings/test-alert", { method: "POST", body: { channel } });
        ctx.toast(result.message || "Test sent.", result.ok ? "success" : "danger");
      } catch (error) {
        ctx.toast(error.message, "danger");
      } finally {
        ctx.setBusy(button, false);
      }
    });
  });

  byId("ddnsUpdateBtn").addEventListener("click", async (event) => {
    const button = event.currentTarget;
    ctx.setBusy(button, true, "Updating…");
    try {
      const result = await ctx.api("/api/ddns/update", { method: "POST" });
      ctx.toast(result.message || (result.ok ? "DDNS updated." : "DDNS update failed."), result.ok ? "success" : "danger");
      loadNetwork(true);
    } catch (error) {
      ctx.toast(error.message, "danger");
    } finally {
      ctx.setBusy(button, false);
    }
  });

  byId("networkRefreshBtn").addEventListener("click", async (event) => {
    const button = event.currentTarget;
    ctx.setBusy(button, true, "Refreshing…");
    try {
      await loadNetwork(true);
      ctx.toast("Network information refreshed.", "success");
    } finally {
      ctx.setBusy(button, false);
    }
  });

  byId("cleanupBtn").addEventListener("click", async (event) => {
    const confirmed = await ctx.confirmDialog({
      title: "Run retention cleanup?",
      message: "Recordings and events older than the configured retention periods will be permanently deleted.",
      confirmText: "Run cleanup",
      danger: true,
    });
    if (!confirmed) return;
    const button = event.currentTarget;
    ctx.setBusy(button, true, "Cleaning…");
    try {
      const result = await ctx.api("/api/system/cleanup", { method: "POST" });
      const details = result.result || {};
      ctx.toast(
        `Cleanup removed ${details.deleted_recordings ?? 0} recordings and ${details.deleted_events ?? 0} events.`,
        "success"
      );
    } catch (error) {
      ctx.toast(error.message, "danger");
    } finally {
      ctx.setBusy(button, false);
    }
  });

  byId("settingsDiscard").addEventListener("click", async () => {
    if (dirty) {
      const confirmed = await ctx.confirmDialog({
        title: "Discard changes?",
        message: "All unsaved changes will be reverted to the saved configuration.",
        confirmText: "Discard",
        danger: true,
      });
      if (!confirmed) return;
    }
    await load();
    ctx.toast("Changes discarded.", "info");
  });

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (loading) return;
    errorBox.textContent = "";
    const payload = collect();
    ctx.setBusy(saveButton, true, "Saving…");
    try {
      await ctx.api("/api/settings", { method: "PUT", body: payload });
      markDirty(false);
      ctx.toast("Settings saved. Camera and recorder services will apply them now.", "success");
      await load();
    } catch (error) {
      errorBox.textContent = error.message;
      ctx.toast(error.message, "danger");
    } finally {
      ctx.setBusy(saveButton, false);
    }
  });

  window.addEventListener("beforeunload", (event) => {
    if (!dirty) return;
    event.preventDefault();
    event.returnValue = "";
  });

  load();
}
