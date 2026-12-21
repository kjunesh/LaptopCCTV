# Install Lycan Guard and WhatsApp alerts

This guide deploys the optional AI guard and its WhatsApp alert bridge on a
Windows laptop that already runs (or will run) Lycandrone Server. It covers the
full stack:

```text
Lycandrone Server (this app, port 8080)
        │  camera API + guard proxy
        ▼
Lycan Guard  (127.0.0.1:8090 control API, llama.cpp models)
        │  POST /api/guard/alert
        ▼
Alert service ──► WhatsApp bridge (127.0.0.1:5678) ──► your WhatsApp
              ──► Telegram / email
```

Everything stays on the machine. No cloud AI is used.

## 1. Requirements

| Component | Requirement |
| --- | --- |
| OS | Windows 10 or 11, 64-bit |
| RAM | 4 GB for a test run (8 GB recommended, 16 GB+ for four cameras with AI) |
| Disk | ~4 GB for the guard (models + Python environment) |
| Python | 3.11+ (3.12 recommended) for the guard environment |
| Node.js | 20+ (only for the WhatsApp bridge) |
| Lycandrone Server | Installed from [Releases](https://github.com/kjunesh/LaptopCCTV/releases/latest) |
| Camera | At least one working camera in Lycandrone |

The guard is designed to run beside the CCTV service on the same laptop,
including low-memory 4 GB hosts for a test run. CPU-only inference is
expected; a GPU is not required. With more RAM and CPU you can enable more
cameras, keep the vision model loaded longer and shorten the patrol interval -
see [HARDWARE.md](HARDWARE.md#scalability) for sizing.

## 2. Install Lycandrone Server first

Run `Lycandrone-Server-Setup-3.0.0.exe` and complete the setup wizard. Then:

1. Open **Settings → Camera** and confirm your camera works in Live view.
2. Note the administrator username and password - the guard signs in to the
   dashboard API with them.
3. Keep the dashboard on HTTPS (or `http://127.0.0.1:8080` locally).

## 3. Unpack the guard bundle

The bundle (`LycanGuard` folder plus `MANIFEST.json` and `SHA256SUMS.txt`) is
created by `scripts\package-guard.ps1` from a working installation. Copy it to
the new laptop and verify it:

```powershell
Get-FileHash .\LycanGuard-Setup.zip -Algorithm SHA256   # compare with the source
Expand-Archive .\LycanGuard-Setup.zip -DestinationPath C:\
```

This produces `C:\LycanGuard`. The bundle intentionally **excludes**:

- `.env` and any API keys or passwords;
- the WhatsApp session (`auth_info_baileys`) and bridge `config.json`;
- enrolled reference photos and the `.lycan` data folder;
- recorded logs.

Those are recreated on the new machine.

## 4. Install the guard environment

From an elevated PowerShell:

```powershell
cd C:\LycanGuard
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements-guard.txt
```

`requirements-guard.txt` is the slim runtime: `requests`, `openai`,
`python-dotenv`, `Pillow`, `mediapipe`, `websockets`, `numpy` and optionally
`pyttsx3` for spoken alerts. It does not install the avatar, GUI or Live2D
extras.

## 5. Models and local runtime

The bundle places these under `C:\LycanGuard`:

| Path | Purpose |
| --- | --- |
| `models\qwen2.5-0.5b-instruct-q4_k_m.gguf` | Chat / alert phrasing and guard chat |
| `models\SmolVLM2-500M-Video-Instruct-Q8_0.gguf` | GuardVision image analysis |
| `models\mmproj-SmolVLM2-500M-Video-Instruct-Q8_0.gguf` | Vision projector for the above |
| `models\yamnet.tflite` | Howl / bark audio classifier |
| `models\mobilenet_v3_small.tflite` | Dog / person image embedder |
| `tools\llama.cpp\llama-server.exe` | Local OpenAI-compatible inference server |

If you copy a bundle without models (`-SkipModels`), place the files there
manually. Keep model licences in mind when redistributing: Qwen (Apache 2.0),
SmolVLM2 (Apache 2.0), YAMNet / MobileNet (Apache 2.0) and llama.cpp (MIT).

## 6. Configure `.env`

The bundle ships `env.guard.example`. Copy and edit it:

```powershell
Copy-Item C:\LycanGuard\env.guard.example C:\LycanGuard\.env
notepad C:\LycanGuard\.env
```

Minimum configuration:

```ini
LYCAN_HOME=C:\LycanGuard
LYCAN_DATA_DIR=C:\LycanGuard\.lycan

# Local llama.cpp model
LYCAN_BACKEND=llamacpp
LYCAN_MODEL=lycan-chat
LYCAN_LLAMA_EXE=C:\LycanGuard\tools\llama.cpp\llama-server.exe
LYCAN_LLAMA_MODEL_PATH=C:\LycanGuard\models\qwen2.5-0.5b-instruct-q4_k_m.gguf

# LaptopCCTV API (same machine)
LYCAN_CCTV_ENABLED=1
LYCAN_CCTV_URL=http://127.0.0.1:8080
LYCAN_CCTV_CAMERA=primary
LYCAN_CCTV_USER=admin
LYCAN_CCTV_PASSWORD=your-dashboard-password

# Guard loop
LYCAN_GUARD_INTERVAL=60
LYCAN_GUARD_MOTION=1
LYCAN_GUARD_MOTION_CAMERAS=primary,secondary
LYCAN_GUARD_EXTERNAL_ALERTS=1
LYCAN_GUARD_LOG=C:\ProgramData\LaptopCCTV\logs\lycan-guard.log

# GuardVision (vision AI)
LYCAN_GUARD_VLM=1
LYCAN_GUARD_VLM_MODEL=C:\LycanGuard\models\SmolVLM2-500M-Video-Instruct-Q8_0.gguf
LYCAN_GUARD_VLM_MMPROJ=C:\LycanGuard\models\mmproj-SmolVLM2-500M-Video-Instruct-Q8_0.gguf
LYCAN_GUARD_VLM_IDLE=60
LYCAN_GUARD_VLM_ALERTS=1

# Howl detection
LYCAN_GUARD_HOWL=1
LYCAN_GUARD_HOWL_MODEL=C:\LycanGuard\models\yamnet.tflite
LYCAN_GUARD_HOWL_LABELS=Howl,Bark,Yip,Dog

# Dog identity
LYCAN_GUARD_DOG_IDENTITY=1
LYCAN_GUARD_DOG_EMBED_MODEL=C:\LycanGuard\models\mobilenet_v3_small.tflite
```

Notes:

- On an HTTPS dashboard use `https://` and `LYCAN_CCTV_INSECURE=1` for a
  self-signed certificate.
- The password can live in `.env` (simple) or in the DPAPI secrets store
  (safer). `.env` is excluded from the bundle for good reasons - do not commit
  it.
- The guard's log defaults to the CCTV logs folder so alerts appear in the
  **Logs** page.

## 7. Create the guard data files

```powershell
New-Item -ItemType Directory -Path C:\LycanGuard\.lycan -Force
Copy-Item C:\LycanGuard\packaging\guard-triggers.example.json C:\LycanGuard\.lycan\guard-triggers.json
```

Edit `guard-triggers.json` with your cameras and subject names. Enrolled
subjects (`dogs`, `people`) can also be managed later from the guard tab in the
dashboard.

## 8. Test the guard

Run one check in the foreground:

```powershell
cd C:\LycanGuard
.\.venv\Scripts\python.exe -m lycan guard --once
```

Expected: it prints a status line, writes `lycan-guard.log`, and exits. Common
failures:

| Message | Fix |
| --- | --- |
| CCTV login failed | Wrong `LYCAN_CCTV_USER` / `LYCAN_CCTV_PASSWORD`, or the account is locked |
| Could not reach CCTV | Service stopped, wrong URL, or plain HTTP against an HTTPS-only listener |
| Vision model files missing | Check the two GGUF paths and `mmproj` |
| No module named ... | Re-run the `pip install -r requirements-guard.txt` step in the guard venv |

## 9. Run the guard as a scheduled task

The bundle includes `packaging\guard-watchdog.ps1`. Register the guard task and
the five-minute watchdog:

```powershell
# Guard: runs at logon as your user, hidden window
$pythonw = "C:\LycanGuard\.venv\Scripts\pythonw.exe"
$action = New-ScheduledTaskAction -Execute $pythonw -Argument "-m lycan guard" -WorkingDirectory "C:\LycanGuard"
$trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit (New-TimeSpan -Seconds 0) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName "Lycan Guard" -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force
Start-ScheduledTask -TaskName "Lycan Guard"

# Watchdog: restarts the guard and the CCTV service when they are unhealthy
powershell -NoProfile -ExecutionPolicy Bypass -File C:\LycanGuard\packaging\guard-watchdog.ps1 -Install
```

Check:

```powershell
Get-ScheduledTask -TaskName "Lycan Guard","Lycan Guard Watchdog" | Select-Object TaskName, State
Get-Content C:\ProgramData\LaptopCCTV\logs\guard-watchdog.log -Tail 10
```

The guard dashboard is served at `http://127.0.0.1:8090` (loopback only) and is
proxied by the Lycandrone **Lycan Guard** tab.

## 10. WhatsApp integration

The WhatsApp bridge is a small Node.js service using
[Baileys](https://baileys.wiki/). It links to your own WhatsApp like WhatsApp
Web - no Meta business account, no templates, no fee.

### 10.1 Install Node.js

Install Node.js 20 or newer from <https://nodejs.org> (or `winget install OpenJS.NodeJS.LTS`), then reopen PowerShell.

### 10.2 Install the bridge

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File C:\LycanGuard\packaging\whatsapp-bridge\install.ps1
```

This copies the bridge to `C:\LycanGuard\whatsapp-bridge`, runs
`npm install`, registers the **Lycan WhatsApp Bridge** scheduled task (at
logon) and starts it.

### 10.3 Pair WhatsApp

1. On the CCTV host open <http://127.0.0.1:5678/>.
2. On your phone: WhatsApp → **Settings → Linked devices → Link a device** and
   scan the QR.
3. Check `http://127.0.0.1:5678/health` - it should report
   `"connected":true,"paired":true`.

### 10.4 Set the target number

Edit `C:\LycanGuard\whatsapp-bridge\config.json`:

```json
{
  "targetPhone": "+60123456789",
  "targetJid": "",
  "webhookSecret": "generate-a-long-random-string",
  "_note": "targetPhone is your WhatsApp number with country code."
}
```

Use the same `webhookSecret` in Lycandrone (next step). Generate one with:

```powershell
[Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(32)).ToLower()
```

Restart the bridge task after editing:

```powershell
Stop-ScheduledTask -TaskName "Lycan WhatsApp Bridge"
Start-ScheduledTask -TaskName "Lycan WhatsApp Bridge"
```

### 10.5 Connect Lycandrone alerts

In the dashboard: **Settings → Alerts**:

1. Enable **WhatsApp webhook**.
2. Webhook URL: `http://127.0.0.1:5678/webhook/lycandrone-motion`
3. Webhook signing secret: the same `webhookSecret`.
4. Save, then press **Send test WhatsApp webhook**.

You should receive a WhatsApp message. Guard alerts use the same channel via
`/api/guard/alert`.

### 10.6 Delivery behaviour

- The bridge is loopback-only (`127.0.0.1:5678`); do not expose it.
- Requests are HMAC-signed (`X-Lycandrone-Signature: sha256=<hmac>`).
- Lycandrone retries once on transient webhook failures (connection drops,
  timeouts, HTTP 408/425/429/5xx), so short WhatsApp reconnects do not lose an
  alert.
- Baileys occasionally logs `disconnected (408), reconnecting` - that is a
  normal reconnect and needs no action unless it never reconnects.
- If you unlink the device in WhatsApp, delete `auth_info_baileys` and scan the
  QR again.
- `auth_info_baileys` is a credential: treat it like a password and never share
  the folder.

## 11. Verification checklist

- [ ] `http://127.0.0.1:8080/healthz` returns OK.
- [ ] The **Lycan Guard** tab shows status and the guard log.
- [ ] `http://127.0.0.1:8090/health` responds (on the host).
- [ ] `http://127.0.0.1:5678/health` shows `connected: true`.
- [ ] A test WhatsApp alert arrives on your phone.
- [ ] A motion event creates a guard alert with a real, recent timestamp.
- [ ] `guard-watchdog.log` reports `guard=ok cctv=ok`.
- [ ] `Get-ScheduledTask "Lycan Guard","Lycan Guard Watchdog","Lycan WhatsApp Bridge"` shows Ready/Running.

## 12. Troubleshooting

| Symptom | Cause / fix |
| --- | --- |
| Guard tab says *unreachable* | Guard task not running; start it and check `lycan-guard.log` |
| `readonlyItem` style UI error | Update Lycandrone to the latest release |
| WhatsApp `401 invalid webhook signature` | The secret in Lycandrone and `config.json` differ |
| WhatsApp `503 WhatsApp not connected` | Bridge not paired or reconnecting; check `/health` and the QR |
| Alerts look invented / stale | Old guard build; the current one rejects template echoes and uses the server clock |
| Guard is slow or the host runs out of memory | Keep `LYCAN_GUARD_VLM_IDLE` low, use the 0.5B chat model, disable AI summaries |
| Two guard instances | Kill both `pythonw.exe -m lycan guard` processes and start the task once |

## 13. Upgrades and removal

- **Upgrade:** stop the guard task, replace the `lycan` folder and models from a
  new bundle, keep `.env`, `.lycan` and the WhatsApp session, then start the
  task again.
- **Remove:** stop and unregister the three tasks, delete `C:\LycanGuard` and
  the optional logs in `C:\ProgramData\LaptopCCTV\logs\lycan-guard.log`.
  Unlinking the WhatsApp device on your phone invalidates the bridge session.
