// Setup Wizard for Lycandrone v3 - Multi-step configuration wizard
// Uses a plain global store so the first-run page works fully offline.

const wizard = {
      currentStep: 1,
      totalSteps: 11,
      stepData: {},
      discoveredCameras: [],
      selectedCameras: [],
      cameraConfigs: {},
      isLoading: false,
      setupToken: sessionStorage.getItem('setup_token') || '',

      // Step info
      steps: {
        1: { title: 'Welcome', description: 'Welcome to Lycandrone Server v3' },
        2: { title: 'Admin Account', description: 'Create your administrator account' },
        3: { title: 'Network & HTTPS', description: 'Configure network access and SSL' },
        4: { title: 'Camera Discovery', description: 'Find and select cameras' },
        5: { title: 'Camera Configuration', description: 'Name, position, and settings per camera' },
        6: { title: 'Audio Setup', description: 'Configure microphones per camera' },
        7: { title: 'Recording & Storage', description: 'Recording modes, retention, and paths' },
        8: { title: 'Motion & AI Detection', description: 'Motion sensitivity and AI object detection' },
        9: { title: 'Alerts & Notifications', description: 'Telegram, email, webhooks, push' },
        10: { title: 'Cloud Backup', description: 'S3, FTP, WebDAV backup configuration' },
        11: { title: 'Summary & Apply', description: 'Review and apply all settings' },
      },

      // Navigation
      async next() {
        if (this.currentStep < this.totalSteps) {
          if (!this.validateStep(this.currentStep)) return;
          this.saveStepData(this.currentStep);
          try {
            await this.submitStep(this.currentStep);
          } catch (e) {
            this.showAlert(e.message);
            return;
          }
          this.currentStep++;
          this.updateUI();
        }
      },

      async submitStep(step) {
        if (step === 2) {
          const tokenInput = document.getElementById('token');
          if (tokenInput) this.setupToken = tokenInput.value.trim();
        }
        if (!this.setupToken) {
          // The welcome step runs before the token is entered.
          if (step === 1) return;
          throw new Error('Setup token is required');
        }
        if (step === 2) {
          // The server expects the welcome step before the admin step.
          await this.api('/wizard/step', {
            method: 'POST',
            body: JSON.stringify({ step: 1, data: this.stepData[1] || {} }),
          });
        }
        await this.api('/wizard/step', {
          method: 'POST',
          body: JSON.stringify({ step, data: this.stepData[step] || {} }),
        });
      },

      prev() {
        if (this.currentStep > 1) {
          this.currentStep--;
          this.updateUI();
        }
      },

      validateStep(step) {
        switch (step) {
          case 2:
            return this.validateAdmin();
          case 3:
            return this.validateNetwork();
          case 4:
            return this.validateCameras();
          case 7:
            return this.validateRecording();
          case 8:
            return this.validateMotion();
          default:
            return true;
        }
      },

      validateAdmin() {
        const token = document.getElementById('token').value;
        const username = document.getElementById('username').value;
        const password = document.getElementById('password').value;
        const confirm = document.getElementById('confirm').value;

        if (!token) { this.showAlert('Setup token is required'); return false; }
        if (!username) { this.showAlert('Username is required'); return false; }
        if (!password) { this.showAlert('Password is required'); return false; }
        if (password.length < 10) { this.showAlert('Password must be at least 10 characters'); return false; }
        if (!/[a-zA-Z]/.test(password) || !/[0-9]/.test(password)) {
          this.showAlert('Password must contain letters and numbers'); return false;
        }
        if (password !== confirm) { this.showAlert('Passwords do not match'); return false; }
        this.setupToken = token.trim();
        sessionStorage.setItem('setup_token', this.setupToken);
        return true;
      },

      validateNetwork() {
        const port = parseInt(document.getElementById('port').value);
        if (!port || port < 1 || port > 65535) {
          this.showAlert('Invalid port number'); return false;
        }
        return true;
      },

      validateCameras() {
        if (this.selectedCameras.length === 0) {
          this.showAlert('At least one camera is required'); return false;
        }
        return true;
      },

      validateRecording() {
        const mode = document.getElementById('rec_mode').value;
        if (!['off', 'motion', 'continuous'].includes(mode)) {
          this.showAlert('Invalid recording mode'); return false;
        }
        return true;
      },

      validateMotion() {
        const sens = parseInt(document.getElementById('motion_sensitivity').value);
        if (!sens || sens < 1 || sens > 100) {
          this.showAlert('Sensitivity must be 1-100'); return false;
        }
        return true;
      },

      saveStepData(step) {
        const form = document.getElementById(`step${step}`).querySelector('form');
        if (form) {
          this.stepData[step] = Object.fromEntries(new FormData(form).entries());
          // FormData omits unchecked boxes, which makes "unchecked" and
          // "never shown" indistinguishable. Send an explicit boolean for
          // every checkbox so the server can apply the user's choice.
          form.querySelectorAll('input[type="checkbox"][name]').forEach(box => {
            this.stepData[step][box.name] = box.checked;
          });
        } else {
          this.stepData[step] = {};
        }

        // Special handling for camera selection
        if (step === 4) {
          this.stepData[step].cameras = this.selectedCameras.map(c => ({
            id: c.id,
            name: c.name,
            type: c.type,
            source: c.source,
            backend: c.backend,
            width: c.width,
            height: c.height,
            fps: c.fps,
          }));
        }
        if (step === 5) {
          this.stepData[step].configs = this.cameraConfigs;
        }
      },

      updateUI() {
        // Update step visibility
        document.querySelectorAll('.wizard-step').forEach((el, i) => {
          el.classList.toggle('active', i + 1 === this.currentStep);
        });

        // Update progress bar
        document.querySelectorAll('.progress-steps .step-item').forEach((el, i) => {
          const step = i + 1;
          el.classList.toggle('completed', step < this.currentStep);
          el.classList.toggle('active', step === this.currentStep);
        });

        // Update progress bar aria
        const progress = Math.round((this.currentStep / this.totalSteps) * 100);
        document.getElementById('progressBar').setAttribute('aria-valuenow', progress);

        // Update step title/description
        const info = this.steps[this.currentStep];
        document.getElementById('stepTitle').textContent = info.title;
        document.getElementById('stepDescription').textContent = info.description;

        // Update step indicator
        document.getElementById('stepIndicator').textContent = `Step ${this.currentStep} of ${this.totalSteps}`;

        // Update buttons
        document.getElementById('btnPrev').disabled = this.currentStep === 1;
        document.getElementById('btnNext').classList.toggle('d-none', this.currentStep === this.totalSteps);
        document.getElementById('btnFinishWrap').classList.toggle('d-none', this.currentStep !== this.totalSteps);

        // Load step-specific data
        this.loadStep(this.currentStep);
      },

      loadStep(step) {
        switch (step) {
          case 4: this.loadCameraDiscovery(); break;
          case 5: this.loadCameraConfig(); break;
          case 6: this.loadAudioDevices(); break;
          case 11: this.loadSummary(); break;
        }
      },

      showAlert(message) {
        const alert = document.getElementById('wizardAlert');
        alert.textContent = message;
        alert.classList.remove('d-none');
        setTimeout(() => alert.classList.add('d-none'), 5000);
      },

      clearSetupToken(message) {
        this.setupToken = '';
        try { sessionStorage.removeItem('setup_token'); } catch (e) { /* ignore */ }
        const input = document.getElementById('token');
        if (input) input.value = '';
        if (message) this.showAlert(message);
      },

      async validateSetupToken() {
        // A token cached by an earlier installation must not be trusted: a
        // reinstall starts with a fresh token, and reusing the old one made
        // the first wizard step fail with "Invalid setup token".
        let saved = '';
        try { saved = sessionStorage.getItem('setup_token') || ''; } catch (e) { /* ignore */ }
        const tokenInput = document.getElementById('token');
        const current = (tokenInput && tokenInput.value.trim()) || saved;
        if (!current) return;
        let data = null;
        try {
          const res = await fetch(`/api/v3/wizard/token?token=${encodeURIComponent(current)}`, {
            credentials: 'include',
          });
          if (res.ok) data = await res.json();
        } catch (e) {
          return;
        }
        if (!data) return;
        if (!data.setup_required) {
          this.clearSetupToken('');
          window.location.replace('/login');
          return;
        }
        if (!data.valid) {
          this.clearSetupToken(
            'The saved setup token is no longer valid. Copy the current token from the token file and enter it below.'
          );
          return;
        }
        this.setupToken = current;
        if (tokenInput) tokenInput.value = current;
        try { sessionStorage.setItem('setup_token', current); } catch (e) { /* ignore */ }
      },

      async api(endpoint, options = {}) {
        const token = localStorage.getItem('auth_token');
        const headers = { 'Content-Type': 'application/json', ...(options.headers || {}) };
        if (token) headers['Authorization'] = `Bearer ${token}`;

        let url = `/api/v3${endpoint}`;
        if (endpoint.startsWith('/wizard/') && this.setupToken) {
          url += (url.includes('?') ? '&' : '?') + `token=${encodeURIComponent(this.setupToken)}`;
        }

        const res = await fetch(url, {
          ...options,
          headers,
          credentials: 'include',
        });
        if (!res.ok) {
          const err = await res.json().catch(() => ({ detail: 'Request failed' }));
          const detail = err.detail || `HTTP ${res.status}`;
          if (res.status === 403 && endpoint.startsWith('/wizard/') && /token/i.test(detail)) {
            // Drop the stale token so the user can paste the current one
            // instead of retrying with a token that can never work.
            this.clearSetupToken();
            throw new Error(
              'The setup token is invalid or has expired. Copy the current token from the token file and enter it again.'
            );
          }
          throw new Error(detail);
        }
        return res.json();
      },

      // Step 4: Camera Discovery
      async loadCameraDiscovery() {
        await this.discoverLocal();
      },

      async discoverLocal() {
        const status = document.getElementById('discoveryStatus');
        status.textContent = 'Discovering local cameras...';
        try {
          const res = await this.api('/wizard/cameras/discover/local');
          this.discoveredCameras = res.cameras.map(c => ({
            ...c,
            type: c.type || 'local',
            source: String(c.source ?? '0'),
            backend: c.backend || 'auto',
          }));
          this.renderDiscovered();
        } catch (e) {
          status.textContent = `Local discovery failed: ${e.message}`;
        }
      },

      async discoverOnvif() {
        const status = document.getElementById('discoveryStatus');
        status.textContent = 'Discovering ONVIF cameras (this may take 10-30 seconds)...';
        try {
          const res = await this.api('/wizard/cameras/discover/onvif', { method: 'GET' });
          const onvifCams = res.cameras.map(c => ({
            id: `onvif_${c.address.replace(/\./g, '_')}`,
            name: c.name,
            type: 'ip',
            source: `rtsp://${c.address}:${c.port}`,
            backend: 'rtsp',
            onvif: c,
          }));
          this.discoveredCameras = [...this.discoveredCameras, ...onvifCams];
          this.renderDiscovered();
          status.textContent = `Found ${onvifCams.length} ONVIF camera(s)`;
        } catch (e) {
          status.textContent = `ONVIF discovery failed: ${e.message}`;
        }
      },

      renderDiscovered() {
        const container = document.getElementById('discoveredCameras');
        container.innerHTML = this.discoveredCameras.map(c => `
          <div class="col-md-6 col-lg-4">
            <div class="camera-card p-3" data-cam-id="${c.id}" role="button" tabindex="0">
              <div class="d-flex align-items-center gap-3">
                <i class="bi bi-camera-video fs-1 text-primary"></i>
                <div class="flex-grow-1">
                  <div class="fw-semibold">${c.name}</div>
                  <div class="text-muted small">${c.type.toUpperCase()} • ${c.source}</div>
                </div>
                <i class="bi bi-check-circle-fill text-success d-none" data-check="${c.id}"></i>
              </div>
            </div>
          </div>
        `).join('');

        // Update checkmarks for selected
        this.selectedCameras.forEach(c => {
          const el = container.querySelector(`[data-cam-id="${c.id}"]`);
          if (el) el.classList.add('selected');
          const check = container.querySelector(`[data-check="${c.id}"]`);
          if (check) check.classList.remove('d-none');
        });

        document.getElementById('cameraCount').textContent = this.selectedCameras.length;
      },

      toggleCamera(camId) {
        const idx = this.selectedCameras.findIndex(c => c.id === camId);
        const cam = this.discoveredCameras.find(c => c.id === camId);
        if (!cam) return;

        if (idx >= 0) {
          this.selectedCameras.splice(idx, 1);
        } else {
          this.selectedCameras.push(cam);
        }
        this.renderDiscovered();
      },

      showManualForm() {
        document.getElementById('manualCameraForm').classList.remove('d-none');
      },

      async addManualCamera() {
        const name = document.getElementById('manual_name').value;
        const type = document.getElementById('manual_type').value;
        const source = document.getElementById('manual_source').value;
        const backend = document.getElementById('manual_backend').value;

        if (!name || !source) {
          this.showAlert('Name and source are required');
          return;
        }

        // Test the camera
        try {
          const res = await this.api('/wizard/cameras/test', {
            method: 'POST',
            body: JSON.stringify({ type, source, backend }),
          });
          if (!res.ok) {
            this.showAlert(res.error || 'Camera test failed');
            return;
          }
        } catch (e) {
          this.showAlert(`Camera test failed: ${e.message}`);
          return;
        }

        const cam = {
          id: `manual_${Date.now()}`,
          name, type, source, backend,
          width: 1280, height: 720, fps: 15,
        };
        this.discoveredCameras.push(cam);
        this.selectedCameras.push(cam);
        this.renderDiscovered();
        document.getElementById('manualCameraForm').classList.add('d-none');
        document.getElementById('manual_name').value = '';
        document.getElementById('manual_source').value = '';
      },

      // Step 5: Camera Configuration
      loadCameraConfig() {
        const container = document.getElementById('cameraConfigContainer');
        if (this.selectedCameras.length === 0) {
          container.innerHTML = '<p class="text-muted">No cameras selected. Go back to step 4.</p>';
          return;
        }

        container.innerHTML = this.selectedCameras.map((cam, i) => `
          <div class="card mb-3" id="camConfig_${cam.id}">
            <div class="card-header d-flex justify-content-between align-items-center">
              <h6 class="mb-0">${cam.name} (${cam.type.toUpperCase()})</h6>
              <span class="badge bg-secondary">${cam.source}</span>
            </div>
            <div class="card-body">
              <div class="row g-3">
                <div class="col-md-6">
                  <label class="form-label">Display Name</label>
                  <input class="form-control" name="name" value="${cam.name}" data-cam="${cam.id}">
                </div>
                <div class="col-md-3">
                  <label class="form-label">Width</label>
                  <input type="number" class="form-control" name="width" value="${cam.width || 1280}" min="320" max="3840" step="2" data-cam="${cam.id}">
                </div>
                <div class="col-md-3">
                  <label class="form-label">Height</label>
                  <input type="number" class="form-control" name="height" value="${cam.height || 720}" min="240" max="2160" step="2" data-cam="${cam.id}">
                </div>
                <div class="col-md-3">
                  <label class="form-label">FPS</label>
                  <input type="number" class="form-control" name="fps" value="${cam.fps || 15}" min="1" max="60" data-cam="${cam.id}">
                </div>
                <div class="col-md-3">
                  <label class="form-label">Stream FPS</label>
                  <input type="number" class="form-control" name="stream_fps" value="10" min="1" max="30" data-cam="${cam.id}">
                </div>
                <div class="col-md-3">
                  <label class="form-label">JPEG Quality</label>
                  <input type="number" class="form-control" name="jpeg_quality" value="70" min="40" max="95" data-cam="${cam.id}">
                </div>
                <div class="col-md-3">
                  <label class="form-label">Low Stream Width</label>
                  <input type="number" class="form-control" name="low_stream_width" value="640" min="320" max="1280" step="2" data-cam="${cam.id}">
                </div>
                <div class="col-md-12">
                  <div class="form-check form-switch">
                    <input class="form-check-input" type="checkbox" name="recording_enabled" checked data-cam="${cam.id}">
                    <label class="form-check-label">Recording enabled</label>
                  </div>
                </div>
                <div class="col-md-12">
                  <div class="form-check form-switch">
                    <input class="form-check-input" type="checkbox" name="motion_enabled" checked data-cam="${cam.id}">
                    <label class="form-check-label">Motion detection</label>
                  </div>
                </div>
                <div class="col-md-12">
                  <div class="form-check form-switch">
                    <input class="form-check-input" type="checkbox" name="ai_detection_enabled" data-cam="${cam.id}">
                    <label class="form-check-label">AI detection</label>
                  </div>
                </div>
              </div>
            </div>
          </div>
        `).join('');

        // Load saved configs
        this.selectedCameras.forEach(cam => {
          const saved = this.cameraConfigs[cam.id];
          if (saved) {
            document.querySelectorAll(`[data-cam="${cam.id}"]`).forEach(el => {
              if (saved[el.name] !== undefined) {
                if (el.type === 'checkbox') el.checked = saved[el.name];
                else el.value = saved[el.name];
              }
            });
          }
        });
      },

      // Step 6: Audio Devices
      async loadAudioDevices() {
        // Audio device enumeration would go here
        // For now, just show the form
      },

      // Step 11: Summary
      async loadSummary() {
        const container = document.getElementById('summaryContainer');
        const data = this.stepData;

        let html = '<div class="row g-3">';

        // Admin
        if (data[2]) {
          html += `
            <div class="col-md-6"><div class="card"><div class="card-header">Admin Account</div><div class="card-body">
              <p class="mb-1"><strong>Username:</strong> ${data[2].username}</p>
              <p class="mb-0"><strong>Dashboard:</strong> ${data[2].lanUrl}</p>
            </div></div></div>
          `;
        }

        // Network
        if (data[3]) {
          html += `
            <div class="col-md-6"><div class="card"><div class="card-header">Network</div><div class="card-body">
              <p class="mb-1"><strong>Address:</strong> ${data[3].host}:${data[3].port}</p>
              <p class="mb-0"><strong>HTTPS:</strong> ${data[3].tls_enabled ? 'Enabled' : 'Disabled'}</p>
            </div></div></div>
          `;
        }

        // Cameras
        if (data[4] && data[4].cameras) {
          html += `
            <div class="col-12"><div class="card"><div class="card-header">Cameras (${data[4].cameras.length})</div><div class="card-body">
              <ul class="list-unstyled mb-0">
          `;
          data[4].cameras.forEach(c => {
            html += `<li><strong>${c.name}</strong> (${c.type}) - ${c.source} [${c.width}x${c.height}@${c.fps}fps]</li>`;
          });
          html += '</ul></div></div></div>';
        }

        // Recording
        if (data[7]) {
          html += `
            <div class="col-md-6"><div class="card"><div class="card-header">Recording</div><div class="card-body">
              <p class="mb-1"><strong>Mode:</strong> ${data[7].rec_mode}</p>
              <p class="mb-1"><strong>FPS:</strong> ${data[7].rec_fps}</p>
              <p class="mb-1"><strong>Segment:</strong> ${data[7].segment_min} min</p>
              <p class="mb-1"><strong>Retention:</strong> ${data[7].retention_days} days</p>
              <p class="mb-0"><strong>Max storage:</strong> ${data[7].max_storage} GB</p>
            </div></div></div>
          `;
        }

        // Motion
        if (data[8]) {
          html += `
            <div class="col-md-6"><div class="card"><div class="card-header">Motion & AI</div><div class="card-body">
              <p class="mb-1"><strong>Motion:</strong> ${data[8].motion_enabled ? 'Enabled' : 'Disabled'}</p>
              <p class="mb-1"><strong>Sensitivity:</strong> ${data[8].motion_sensitivity}</p>
              <p class="mb-1"><strong>AI Detection:</strong> ${data[8].ai_enabled ? 'Enabled' : 'Disabled'}</p>
              <p class="mb-0"><strong>AI Model:</strong> ${data[8].ai_model}</p>
            </div></div></div>
          `;
        }

        // Alerts
        if (data[9]) {
          const alerts = [];
          if (data[9].telegram_enabled) alerts.push('Telegram');
          if (data[9].email_enabled) alerts.push('Email');
          if (data[9].webhook_enabled) alerts.push('Webhook');
          html += `
            <div class="col-md-6"><div class="card"><div class="card-header">Alerts</div><div class="card-body">
              <p class="mb-0"><strong>Channels:</strong> ${alerts.length ? alerts.join(', ') : 'None'}</p>
            </div></div></div>
          `;
        }

        // Backup
        if (data[10] && data[10].backup_enabled) {
          html += `
            <div class="col-md-6"><div class="card"><div class="card-header">Cloud Backup</div><div class="card-body">
              <p class="mb-1"><strong>Type:</strong> ${data[10].backup_type?.toUpperCase()}</p>
              <p class="mb-1"><strong>Schedule:</strong> ${data[10].backup_schedule}</p>
              <p class="mb-0"><strong>Events only:</strong> ${data[10].backup_events_only ? 'Yes' : 'No'}</p>
            </div></div></div>
          `;
        }

        html += '</div>';
        container.innerHTML = html;
      },

      async finish() {
        this.isLoading = true;
        document.getElementById('btnFinish').disabled = true;
        document.getElementById('btnFinish').innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span>Applying...';

        try {
          if (!this.setupToken) {
            const tokenInput = document.getElementById('token');
            if (tokenInput) this.setupToken = tokenInput.value.trim();
          }
          // Submit every step (re-submission is allowed) so the server has
          // the full configuration before applying it.
          for (let i = 1; i <= this.totalSteps; i++) {
            if (!this.stepData[i]) this.saveStepData(i);
            await this.submitStep(i);
          }

          const res = await this.api('/wizard/complete', { method: 'POST' });
          if (res.ok) {
            try { sessionStorage.removeItem('setup_token'); } catch (e) { /* ignore */ }
            window.location.href = res.redirect || '/dashboard';
          } else {
            throw new Error(res.error || 'Setup failed');
          }
        } catch (e) {
          this.showAlert(`Setup failed: ${e.message}`);
          this.isLoading = false;
          document.getElementById('btnFinish').disabled = false;
          document.getElementById('btnFinish').innerHTML = '<i class="bi bi-check-circle me-1"></i> Apply & Start Server';
        }
      },
};

window.wizardState = wizard;

document.addEventListener('DOMContentLoaded', () => {
  // Restore the setup token after a reload only if the server confirms it is
  // still the current token.  Old tokens from a previous installation are
  // discarded (see validateSetupToken).
  wizard.validateSetupToken();

  // Password strength meter
  const passwordInput = document.getElementById('password');
  if (passwordInput) {
    passwordInput.addEventListener('input', () => {
      const meter = document.getElementById('passwordMeter');
      const label = document.getElementById('passwordMeterLabel');
      const val = passwordInput.value;
      let strength = 0;
      if (val.length >= 10) strength++;
      if (/[a-z]/.test(val) && /[A-Z]/.test(val)) strength++;
      if (/[0-9]/.test(val)) strength++;
      if (/[^a-zA-Z0-9]/.test(val)) strength++;

      meter.className = 'password-meter';
      if (strength === 1) { meter.classList.add('weak'); label.textContent = 'Weak'; }
      else if (strength === 2) { meter.classList.add('fair'); label.textContent = 'Fair'; }
      else if (strength === 3) { meter.classList.add('good'); label.textContent = 'Good'; }
      else if (strength >= 4) { meter.classList.add('strong'); label.textContent = 'Strong'; }
      else { label.textContent = 'Password strength'; }
    });
  }

  // Toggle password visibility
  document.querySelectorAll('[data-toggle-password]').forEach(btn => {
    btn.addEventListener('click', () => {
      const target = document.getElementById(btn.dataset.togglePassword);
      if (target) {
        target.type = target.type === 'password' ? 'text' : 'password';
        btn.querySelector('i').classList.toggle('bi-eye');
        btn.querySelector('i').classList.toggle('bi-eye-slash');
      }
    });
  });

  // Copy token path
  const copyBtn = document.getElementById('copyTokenPath');
  if (copyBtn) {
    copyBtn.addEventListener('click', () => {
      const path = document.getElementById('tokenPath').textContent;
      navigator.clipboard.writeText(path);
      copyBtn.innerHTML = '<i class="bi bi-check"></i>';
      setTimeout(() => copyBtn.innerHTML = '<i class="bi bi-copy"></i>', 1500);
    });
  }

  // TLS fields toggle
  const tlsCheck = document.getElementById('tls_enabled');
  if (tlsCheck) {
    tlsCheck.addEventListener('change', () => {
      document.getElementById('tlsFields').classList.toggle('d-none', !tlsCheck.checked);
    });
  }

  // Audio fields toggle
  const audioCheck = document.getElementById('audio_enabled');
  if (audioCheck) {
    audioCheck.addEventListener('change', () => {
      document.getElementById('audioFields').classList.toggle('d-none', !audioCheck.checked);
    });
  }

  // Alert fields toggles
  ['telegram_enabled', 'email_enabled', 'webhook_enabled'].forEach(id => {
    const el = document.getElementById(id);
    if (el) {
      el.addEventListener('change', () => {
        document.getElementById(`${id.replace('_enabled', '')}Fields`).classList.toggle('d-none', !el.checked);
      });
    }
  });

  // AI fields toggle
  const aiCheck = document.getElementById('ai_enabled');
  if (aiCheck) {
    aiCheck.addEventListener('change', () => {
      document.getElementById('aiFields').classList.toggle('d-none', !aiCheck.checked);
    });
  }

  // Backup fields toggle
  const backupCheck = document.getElementById('backup_enabled');
  if (backupCheck) {
    backupCheck.addEventListener('change', () => {
      document.getElementById('backupFields').classList.toggle('d-none', !backupCheck.checked);
    });
  }

  // Backup type change
  const backupType = document.getElementById('backup_type');
  if (backupType) {
    backupType.addEventListener('change', () => {
      ['s3Fields', 'ftpFields', 'webdavFields'].forEach(id => {
        document.getElementById(id).classList.add('d-none');
      });
      document.getElementById(`${backupType.value}Fields`)?.classList.remove('d-none');
    });
  }

  // Motion fields toggle
  const motionCheck = document.getElementById('motion_enabled');
  if (motionCheck) {
    motionCheck.addEventListener('change', () => {
      document.getElementById('motionFields').classList.toggle('d-none', !motionCheck.checked);
    });
  }

  // Slider value displays
  document.querySelectorAll('input[type="range"]').forEach(slider => {
    const valEl = document.getElementById(`${slider.id}Val`);
    if (valEl) {
      slider.addEventListener('input', () => {
        valEl.textContent = parseFloat(slider.value).toFixed(slider.step === '0.05' ? 2 : 0);
      });
    }
  });

  // Camera card selection (event delegation keeps CSP happy and survives
  // re-rendering the discovered-camera list).
  const discoveredContainer = document.getElementById('discoveredCameras');
  if (discoveredContainer) {
    discoveredContainer.addEventListener('click', event => {
      const card = event.target.closest('[data-cam-id]');
      if (card) wizard.toggleCamera(card.dataset.camId);
    });
    discoveredContainer.addEventListener('keydown', event => {
      if (event.key !== 'Enter' && event.key !== ' ') return;
      const card = event.target.closest('[data-cam-id]');
      if (!card) return;
      event.preventDefault();
      wizard.toggleCamera(card.dataset.camId);
    });
  }

  // Camera discovery buttons
  const btnDiscoverLocal = document.getElementById('btnDiscoverLocal');
  if (btnDiscoverLocal) {
    btnDiscoverLocal.addEventListener('click', () => wizard.discoverLocal());
  }
  const btnDiscoverOnvif = document.getElementById('btnDiscoverOnvif');
  if (btnDiscoverOnvif) {
    btnDiscoverOnvif.addEventListener('click', () => wizard.discoverOnvif());
  }
  const btnAddManual = document.getElementById('btnAddManual');
  if (btnAddManual) {
    btnAddManual.addEventListener('click', () => wizard.showManualForm());
  }
  const btnAddManualCamera = document.getElementById('btnAddManualCamera');
  if (btnAddManualCamera) {
    btnAddManualCamera.addEventListener('click', () => wizard.addManualCamera());
  }

  // Navigation buttons
  document.getElementById('btnNext')?.addEventListener('click', () => wizard.next());
  document.getElementById('btnPrev')?.addEventListener('click', () => wizard.prev());
  document.getElementById('btnFinish')?.addEventListener('click', () => wizard.finish());

  // Save camera configs on change
  document.addEventListener('change', e => {
    if (e.target.matches('[data-cam]')) {
      const camId = e.target.dataset.cam;
      if (!wizard.cameraConfigs[camId]) {
        wizard.cameraConfigs[camId] = {};
      }
      if (e.target.type === 'checkbox') {
        wizard.cameraConfigs[camId][e.target.name] = e.target.checked;
      } else {
        wizard.cameraConfigs[camId][e.target.name] = e.target.value;
      }
    }
  });
});