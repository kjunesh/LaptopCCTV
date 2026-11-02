/* Shared helpers for the Laptop CCTV dashboard. */

export class ApiError extends Error {
  constructor(message, status, payload) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.payload = payload;
  }
}

export function csrfToken() {
  const meta = document.querySelector('meta[name="csrf-token"]');
  return meta ? meta.getAttribute("content") || "" : "";
}

function detailMessage(payload, fallback) {
  if (!payload) return fallback;
  if (typeof payload === "string") return payload;
  const detail = payload.detail ?? payload.message;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((item) => {
        const where = Array.isArray(item.loc) ? item.loc.filter((part) => part !== "body").join(".") : "";
        return where ? `${where}: ${item.msg || ""}` : item.msg || "";
      })
      .filter(Boolean)
      .join("; ");
  }
  if (detail && typeof detail === "object") return JSON.stringify(detail);
  return fallback;
}

export async function api(path, options = {}) {
  const { method = "GET", body, headers = {}, redirectOn401 = true, signal } = options;
  const requestHeaders = { Accept: "application/json", ...headers };
  const init = { method, headers: requestHeaders, credentials: "same-origin", signal };
  if (body !== undefined) {
    if (body instanceof FormData) {
      init.body = body;
    } else {
      requestHeaders["Content-Type"] = "application/json";
      init.body = JSON.stringify(body);
    }
  }
  if (method !== "GET" && method !== "HEAD") {
    const token = csrfToken();
    if (token) requestHeaders["X-CSRF-Token"] = token;
  }
  let response;
  try {
    response = await fetch(path, init);
  } catch (error) {
    if (error.name === "AbortError") throw error;
    throw new ApiError("Cannot reach the server. Check the connection and try again.", 0, null);
  }
  if (response.status === 401 && redirectOn401) {
    const next = encodeURIComponent(window.location.pathname + window.location.search);
    window.location.assign(`/login?next=${next}`);
    throw new ApiError("Your session has expired. Please sign in again.", 401, null);
  }
  const contentType = response.headers.get("content-type") || "";
  let payload = null;
  if (contentType.includes("application/json")) {
    payload = await response.json().catch(() => null);
  } else {
    const text = await response.text().catch(() => "");
    payload = text ? { detail: text } : null;
  }
  if (!response.ok) {
    throw new ApiError(detailMessage(payload, `Request failed (${response.status})`), response.status, payload);
  }
  return payload;
}

export function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (character) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  }[character]));
}

export function formatBytes(value) {
  const size = Number(value || 0);
  if (!Number.isFinite(size) || size <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  const index = Math.min(units.length - 1, Math.floor(Math.log(size) / Math.log(1024)));
  const scaled = size / 1024 ** index;
  return `${index === 0 ? Math.round(scaled) : scaled.toFixed(scaled >= 10 ? 0 : 1)} ${units[index]}`;
}

export function formatDuration(seconds) {
  const total = Math.max(0, Math.round(Number(seconds) || 0));
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  if (hours) return `${hours}:${String(minutes).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
  return `${minutes}:${String(secs).padStart(2, "0")}`;
}

export function formatDate(value, options = {}) {
  if (!value) return "—";
  const date = value instanceof Date ? value : new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  return new Intl.DateTimeFormat(undefined, {
    dateStyle: "medium",
    timeStyle: "medium",
    ...options,
  }).format(date);
}

export function formatShortDate(value) {
  return formatDate(value, { dateStyle: "short", timeStyle: "short" });
}

export function timeAgo(value) {
  if (!value) return "never";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "never";
  const seconds = Math.round((Date.now() - date.getTime()) / 1000);
  if (seconds < 5) return "just now";
  if (seconds < 60) return `${seconds}s ago`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.floor(hours / 24);
  if (days < 30) return `${days}d ago`;
  return formatDate(date, { dateStyle: "medium", timeStyle: "none" });
}

export function debounce(fn, wait = 300) {
  let timer = null;
  return (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), wait);
  };
}

export function on(element, event, handler, options) {
  if (element) element.addEventListener(event, handler, options);
}

export function setBusy(button, busy, label) {
  if (!button) return;
  if (busy) {
    button.dataset.originalHtml = button.innerHTML;
    button.disabled = true;
    button.innerHTML = `<span class="spinner-border spinner-border-sm me-2" aria-hidden="true"></span>${esc(label || "Working…")}`;
  } else {
    button.disabled = false;
    if (button.dataset.originalHtml) {
      button.innerHTML = button.dataset.originalHtml;
      delete button.dataset.originalHtml;
    }
  }
}

export function toast(message, type = "success", title = "") {
  const stack = document.getElementById("toastStack");
  if (!stack) return;
  const icons = { success: "bi-check-circle-fill", danger: "bi-exclamation-octagon-fill", warning: "bi-exclamation-triangle-fill", info: "bi-info-circle-fill" };
  const element = document.createElement("div");
  element.className = `app-toast ${type}`;
  element.setAttribute("role", type === "danger" ? "alert" : "status");
  element.innerHTML = `
    <i class="bi ${icons[type] || icons.info} toast-icon"></i>
    <div class="toast-body">
      ${title ? `<div class="toast-title">${esc(title)}</div>` : ""}
      <div>${esc(message)}</div>
    </div>
    <button type="button" class="btn-close" aria-label="Close"></button>`;
  element.querySelector(".btn-close").addEventListener("click", () => dismiss());
  stack.append(element);
  const timeout = type === "danger" ? 8000 : 4500;
  const timer = setTimeout(dismiss, timeout);
  function dismiss() {
    clearTimeout(timer);
    if (!element.isConnected) return;
    element.classList.add("leaving");
    setTimeout(() => element.remove(), 220);
  }
  return element;
}

export function confirmDialog({ title = "Are you sure?", message = "", confirmText = "Confirm", cancelText = "Cancel", danger = false } = {}) {
  const root = document.getElementById("modalRoot");
  if (!root) return Promise.resolve(window.confirm(message || title));
  const wrapper = document.createElement("div");
  wrapper.className = "modal fade";
  wrapper.tabIndex = -1;
  wrapper.setAttribute("aria-hidden", "true");
  wrapper.innerHTML = `
    <div class="modal-dialog modal-dialog-centered">
      <div class="modal-content">
        <div class="modal-header">
          <h2 class="modal-title fs-6">${esc(title)}</h2>
          <button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close"></button>
        </div>
        <div class="modal-body"><p class="mb-0 text-muted-soft" style="font-size:.86rem;line-height:1.6">${esc(message)}</p></div>
        <div class="modal-footer">
          <button type="button" class="btn btn-ghost" data-bs-dismiss="modal">${esc(cancelText)}</button>
          <button type="button" class="btn ${danger ? "btn-danger" : "btn-primary"}" data-confirm>${esc(confirmText)}</button>
        </div>
      </div>
    </div>`;
  root.append(wrapper);
  return new Promise((resolve) => {
    let decided = false;
    let modal = null;
    const finish = (value) => {
      if (decided) return;
      decided = true;
      resolve(value);
      if (modal) modal.hide();
    };
    wrapper.querySelector("[data-confirm]").addEventListener("click", () => finish(true));
    wrapper.addEventListener("hidden.bs.modal", () => {
      if (!decided) decided = true;
      resolve(false);
      wrapper.remove();
    });
    if (!window.bootstrap) {
      finish(window.confirm(message || title));
      return;
    }
    modal = new window.bootstrap.Modal(wrapper, { backdrop: "static" });
    modal.show();
  });
}

export async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch (error) {
    const area = document.createElement("textarea");
    area.value = text;
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.append(area);
    area.select();
    let ok = false;
    try {
      ok = document.execCommand("copy");
    } catch (copyError) {
      ok = false;
    }
    area.remove();
    return ok;
  }
}

export async function downloadFile(url, filename) {
  try {
    const response = await fetch(url, { credentials: "same-origin" });
    if (!response.ok) {
      let detail = `Download failed (${response.status})`;
      try {
        const payload = await response.json();
        detail = detailMessage(payload, detail);
      } catch (error) {
        /* ignore */
      }
      throw new ApiError(detail, response.status, null);
    }
    const blob = await response.blob();
    const objectUrl = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = objectUrl;
    anchor.download = filename || "download";
    document.body.append(anchor);
    anchor.click();
    anchor.remove();
    setTimeout(() => URL.revokeObjectURL(objectUrl), 4000);
  } catch (error) {
    toast(error.message || "Download failed", "danger");
  }
}

export function openVideoModal(src, title = "Recording playback", subtitle = "") {
  const root = document.getElementById("modalRoot");
  if (!root || !window.bootstrap) {
    window.open(src, "_blank", "noopener");
    return;
  }
  const wrapper = document.createElement("div");
  wrapper.className = "modal fade";
  wrapper.tabIndex = -1;
  wrapper.setAttribute("aria-hidden", "true");
  wrapper.innerHTML = `
    <div class="modal-dialog modal-dialog-centered modal-xl">
      <div class="modal-content">
        <div class="modal-header">
          <div>
            <h2 class="modal-title fs-6 mb-0">${esc(title)}</h2>
            ${subtitle ? `<div class="form-text">${esc(subtitle)}</div>` : ""}
          </div>
          <button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close"></button>
        </div>
        <div class="modal-body p-0" style="background:#000">
          <video class="w-100" controls autoplay playsinline preload="metadata" style="max-height:72vh;display:block">
            <source src="${esc(src)}" type="video/mp4">
            Your browser cannot play this recording.
          </video>
        </div>
        <div class="modal-footer">
          <a class="btn btn-ghost" href="${esc(src.replace("/file", "/download"))}"><i class="bi bi-download me-2"></i>Download</a>
          <button type="button" class="btn btn-primary" data-bs-dismiss="modal">Close</button>
        </div>
      </div>
    </div>`;
  root.append(wrapper);
  wrapper.addEventListener("hidden.bs.modal", () => {
    const video = wrapper.querySelector("video");
    if (video) {
      video.pause();
      video.removeAttribute("src");
      video.load();
    }
    wrapper.remove();
  });
  new window.bootstrap.Modal(wrapper).show();
}

export function openImageModal(src, title = "Snapshot", downloadUrl = "") {
  const root = document.getElementById("modalRoot");
  if (!root || !window.bootstrap) {
    window.open(src, "_blank", "noopener");
    return;
  }
  const wrapper = document.createElement("div");
  wrapper.className = "modal fade";
  wrapper.tabIndex = -1;
  wrapper.setAttribute("aria-hidden", "true");
  wrapper.innerHTML = `
    <div class="modal-dialog modal-dialog-centered modal-xl">
      <div class="modal-content">
        <div class="modal-header">
          <h2 class="modal-title fs-6 mb-0">${esc(title)}</h2>
          <button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close"></button>
        </div>
        <div class="modal-body p-0 image-modal-body">
          <img class="image-modal-img" src="${esc(src)}" alt="${esc(title)}">
        </div>
        <div class="modal-footer">
          <a class="btn btn-ghost" href="${esc(downloadUrl || src)}" download><i class="bi bi-download me-2"></i>Download</a>
          <button type="button" class="btn btn-primary" data-bs-dismiss="modal">Close</button>
        </div>
      </div>
    </div>`;
  root.append(wrapper);
  wrapper.addEventListener("hidden.bs.modal", () => wrapper.remove());
  new window.bootstrap.Modal(wrapper).show();
}

export function statusBadge(online, onlineText = "Online", offlineText = "Offline") {
  return online
    ? `<span class="badge-soft ok"><span class="status-dot status-dot-ok"></span>${esc(onlineText)}</span>`
    : `<span class="badge-soft danger"><span class="status-dot status-dot-danger"></span>${esc(offlineText)}</span>`;
}

export function renderEmpty(icon, title, message) {
  return `<div class="empty-state">
    <div class="empty-icon"><i class="bi ${esc(icon)}"></i></div>
    <h3>${esc(title)}</h3>
    <p>${esc(message)}</p>
  </div>`;
}

export function paginationHtml(page, pages, total) {
  if (pages <= 1) return `<div class="pagination-bar"><span>${total} item${total === 1 ? "" : "s"}</span><span></span></div>`;
  const start = Math.max(1, page - 2);
  const end = Math.min(pages, page + 2);
  let buttons = "";
  for (let index = start; index <= end; index += 1) {
    buttons += `<li class="page-item ${index === page ? "active" : ""}"><button class="page-link" type="button" data-page-number="${index}">${index}</button></li>`;
  }
  return `<div class="pagination-bar">
    <span>Page ${page} of ${pages} · ${total} item${total === 1 ? "" : "s"}</span>
    <nav aria-label="Pagination"><ul class="pagination pagination-sm mb-0">
      <li class="page-item ${page <= 1 ? "disabled" : ""}"><button class="page-link" type="button" data-page-number="${page - 1}">Prev</button></li>
      ${buttons}
      <li class="page-item ${page >= pages ? "disabled" : ""}"><button class="page-link" type="button" data-page-number="${page + 1}">Next</button></li>
    </ul></nav>
  </div>`;
}

export function initTheme() {
  const toggle = document.getElementById("themeToggle");
  const apply = (theme) => {
    document.documentElement.setAttribute("data-bs-theme", theme);
    document.documentElement.style.colorScheme = theme;
    try {
      localStorage.setItem("laptopcctv-theme", theme);
    } catch (error) {
      /* ignore */
    }
    document.querySelectorAll("#themeToggle i").forEach((icon) => {
      icon.className = `bi ${theme === "dark" ? "bi-moon-stars" : "bi-sun"}`;
    });
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", theme === "dark" ? "#0b0f16" : "#eef3f8");
  };
  apply(document.documentElement.getAttribute("data-bs-theme") || "dark");
  if (toggle) {
    toggle.addEventListener("click", () => {
      const current = document.documentElement.getAttribute("data-bs-theme");
      apply(current === "dark" ? "light" : "dark");
    });
  }
}

export function setTopbarStatus(online, recording = false, label = "") {
  const dot = document.getElementById("topbarStatusDot");
  const text = document.getElementById("topbarStatusText");
  const navDot = document.getElementById("navLiveDot");
  if (dot) dot.className = `status-dot ${online ? "status-dot-ok" : "status-dot-danger"}`;
  if (text) text.textContent = label || (recording ? "Recording" : online ? "Camera online" : "Camera offline");
  if (navDot) navDot.classList.toggle("online", Boolean(online));
}
