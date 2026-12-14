# Recording and retention

The recorder writes standard MP4 files with H.264 video and, when configured,
AAC-LC audio. It runs in background threads so camera capture and the live view
are not blocked by disk I/O.

## Recording modes

| Mode | Video files | Motion events | Typical use |
| --- | --- | --- | --- |
| `off` | No | Yes, with snapshots | Privacy or low-disk installations that only need event alerts |
| `motion` | One file per motion event | Yes, linked to the file | Default; economical for a home camera |
| `continuous` | Back-to-back segments | Yes, linked to the current segment | Evidence retention where gaps are unacceptable |

Change the mode under **Settings → Recording**. A mode change closes the
current session and applies immediately.

### Continuous recording timer

**Settings → Recording → Continuous recording timer** adds a daily window. Set
the start and end times, choose what mode applies outside the window (motion
detection or no video files), pick the camera timezone, and save. Two schedules
are created automatically:

- `recording_timer_start` — switches the recorder to `continuous`.
- `recording_timer_end` — switches it to the chosen outside-window mode.

The switch is a runtime override: it changes the active recorder mode on the
next processed frame but does **not** overwrite the base `recording.mode` in
settings. That means an unrelated settings save or a service restart returns to
the base mode until the next scheduled trigger. An end time earlier than the
start time (for example 18:00 to 06:00) runs past midnight. Times use the
configured IANA timezone, so daylight saving changes are handled correctly.

If APScheduler is unavailable, schedules are silently disabled. Use the System
page logs to confirm the schedule manager started.

### Storage estimate

The Recording page estimates daily storage with the standard surveillance
formula: `GB/day ≈ bitrate (Mbps) × 10.8 × cameras × hours/24`. Enter the
average H.264 bitrate for one camera (2 Mbps is a reasonable starting point),
and the page shows GB/day, the space needed for the retention period, and
whether the configured storage cap will last. Event/motion recording uses less
than the continuous estimate because it records only part of each day.

### Motion mode

1. The motion detector evaluates frames at up to 10 checks per second.
2. When `consecutive_frames` exceed the pixel threshold and the changed area is
   at least `min_area_percent`, an event starts.
3. A new MP4 session starts on the triggering frame. A JPEG snapshot is saved
   and linked to the event.
4. Recording continues while motion is active and for `post_roll_seconds`
   after it stops (default 5 s).
5. The file is finalized and linked to the event. A cooldown
   (`cooldown_seconds`, default 10 s) prevents a burst of separate events.

This version starts at the triggering frame; it does not keep a pre-event video
buffer. If you need footage from before detection, use continuous mode or
trigger recording from an external source.

### Continuous mode

- A new file is created at startup and every `segment_minutes` (default 10,
  minimum 1).
- Motion events are still detected and linked to the currently open segment,
  but they do not create separate video files.
- A segment may be slightly longer than the configured length because the
  boundary is checked on the next camera frame.
- On shutdown, the open segment is finalized.

### Events-only mode

With `mode: "off"` the recorder still runs motion detection, writes snapshots
and creates motion-event rows. Alerts and the Events page work normally; only
video files are skipped.

## Files and folders

```text
<data_dir>/
├─ recordings/
│  └─ 2026-11-02/
│     ├─ 2026-11-02_22-01-17_motion_9acb.mp4
│     └─ 2026-11-02_22-01-35_motion_27db.mp4
├─ snapshots/
│  ├─ recordings/2026-11-02/<stem>.jpg   # poster image for a recording
│  └─ events/2026-11-02/<stem>.jpg      # motion event snapshot
├─ temp/recording/                       # in-progress video and WAV sidecars
└─ database/laptop_cctv.db
```

- Timestamps in filenames are **local time**. Database timestamps are UTC and
  are displayed in local time by the dashboard.
- The suffix `_motion_` or `_continuous_` plus a 4-character random token keeps
  names unique.
- Snapshots are resized to at most 960 px wide and encoded at JPEG quality 85.
- `recording.directory` can move recordings to a relative subdirectory such as
  `archive/recordings`. Absolute paths and `..` are rejected.

## Encoding pipeline

```text
camera frame ──► recorder queue ──► ffmpeg (rawvideo → libx264) ──► temp MP4
      │                                                              │
      └── audio thread ──► WAV sidecar ──► finalizer ──► AAC mux ────┤
                                                                     ▼
                                                        recordings/<date>/*.mp4
```

- **Video:** ffmpeg `libx264`, `veryfast`, CRF 23, yuv420p, `+faststart` for
  progressive playback.
- **Audio:** 16 kHz mono PCM16 captured by `sounddevice`, written to a WAV
  sidecar, then encoded as AAC-LC at 64 kbit/s and muxed with `-shortest`.
- **Fallback:** if ffmpeg is unavailable, the recorder tries OpenCV `mp4v`,
  then MJPEG AVI. Audio is not muxed in the OpenCV fallback.
- **Writer queue:** 32 frames. If the disk cannot keep up, frames are dropped
  and the count appears in the status/log. Audio stays synchronized because the
  final mux trims to the shorter stream.

The bundled `imageio-ffmpeg` binary is preferred automatically; a system
`ffmpeg` on PATH is used if it provides `libx264`. Override with the
`LAPTOP_CCTV_FFMPEG` environment variable.

## Audio

Enable audio in **Settings → Audio**, choose the input device and set gain.
`record` controls inclusion in new recordings; `live_enabled` controls the live
WebSocket. Existing files are not changed.

If the microphone is busy, missing or denied to the Windows service, audio
capture fails while video continues. Check `audio` status under **System** and
the `laptopcctv.audio` log entries. Session 0 device access can affect the
service; see [SERVICE.md](SERVICE.md#service-account-and-session-0).

## Retention

A background worker runs about 20 seconds after startup and then every 30
minutes. It enforces four rules:

1. **Age:** delete ready/failed recordings older than `retention_days`
   (default 14, minimum 1).
2. **Quota:** while total ready-recording bytes exceed 90% of
   `max_storage_gb`, delete the oldest files.
3. **Low disk:** if free space on the data volume is below 1.5 GB, delete the
   oldest files until free space reaches 2.5 GB (or no files remain).
4. **Event age:** delete motion-event rows and snapshots older than
   `event_retention_days` (default 90).

It also removes temp files older than 24 hours, empty recording date folders,
expired sessions and old login attempts. Records stuck in `recording` or
`processing` for more than six hours are marked `failed` (unclean shutdown).

Retention logs a summary when it deletes anything. You can trigger it manually
with **System → Run cleanup** or:

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8080/api/system/cleanup `
  -Headers @{ "X-CSRF-Token" = $csrf } -WebSession $session
```

Retention does not run while a file is locked by playback on Windows; it logs a
warning and retries on the next pass.

## Storage planning

Estimate with:

```text
GB per day ≈ bitrate_Mbps × 10.8
```

| Quality | Approx. bitrate | Per hour | Per day | 14 days |
| --- | --- | --- | --- | --- |
| 720p, 12 fps, low motion | 0.3-0.7 Mbit/s | 0.15-0.3 GB | 3.5-7 GB | 50-100 GB |
| 720p, 15 fps, typical | 0.7-1.5 Mbit/s | 0.3-0.7 GB | 7-15 GB | 100-210 GB |
| 1080p, 15 fps, typical | 1.5-3 Mbit/s | 0.7-1.4 GB | 16-32 GB | 225-450 GB |
| 1080p, 25 fps, busy scene | 3-6 Mbit/s | 1.4-2.7 GB | 32-65 GB | 450-900 GB |

Motion mode uses far less because it records only events. Start with the default
50 GB quota and 14-day retention, then adjust after a week of real usage. Keep
at least 10-15% of the disk free for Windows, the database and temp files.

## Viewing and exporting

- **Recordings** lists files with a thumbnail, start time, duration, size, mode
  and status.
- **Play** streams the MP4 with HTTP range support and synchronized audio.
- **Download** saves the original file. Use it for evidence export; the browser
  player is not a forensic tool.
- **Events** links each motion event to its snapshot and recording when one
  exists.
- Deletion removes the database row, the video and the thumbnail. It cannot be
  undone. Batch delete is available to administrators.

Recording files are standard MP4/H.264 and play in VLC, Windows Media Player,
phones and most editors. Files from the OpenCV fallback may use MP4V or MJPEG
and are less portable.

## Backups

Stop the service or use a volume snapshot, then copy the whole `data_dir`.
Copying an open SQLite database without its `-wal` and `-shm` files can produce
an inconsistent backup. For a live database, use SQLite's backup command:

```powershell
sqlite3 C:\ProgramData\LaptopCCTV\database\laptop_cctv.db ".backup 'D:\backup\laptop_cctv.db'"
```

Recordings can be copied while the service runs, but files still in
`temp\recording` or with status `recording`/`processing` are incomplete.

## Troubleshooting recording

| Symptom | Check |
| --- | --- |
| No files in motion mode | Motion is enabled, sensitivity/area are low enough, the scene actually changes, and the Events page shows events. |
| Status stuck on `recording` | The writer or finalizer may be blocked; check `app.log` and disk space. Stale rows are failed after six hours. |
| File has no audio | Audio enabled, device selected, `record` true, microphone not in use, service account has device access. Check the `has_audio` flag. |
| Playback has no audio but file does | Browser codec support; try Edge/Chrome or download and use VLC. |
| `ffmpeg` errors | Check **System** for the ffmpeg path, run it with `-encoders`, and inspect `app.log`. |
| Disk fills despite quota | Quota covers recordings only, not snapshots/logs/database; low-disk cleanup needs free space to delete files. Check other data. |
| Cleanup deletes too much | `max_storage_gb` is a hard cap at 90%; increase it or shorten retention deliberately. |
| Files are huge | Lower recording FPS, use motion mode, lower camera resolution, or increase the CRF/quality tradeoff in a future build (not exposed in the UI). |
| Old event has no video | Expected in motion mode if the file was deleted by retention; event retention is separate (90 days by default). |

See [TROUBLESHOOTING.md](TROUBLESHOOTING.md) for general diagnostics.
