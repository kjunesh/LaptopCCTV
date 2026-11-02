/* First-run setup wizard. */
(function () {
  "use strict";

  const form = document.getElementById("setupForm");
  const alertBox = document.getElementById("setupAlert");
  const button = document.getElementById("setupButton");
  const spinner = document.getElementById("setupSpinner");
  const label = button ? button.querySelector(".label") : null;
  const password = document.getElementById("password");
  const confirm = document.getElementById("confirm");
  const meter = document.getElementById("passwordMeter");
  const meterLabel = document.getElementById("passwordMeterLabel");
  const tokenPath = document.getElementById("tokenPath");
  const tokenInput = document.getElementById("token");

  function showError(message) {
    if (!alertBox) return;
    alertBox.textContent = message;
    alertBox.classList.remove("d-none");
    alertBox.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  function setBusy(busy) {
    if (!button) return;
    button.disabled = busy;
    if (spinner) spinner.classList.toggle("d-none", !busy);
    if (label) label.textContent = busy ? "Creating account…" : "Create account & continue";
  }

  document.querySelectorAll("[data-toggle-password]").forEach((toggle) => {
    toggle.addEventListener("click", () => {
      const target = document.getElementById(toggle.dataset.togglePassword);
      if (!target) return;
      const showing = target.type === "text";
      target.type = showing ? "password" : "text";
      toggle.innerHTML = showing ? '<i class="bi bi-eye"></i>' : '<i class="bi bi-eye-slash"></i>';
    });
  });

  const copyButton = document.getElementById("copyTokenPath");
  if (copyButton && tokenPath) {
    copyButton.addEventListener("click", async () => {
      const text = tokenPath.textContent.trim();
      let ok = false;
      try {
        await navigator.clipboard.writeText(text);
        ok = true;
      } catch (error) {
        const area = document.createElement("textarea");
        area.value = text;
        area.style.position = "fixed";
        area.style.opacity = "0";
        document.body.append(area);
        area.select();
        try { ok = document.execCommand("copy"); } catch (copyError) { ok = false; }
        area.remove();
      }
      copyButton.innerHTML = ok ? '<i class="bi bi-check2"></i>' : '<i class="bi bi-x"></i>';
      setTimeout(() => { copyButton.innerHTML = '<i class="bi bi-copy"></i>'; }, 1600);
    });
  }

  function scorePassword(value) {
    let score = 0;
    if (value.length >= 10) score += 1;
    if (value.length >= 14) score += 1;
    if (/[a-z]/.test(value) && /[A-Z]/.test(value)) score += 1;
    if (/\d/.test(value)) score += 1;
    if (/[^A-Za-z0-9]/.test(value)) score += 1;
    return Math.min(4, score);
  }

  function updateMeter() {
    if (!password || !meter) return;
    const value = password.value;
    const score = scorePassword(value);
    const percent = [0, 25, 50, 75, 100][score];
    const colours = ["var(--danger)", "var(--danger)", "var(--warning)", "var(--info)", "var(--accent)"];
    const labels = ["Use 10+ characters", "Weak", "Fair", "Good", "Strong"];
    meter.style.width = `${value ? Math.max(12, percent) : 0}%`;
    meter.style.background = colours[score];
    if (meterLabel) meterLabel.textContent = value ? labels[score] : "Password strength";
  }

  if (password) password.addEventListener("input", updateMeter);

  if (form) {
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      alertBox?.classList.add("d-none");
      const token = tokenInput.value.trim();
      const username = document.getElementById("username").value.trim();
      const passwordValue = password.value;
      const confirmValue = confirm.value;
      if (!token) { showError("Paste the setup token from the file shown above."); tokenInput.focus(); return; }
      if (!username) { showError("Choose an administrator username."); return; }
      if (passwordValue.length < 10) { showError("Password must be at least 10 characters."); return; }
      if (!/[A-Za-z]/.test(passwordValue) || !/\d/.test(passwordValue)) {
        showError("Password must contain at least one letter and one number.");
        return;
      }
      if (passwordValue !== confirmValue) { showError("The passwords do not match."); confirm.focus(); return; }
      setBusy(true);
      try {
        const response = await fetch("/api/setup", {
          method: "POST",
          credentials: "same-origin",
          headers: { "Content-Type": "application/json", Accept: "application/json" },
          body: JSON.stringify({ token, username, password: passwordValue, confirm: confirmValue }),
        });
        let payload = null;
        try { payload = await response.json(); } catch (error) { payload = null; }
        if (response.ok) {
          window.location.assign("/dashboard");
          return;
        }
        if (response.status === 409) {
          window.location.assign("/login");
          return;
        }
        const detail = payload && (typeof payload.detail === "string" ? payload.detail : "Setup failed");
        showError(detail || `Setup failed (${response.status})`);
      } catch (error) {
        showError("Cannot reach the server. Check that the service is running.");
      } finally {
        setBusy(false);
      }
    });
  }

})();
