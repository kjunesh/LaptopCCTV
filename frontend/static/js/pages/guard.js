/* Lycan Guard tab: status, controls, scripted triggers and local AI chat. */

function byId(id) {
  return document.getElementById(id);
}

function statusCard(label, value, tone = "") {
  return `<div class="col-6 col-lg-3">
    <div class="card border-0 shadow-sm h-100">
      <div class="card-body p-3">
        <div class="text-secondary small">${label}</div>
        <div class="fw-semibold ${tone}">${value}</div>
      </div>
    </div>
  </div>`;
}

export async function init(ctx) {
  const content = byId("pageContent");
  const isAdmin = ctx.user.role === "admin";

  content.innerHTML = `
    <div class="d-flex flex-wrap gap-2 align-items-center justify-content-between mb-3">
      <div>
        <h5 class="mb-1"><i class="bi bi-shield-check me-2"></i>Lycan Guard</h5>
        <div class="text-secondary small">Autonomous CCTV monitor - huskies, movement and howls</div>
      </div>
      <div class="d-flex gap-2">
        <button class="btn btn-ghost btn-sm" id="guardRefresh"><i class="bi bi-arrow-clockwise me-1"></i>Refresh</button>
        <button class="btn btn-outline-info btn-sm" id="guardReport"><i class="bi bi-card-text me-1"></i>Report</button>
        ${isAdmin ? '<button class="btn btn-primary btn-sm" id="guardCheck"><i class="bi bi-search me-1"></i>Check now</button>' : ""}
      </div>
    </div>

    <div class="row g-3 mb-3" id="guardCards"></div>

    <div class="row g-3">
      <div class="col-lg-7">
        <div class="card border-0 shadow-sm mb-3">
          <div class="card-header bg-transparent border-0 pb-0">
            <strong><i class="bi bi-sliders2 me-2"></i>Controls</strong>
          </div>
          <div class="card-body pt-2">
            ${isAdmin ? `
            <div class="d-flex flex-wrap gap-2 mb-3">
              <button class="btn btn-outline-success btn-sm" data-cmd="arm"><i class="bi bi-shield-check me-1"></i>Arm</button>
              <button class="btn btn-outline-warning btn-sm" data-cmd="disarm"><i class="bi bi-shield-x me-1"></i>Disarm</button>
              <button class="btn btn-outline-secondary btn-sm" data-cmd="reload_triggers"><i class="bi bi-arrow-repeat me-1"></i>Reload triggers</button>
              <button class="btn btn-outline-info btn-sm" data-cmd="speak"><i class="bi bi-soundwave me-1"></i>Speak last alert</button>
            </div>
            <hr>
            <label class="form-label small mb-1">Script a trigger (written to guard-triggers.json)</label>
            <div class="input-group input-group-sm mb-2">
              <select class="form-select" id="triggerDog" style="max-width: 11rem">
                <option value="husky_1">Husky 1</option>
                <option value="husky_2">Husky 2</option>
              </select>
              <input type="text" class="form-control" id="triggerMessage" placeholder="e.g. at the front door">
              <button class="btn btn-primary" id="triggerSend">Add</button>
            </div>
            ` : '<div class="text-secondary small">Controls require the admin role.</div>'}
          </div>
        </div>

        <div class="card border-0 shadow-sm">
          <div class="card-header bg-transparent border-0 pb-0">
            <strong><i class="bi bi-chat-dots me-2"></i>Ask Lycan</strong>
          </div>
          <div class="card-body pt-2">
            <div class="small text-secondary mb-2" id="guardChatLog">Sir, I am watching the two huskies.</div>
            <div class="input-group input-group-sm mb-2">
              <input type="text" class="form-control" id="guardChatInput" placeholder="Any movement on the front camera?">
              <button class="btn btn-primary" id="guardChatSend">Send</button>
            </div>
            <label class="form-label small mb-1">Attach a live camera frame (on-demand vision)</label>
            <div class="input-group input-group-sm">
              <select class="form-select" id="guardChatCamera" style="max-width: 11rem">
                <option value="">No frame</option>
                <option value="primary">Primary</option>
                <option value="secondary">Secondary</option>
              </select>
              <input type="text" class="form-control" id="guardVisionQuestion" placeholder="What is happening in this frame?">
              <button class="btn btn-outline-primary" id="guardVisionSend">Ask</button>
            </div>
          </div>
        </div>
      </div>

      <div class="col-lg-5">
        <div class="card border-0 shadow-sm h-100">
          <div class="card-header bg-transparent border-0 pb-0 d-flex justify-content-between align-items-center">
            <strong><i class="bi bi-list-ul me-2"></i>Guard log</strong>
            <button class="btn btn-ghost btn-sm" id="guardLogRefresh"><i class="bi bi-arrow-clockwise"></i></button>
          </div>
          <div class="card-body pt-2">
            <pre class="small mb-0" id="guardLog" style="max-height: 22rem; overflow: auto; white-space: pre-wrap"></pre>
          </div>
        </div>
      </div>
    </div>`;

  function renderStatus(data) {
    byId("guardCards").innerHTML = [
      statusCard("State", data.armed ? "Armed" : "Disarmed", data.armed ? "text-success" : "text-warning"),
      statusCard("Uptime", ctx.formatDuration(data.uptime_s)),
      statusCard("Cameras", (data.cameras || []).length),
      statusCard("Howl monitor", data.howl ? ctx.esc(data.howl_labels) : "Off"),
      statusCard("Last check", ctx.esc(data.last_check || "waiting")),
      statusCard("Alerts (recent)", (data.last_alerts || []).length),
      ...(data.dogs || []).map((dog) =>
        statusCard(
          dog.name || dog.id || "Dog",
          `${ctx.esc(dog.state || "away")}${dog.last_seen ? ` · ${ctx.timeAgo(dog.last_seen)}` : ""}`,
          dog.state === "howling" ? "text-danger" : dog.state === "active" ? "text-success" : ""
        )
      ),
    ].join("");
  }

  async function refresh() {
    try {
      const status = await ctx.api("/api/guard/status");
      renderStatus(status);
    } catch (error) {
      ctx.toast(error.message, "error", "Guard status unavailable");
    }
  }

  async function refreshLog() {
    try {
      const result = await ctx.api("/api/guard/log?tail=80");
      byId("guardLog").textContent = (result.lines || []).join("\n");
    } catch (error) {
      byId("guardLog").textContent = error.message;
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
  byId("guardCheck")?.addEventListener("click", () => command("check_now"));
  document.querySelectorAll("[data-cmd]").forEach((button) => {
    button.addEventListener("click", () => command(button.dataset.cmd));
  });
  byId("guardLogRefresh")?.addEventListener("click", refreshLog);
  byId("guardReport")?.addEventListener("click", async () => {
    try {
      const result = await ctx.api("/api/guard/report");
      ctx.toast(result.summary || "No summary", "success", "Guard report");
      byId("guardChatLog").textContent += `\nLycan  ▸ ${result.summary}`;
    } catch (error) {
      ctx.toast(error.message, "error", "Report failed");
    }
  });
  byId("guardVisionSend")?.addEventListener("click", async () => {
    const camera = byId("guardChatCamera").value;
    const question = byId("guardVisionQuestion").value.trim();
    if (!camera || !question) return;
    const log = byId("guardChatLog");
    log.textContent += `\nYou  ▸ [frame: ${camera}] ${question}`;
    try {
      const result = await ctx.api("/api/guard/chat", {
        method: "POST",
        body: { camera, message: question },
      });
      log.textContent += `\nLycan  ▸ ${result.reply || "(no reply)"}`;
    } catch (error) {
      log.textContent += `\nLycan  ▸ unavailable: ${error.message}`;
    }
    log.scrollTop = log.scrollHeight;
  });
  byId("triggerSend")?.addEventListener("click", () => {
    const dog = byId("triggerDog").value;
    const message = byId("triggerMessage").value.trim();
    command("add_trigger", {
      event: {
        id: `ui-${Date.now()}`,
        type: "dog_seen",
        dog,
        camera: dog === "husky_1" ? "primary" : "secondary",
        message,
      },
    });
    byId("triggerMessage").value = "";
  });

  async function sendChat() {
    const input = byId("guardChatInput");
    const message = input.value.trim();
    if (!message) return;
    input.value = "";
    const log = byId("guardChatLog");
    log.textContent += `\nYou  ▸ ${message}`;
    try {
      const result = await ctx.api("/api/guard/chat", { method: "POST", body: { message } });
      log.textContent += `\nLycan  ▸ ${result.reply || "(no reply)"}`;
    } catch (error) {
      log.textContent += `\nLycan  ▸ unavailable: ${error.message}`;
    }
    log.scrollTop = log.scrollHeight;
  }
  byId("guardChatSend")?.addEventListener("click", sendChat);
  byId("guardChatInput")?.addEventListener("keydown", (event) => {
    if (event.key === "Enter") sendChat();
  });

  await refresh();
  await refreshLog();
  const timer = window.setInterval(() => { refresh(); refreshLog(); }, 8000);
  window.addEventListener("pagehide", () => window.clearInterval(timer), { once: true });
}
