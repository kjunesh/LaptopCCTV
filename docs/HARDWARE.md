# Hardware notes

This page covers choosing and validating a laptop, webcam, microphone, storage
and network for Lycandrone Server. The application is hardware-neutral, but
USB bandwidth, driver behavior and Windows Session 0 have a large effect on
reliability.

## Laptop

| Component | Minimum | Recommended |
| --- | --- | --- |
| OS | Windows 10 22H2 or Windows 11, 64-bit | Current Windows 11 |
| CPU | Dual-core x86-64 | Quad-core with AVX2, 2018 or newer |
| RAM | 4 GB (test run only) | 8-16 GB; 32 GB for four HD cameras with AI |
| Disk | 20 GB free plus recording space | SSD for OS/database, HDD or external USB 3 drive for recordings |
| Network | 100 Mbit Ethernet or Wi-Fi 5 | Gigabit Ethernet |
| Power | Stay plugged in | Disable sleep; use a UPS |

The CPU does software H.264 encoding. A modern quad-core handles 720p at 15 fps
comfortably; 1080p at 25 fps plus multiple viewers may use 30-60% of one core.
Check **System → CPU** after a day of real use.

### Scalability

A 4 GB laptop is enough for a **test run** (one camera, guard with a small
model), not for a production setup. The app has no fixed camera or model limit
beyond the four camera slots, and uses whatever the machine offers:

| RAM | CPU | Comfortable workload |
| --- | --- | --- |
| 4 GB | Dual-core | Test run: 1 camera at 720p, guard idle, VLM on demand with a 1024 context |
| 8 GB | Quad-core | 2 cameras at 720p, guard + WhatsApp bridge, VLM patrol every 30 min |
| 16 GB | 6-8 cores | 3-4 cameras at 1080p, continuous recording, guard chat + VLM, shorter patrol intervals |
| 32 GB+ | 8+ cores | 4 cameras at 1080p/4K, multiple live viewers, AI summary on, larger chat model, frequent patrols |

Practical tuning as hardware grows:

- Raise `recording.fps`, resolution and JPEG quality per camera.
- Lower `LYCAN_GUARD_VLM_PATROL_INTERVAL` (default 1800 s) for more AI passes.
- Increase `LYCAN_GUARD_VLM_IDLE` so the vision model stays loaded.
- Use a larger chat model (`LYCAN_LLAMA_MODEL_PATH`) for better phrasing.
- Keep one camera per USB controller and prefer MJPG for high resolutions.

More cameras and AI passes cost CPU and RAM roughly linearly; disk is the
other limit - use the storage estimate on the Recording page before enabling
continuous recording.

### Power and thermal settings

Run the laptop as an appliance:

```powershell
powercfg /change standby-timeout-ac 0
powercfg /change hibernate-timeout-ac 0
powercfg /change monitor-timeout-ac 10
powercfg /change disk-timeout-ac 0
```

- Set the lid to **do nothing** when plugged in, or keep the laptop open with
  ventilation.
- Disable **Fast Startup** if the camera does not reopen after a shutdown:
  Control Panel → Power Options → Choose what the power buttons do.
- Do not put the laptop in a closed bag. Thermal throttling causes dropped
  frames and camera timeouts.
- A UPS prevents database corruption and half-written recordings during power
  loss. SQLite is resilient, but sudden power loss can still leave stale rows.
- Consider removing the battery from an old laptop only if the model supports
  it; otherwise leave it as a built-in UPS.

## Webcam

- **Built-in webcam:** convenient, but often fixed-focus and mounted at a poor
  angle. Test low-light performance.
- **USB UVC webcam:** preferred. Look for manual focus, a privacy shutter and
  Windows Hello-free drivers.
- **Resolution:** 720p is the sweet spot for a laptop. 1080p is useful for a
  doorway or license plates, but doubles encoding and storage cost.
- **Frame rate:** 15 fps is enough for most security use. 25-30 fps helps with
  fast movement but costs CPU and bandwidth.
- **Field of view:** 70-90° covers a room; 100°+ distorts faces at the edges.
- **Low light:** a small sensor produces noisy frames and false motion. Add
  controlled lighting or choose a camera with a larger sensor; IR helps only if
  you accept monochrome night video.
- **Privacy:** use a shutter or unplug the camera when not needed. The app cannot
  physically disable a camera.

### USB bandwidth

A single 1080p MJPG camera is usually fine on USB 3. Avoid:

- unpowered hubs;
- mixing a camera and an external recording drive on the same USB 2 controller;
- long/thin cables;
- several high-resolution cameras on one controller.

If the camera drops frames or disappears, try another port (prefer rear USB 3
ports directly on the laptop) and set `camera.fourcc` to `MJPG`. MJPG uses less
USB bandwidth than uncompressed YUY2 at the same resolution.

### Camera settings

Start with:

```json
{
  "camera": {
    "source": "0",
    "backend": "auto",
    "width": 1280,
    "height": 720,
    "fps": 15,
    "fourcc": "MJPG",
    "stream_fps": 10,
    "jpeg_quality": 70
  }
}
```

If the camera does not open:

1. Close the Windows Camera app, Teams, Zoom and any browser tab using the
   camera. Windows usually allows only one process to capture at a time.
2. Try `backend: "dshow"` for older USB cameras and `backend: "msmf"` for modern
   built-in cameras.
3. Try `source: "1"` if another device occupies index 0.
4. Check **System → Camera** for `online`, `error`, `frames_read` and
   `reconnects`.
5. Use `simulator` to confirm the rest of the pipeline while troubleshooting
   hardware.

Network cameras: use the ONVIF panel in **Settings → Camera** to discover a
camera, read its media profiles and assign a stream to a camera slot. The
dashboard stores the resolved RTSP URL (with credentials) in `source`; the URL
is stored in the database and displayed in the settings API, so prefer a
camera account limited to streaming. You can also paste an RTSP URL such as
`rtsp://user:pass@192.168.1.50:554/stream1` directly. PTZ is not exposed.

### Using multiple cameras

Up to four cameras can run together. Each enabled camera records, detects motion
and appears in Live view; live audio and talkback stay with the primary camera:

```json
{
  "camera": { "source": "2", "backend": "dshow", "width": 1280, "height": 720, "fps": 15 },
  "secondary_camera": {
    "enabled": true,
    "name": "Laptop Webcam",
    "source": "0",
    "backend": "dshow",
    "width": 1280,
    "height": 720,
    "fps": 10,
    "stream_fps": 8,
    "fourcc": "MJPG"
  }
}
```

Camera 3 and Camera 4 use `cameras.camera3` and `cameras.camera4` in the same
settings map and can be enabled in **Settings → Camera**.

- Use device indexes reported by DirectShow/OpenCV; they are not always the
  same as the Windows Camera app order. Try `0`, `1`, `2`, ... until each
  camera opens. A virtual camera (for example OBS or TranScreen) may occupy an
  index too.
- All enabled cameras must use different sources. The settings API rejects
  enabling two cameras with the same source.
- Every open camera consumes USB bandwidth and CPU. Two 720p MJPG feeds at
  10-15 fps are usually fine on USB 3; four 1080p feeds may not be.
- Each camera has its own recorder and motion events. Live audio and talkback
  remain with the primary camera.
- If a configured source is missing, auto-fallback will not silently take over
  a device already used by another enabled camera; such a camera stays offline
  with an error until you select a different source.
- The Windows Camera app, Teams or a browser tab can hold a camera open and
  prevent the service from using it. Close them before starting the service.

### Low-light and night vision

The **Camera → Low-light / night vision** controls apply adaptive enhancement
to the live view, snapshots and recordings. It is software, not a different
sensor:

- `night_vision_enabled` turns the enhancement on.
- `night_vision_mode` is `auto` (colour with denoised chroma), `mono` or
  `green`.
- `night_vision_strength` (0-100) controls how much shadows are lifted.
- `night_vision_threshold` (0-120) is the average scene brightness below which
  the boost fades in. Around 50 suits a dim room.

The processor measures scene brightness first. It stays idle in a bright room,
fades in as the scene darkens, and deliberately does not amplify a frame with no
usable signal. The settings page reports **Too dark — add light** instead of
turning sensor noise into a bright grey image. When the scene is dim try
`mono`, a strength of 60-80 and a threshold of 50-70. The built-in **Night
Vision** profile applies those values.

A frame whose average brightness is below roughly 5/255 contains almost no
recoverable detail. Add a visible-light lamp or move the camera to a lit area.
This is the cheapest and most effective fix.

#### Logitech C920 and infrared

The C920 (including the HD Pro Webcam C920, USB `046D:082D`) has a permanent
IR-cut filter and no IR illuminator. An 850 nm or 940 nm IR lamp will therefore
not make it see in the dark. Its RightLight 2 processing can improve a dim
visible-light scene, but it cannot create detail in a pitch-black room.

True IR night vision requires either:

- a camera with the IR-cut filter removed (or a dedicated night-vision camera),
  plus an IR illuminator; or
- a visible-light lamp that keeps the scene above the noise floor.

Do not remove the C920 filter unless you accept losing normal colour video and
possibly damaging the camera. A separate IR-capable camera is the practical
choice.

## Microphone

- Any Windows capture device works if `sounddevice` can open it.
- A USB microphone or a webcam microphone is usually more reliable than a
  laptop array with vendor audio effects.
- Disable Windows audio enhancements and "allow applications to take exclusive
  control" if capture fails.
- Set the input level so normal speech peaks around -12 to -6 dBFS. Avoid
  clipping; the app also offers -20 to +20 dB software gain.
- Audio is mono 16 kHz. This is intentional for voice and keeps recordings
  small; it is not hi-fi.
- The live stream sends raw PCM over WebSocket, so audio adds about 32 KB/s per
  listener (16 kHz × 2 bytes).
- If the service cannot see the microphone, see
  [SERVICE.md](SERVICE.md#service-account-and-session-0).

Test with:

```powershell
.venv\Scripts\python.exe -m sounddevice
```

The command lists devices. Use the exact name or index in
`audio.device`. The dashboard **Settings → Audio** also lists devices reported
by the running process.

## Storage

### Sizing

Motion mode with a 50 GB quota and 14-day retention is a sensible default.
Continuous 720p at 15 fps typically uses 7-15 GB/day, so 14 days needs
100-210 GB. Use the estimates in [RECORDING.md](RECORDING.md#storage-planning).

- Keep the database on the internal SSD.
- Put recordings on a separate physical disk if possible. Continuous writes and
  playback on the same laptop drive cause contention.
- External USB drives must not sleep. Disable selective suspend for the USB
  root hub and set the drive's power policy to "Better performance" if needed.
- NTFS is required for the data directory. Do not use a network share for
  SQLite; recordings on a share are not supported by the path-safety checks.
- Monitor free space under **System → Disk**. Retention keeps 1.5 GB free
  minimum, but Windows updates and logs need room too.
- Test a restore from backup before you rely on it.

## Network

- Prefer wired Ethernet for the laptop. Wi-Fi power saving can add latency and
  drop WebSocket frames.
- Give the laptop a DHCP reservation so the LAN URL is stable.
- A 720p low-profile stream is roughly 0.3-0.8 Mbit/s; the high profile is
  roughly 1-4 Mbit/s per viewer. Audio adds ~0.26 Mbit/s per listener.
- Multiple viewers multiply outbound bandwidth; the hub drops stale frames
  rather than buffering unboundedly.
- For remote access, a VPN is better than exposing the dashboard. See
  [REMOTE_ACCESS.md](REMOTE_ACCESS.md).
- If the router uses CGNAT, port forwarding will not work; use a VPN or a
  tunnel.

## Windows service and Session 0

This is the most common hardware surprise. Services run in Session 0 without an
interactive desktop. Some camera/microphone drivers are session-bound and return
no frames when opened by a service. Test both modes:

```powershell
# Console mode while signed in
.\.venv\Scripts\python.exe backend\run.py

# Service mode
.\service\install_service.bat
```

If console works and service does not, the driver is session-bound. Options are
a dedicated service account, a scheduled task at logon, an RTSP camera, or
running the console app on a logged-in session. See
[SERVICE.md](SERVICE.md#service-account-and-session-0).

## Validation checklist

Before relying on the installation:

- [ ] Camera opens within 10 seconds and `frames_read` increases.
- [ ] Live view runs for 30 minutes without freezing; CPU and memory are stable.
- [ ] Audio is in sync in the live view and in a recorded MP4.
- [ ] Motion at the far edge of the scene triggers an event at the chosen
      sensitivity.
- [ ] A recording plays in the browser **and** in VLC with audio.
- [ ] A file survives a service restart and is still listed.
- [ ] Retention deletes a test file past its age/quota.
- [ ] Telegram/email test arrives with a real snapshot.
- [ ] LAN access works from a phone; remote access works through the chosen
      method.
- [ ] The laptop survives a reboot and the service/dashboard returns without a
      login.
- [ ] Power loss during recording does not corrupt the database (stale rows are
      marked failed; old files remain playable).
- [ ] Backups restore on a clean machine.

## Hardware troubleshooting quick table

| Symptom | Likely cause | Try |
| --- | --- | --- |
| Camera not found | In use by another app, wrong index/backend | Close other apps, try `1`, `dshow`, `msmf` |
| Low FPS / stutter | USB 2, Wi-Fi, CPU, YUY2 | Use MJPG, USB 3, wired Ethernet, lower resolution |
| Green/pink frames | Driver/format issue | Change `fourcc` or backend; update driver |
| Camera disappears after sleep | USB selective suspend | Disable USB power saving; prevent sleep |
| No microphone | Device busy, privacy setting, Session 0 | Check Windows privacy, close apps, test console mode |
| Audio drift | Device clock mismatch | Use a stable device; finalizer trims to `-shortest` |
| Disk fills | Continuous mode, long retention, other data | Lower quota/retention, check snapshots/logs |
| Recording choppy | Slow disk or CPU | Record to another disk, lower FPS/resolution |
| WebSocket disconnects | Wi-Fi roaming, proxy timeout | Wired connection, proxy read timeout, reconnect log |
| Remote video freezes | Upload bandwidth or proxy buffering | Lower profile, disable proxy buffering, check uplink |

For software-level issues see [TROUBLESHOOTING.md](TROUBLESHOOTING.md).
