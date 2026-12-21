/* Dashboard shell: theme, navigation, account menu and page bootstrapping. */

import {
  api,
  copyText,
  downloadFile,
  esc,
  formatBytes,
  formatDate,
  formatDuration,
  formatShortDate,
  initTheme,
  on,
  openImageModal,
  openVideoModal,
  paginationHtml,
  renderEmpty,
  setBusy,
  setTopbarStatus,
  statusBadge,
  timeAgo,
  toast,
  confirmDialog,
} from "./common.js";

const PAGE_MODULES = {
  dashboard: "./pages/live.js",
  recordings: "./pages/recordings.js",
  events: "./pages/events.js",
  guard: "./pages/guard.js",
  settings: "./pages/settings.js",
  users: "./pages/users.js",
  logs: "./pages/logs.js",
  system: "./pages/system.js",
};

function shellContext() {
  const body = document.body;
  return {
    user: {
      username: body.dataset.user || "",
      role: body.dataset.role || "viewer",
      id: Number(body.dataset.userId || 0),
    },
    version: body.dataset.version || "",
    publicUrl: body.dataset.publicUrl || "",
    api,
    toast,
    setBusy,
    confirmDialog,
    downloadFile,
    openImageModal,
    openVideoModal,
    copyText,
    esc,
    formatBytes,
    formatDate,
    formatDuration,
    formatShortDate,
    timeAgo,
    paginationHtml,
    renderEmpty,
    statusBadge,
    setTopbarStatus,
  };
}

function initClock() {
  const footerClock = document.getElementById("footerClock");
  const update = () => {
    if (!footerClock) return;
    footerClock.textContent = new Intl.DateTimeFormat(undefined, {
      weekday: "short",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    }).format(new Date());
  };
  update();
  setInterval(update, 1000);
}

function initSidebar() {
  const sidebar = document.getElementById("appSidebar");
  const backdrop = document.getElementById("sidebarBackdrop");
  const open = document.getElementById("sidebarOpen");
  const close = document.getElementById("sidebarClose");
  if (!sidebar) return;
  const show = (visible) => {
    sidebar.classList.toggle("open", visible);
    if (backdrop) backdrop.classList.toggle("show", visible);
    document.body.classList.toggle("menu-open", visible);
    if (open) open.setAttribute("aria-expanded", String(visible));
    // Lock background scrolling while the off-canvas drawer is open.
    document.body.style.overflow = visible ? "hidden" : "";
  };
  on(open, "click", () => show(!sidebar.classList.contains("open")));
  on(close, "click", () => show(false));
  on(backdrop, "click", () => show(false));
  window.addEventListener("keydown", (event) => {
    if (event.key === "Escape") show(false);
  });
}

function initRefresh() {
  const refresh = document.getElementById("topbarRefresh");
  on(refresh, "click", () => {
    refresh.querySelector("i")?.classList.add("spin");
    window.location.reload();
  });
}

function initAccount() {
  const logout = document.getElementById("logoutButton");
  on(logout, "click", async () => {
    const confirmed = await confirmDialog({
      title: "Sign out?",
      message: "You will need to sign in again to access the dashboard.",
      confirmText: "Sign out",
      danger: true,
    });
    if (!confirmed) return;
    try {
      await api("/api/auth/logout", { method: "POST" });
    } catch (error) {
      /* Even if the request fails, clear the local view. */
    }
    window.location.assign("/login");
  });

  const form = document.getElementById("passwordForm");
  if (!form) return;
  const alertBox = document.getElementById("passwordAlert");
  const submit = document.getElementById("passwordSubmit");
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    alertBox.classList.add("d-none");
    const current = document.getElementById("currentPassword").value;
    const next = document.getElementById("newPassword").value;
    const confirmation = document.getElementById("confirmPassword").value;
    if (next !== confirmation) {
      alertBox.textContent = "The new passwords do not match.";
      alertBox.classList.remove("d-none");
      return;
    }
    if (next.length < 10) {
      alertBox.textContent = "Password must be at least 10 characters.";
      alertBox.classList.remove("d-none");
      return;
    }
    setBusy(submit, true, "Updating…");
    try {
      await api("/api/auth/password", { method: "POST", body: { current, new: next } });
      toast("Password updated. Other sessions were signed out.", "success");
      form.reset();
      const modal = window.bootstrap?.Modal.getInstance(document.getElementById("passwordModal"));
      if (modal) modal.hide();
    } catch (error) {
      alertBox.textContent = error.message;
      alertBox.classList.remove("d-none");
    } finally {
      setBusy(submit, false);
    }
  });
}

function initStatusPolling() {
  let failures = 0;
  const poll = async () => {
    try {
      const status = await api("/api/status", { redirectOn401: false });
      failures = 0;
      const recording = Boolean(status.recording?.active);
      setTopbarStatus(Boolean(status.camera?.online), recording);
      const text = document.getElementById("topbarStatusText");
      if (text && recording && status.camera?.online) text.textContent = "Recording";
    } catch (error) {
      failures += 1;
      if (failures >= 2) setTopbarStatus(false, false, "Server unreachable");
    }
  };
  poll();
  setInterval(poll, 20000);
}

async function boot() {
  initTheme();
  initClock();
  initSidebar();
  initRefresh();
  initAccount();
  initStatusPolling();

  const page = document.body.dataset.page;
  const modulePath = PAGE_MODULES[page];
  const content = document.getElementById("pageContent");
  if (!modulePath) {
    if (content) content.innerHTML = '<div class="empty-state"><h3>Unknown page</h3></div>';
    return;
  }
  try {
    // Cache-bust page modules so dashboard updates are visible after a deploy.
    // Bump BUILD_TOKEN whenever static JS changes.
    const BUILD_TOKEN = "guard-ai-panel-2";
    const module = await import(`${modulePath}?v=${BUILD_TOKEN}`);
    await module.init(shellContext());
  } catch (error) {
    console.error(error);
    if (content) {
      content.innerHTML = `<div class="panel">
        <div class="empty-state">
          <div class="empty-icon text-danger"><i class="bi bi-exclamation-octagon"></i></div>
          <h3>Could not load this page</h3>
          <p>${esc(error.message || "Unexpected error")}</p>
          <button class="btn btn-primary mt-3" type="button" id="reloadPageButton">Reload</button>
        </div>
      </div>`;
    document.getElementById("reloadPageButton")?.addEventListener("click", () => window.location.reload());
    }
    toast(error.message || "Dashboard failed to load", "danger");
  }
}

boot();
