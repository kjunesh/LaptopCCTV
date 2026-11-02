/* Login page behaviour. */
(function () {
  "use strict";

  const form = document.getElementById("loginForm");
  const alertBox = document.getElementById("loginAlert");
  const button = document.getElementById("loginButton");
  const spinner = document.getElementById("loginSpinner");
  const label = button ? button.querySelector(".label") : null;
  const lockHint = document.getElementById("lockHint");
  let lockTimer = null;

  function showError(message) {
    if (!alertBox) return;
    alertBox.textContent = message;
    alertBox.classList.remove("d-none");
  }

  function clearError() {
    if (alertBox) alertBox.classList.add("d-none");
  }

  function setBusy(busy) {
    if (!button) return;
    button.disabled = busy;
    if (spinner) spinner.classList.toggle("d-none", !busy);
    if (label) label.textContent = busy ? "Signing in…" : "Sign in";
  }

  function safeNext() {
    const target = document.body.dataset.next || "/dashboard";
    if (!target.startsWith("/") || target.startsWith("//") || target.startsWith("/login")) return "/dashboard";
    return target;
  }

  const toggle = document.getElementById("togglePassword");
  if (toggle) {
    toggle.addEventListener("click", () => {
      const password = document.getElementById("password");
      const showing = password.type === "text";
      password.type = showing ? "password" : "text";
      toggle.innerHTML = showing ? '<i class="bi bi-eye"></i>' : '<i class="bi bi-eye-slash"></i>';
      toggle.setAttribute("aria-label", showing ? "Show password" : "Hide password");
    });
  }

  if (form) {
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      clearError();
      const username = document.getElementById("username").value.trim();
      const password = document.getElementById("password").value;
      if (!username || !password) {
        showError("Enter both your username and password.");
        return;
      }
      setBusy(true);
      try {
        const response = await fetch("/api/auth/login", {
          method: "POST",
          credentials: "same-origin",
          headers: { "Content-Type": "application/json", Accept: "application/json" },
          body: JSON.stringify({ username, password }),
        });
        let payload = null;
        try {
          payload = await response.json();
        } catch (error) {
          payload = null;
        }
        if (response.ok) {
          window.location.assign(safeNext());
          return;
        }
        if (response.status === 409) {
          window.location.assign("/setup");
          return;
        }
        const message = payload && typeof payload.detail === "string" ? payload.detail : `Sign-in failed (${response.status})`;
        showError(message);
        if (response.status === 429) {
          const retry = Number(response.headers.get("Retry-After") || "30");
          startLockCountdown(Number.isFinite(retry) ? retry : 30);
        }
        document.getElementById("password").select();
      } catch (error) {
        showError("Cannot reach the server. Check that the service is running.");
      } finally {
        setBusy(false);
      }
    });
  }

  function startLockCountdown(seconds) {
    if (!lockHint) return;
    clearInterval(lockTimer);
    let remaining = Math.max(1, seconds);
    const tick = () => {
      lockHint.textContent = remaining > 0 ? `Try again in ${remaining}s` : "";
      if (remaining <= 0) {
        clearInterval(lockTimer);
        lockHint.textContent = "";
        return;
      }
      remaining -= 1;
    };
    tick();
    lockTimer = setInterval(tick, 1000);
  }

  const authTime = document.getElementById("authTime");
  function clock() {
    if (authTime) {
      authTime.textContent = new Intl.DateTimeFormat(undefined, { hour: "2-digit", minute: "2-digit" }).format(new Date());
    }
  }
  clock();
  setInterval(clock, 30000);

  // If the instance still needs setup, send the user to the wizard.
  fetch("/api/auth/session", { credentials: "same-origin", headers: { Accept: "application/json" } })
    .then((response) => response.ok ? response.json() : null)
    .then((payload) => {
      if (payload && payload.setup_required) window.location.assign("/setup");
    })
    .catch(() => {});
})();
