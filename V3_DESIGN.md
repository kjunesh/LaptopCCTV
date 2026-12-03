# Lycandrone Server v3.0 - Design Document

## Vision
Transform Lycandrone from a single-laptop CCTV into a **multi-camera, AI-powered surveillance platform** with a zero-config first-run wizard, ONVIF/RTSP camera support, and enterprise-grade features.

---

## Core Architecture Changes

### 1. Camera Abstraction Layer
```
CameraSource (abstract)
├── LocalCamera (DirectShow/MSMF/webcam)
├── IPCamera (ONVIF/RTSP/HTTP)
├── VirtualCamera (simulator/test patterns)
└── CompositeCamera (multi-stream from single device)
```

### 2. Multi-Camera Manager
- **CameraGroup**: Logical grouping (Indoor, Outdoor, Perimeter)
- **CameraProfile**: Preset configurations (Day, Night, Low-Bandwidth, Recording)
- **CameraHealthMonitor**: Auto-recovery, connectivity watchdog
- **CameraScheduler**: Per-camera recording/motion schedules

### 3. Settings Architecture v3
```json
{
  "cameras": {
    "cam_001": { "type": "local", "name": "Front Door", ... },
    "cam_002": { "type": "ip", "rtsp_url": "rtsp://...", "onvif": {...} },
    "cam_003": { "type": "local", "name": "Backyard", ... }
  },
  "groups": {
    "outdoor": ["cam_001", "cam_003"],
    "indoor": ["cam_002"]
  },
  "profiles": {
    "day": { "fps": 15, "quality": 70, "resolution": "1920x1080" },
    "night": { "fps": 10, "quality": 60, "resolution": "1280x720" },
    "low_bandwidth": { "fps": 5, "quality": 40, "resolution": "640x480" }
  }
}
```

---

## New Features

### 1. First-Run Multi-Camera Setup Wizard
**Steps:**
1. **Welcome & License** - Branding, privacy notice
2. **Admin Account** - Username, password, optional 2FA (TOTP)
3. **Network & Access** - LAN IP, port, HTTPS (self-signed or custom cert), DDNS
4. **Camera Discovery** - Auto-scan local (DirectShow) + network (ONVIF/RTSP)
5. **Camera Configuration** - Per-camera: name, type, position, rotation, privacy zones
6. **Audio Setup** - Microphone selection per camera (if supported)
7. **Recording & Motion** - Global defaults + per-camera overrides
8. **Alerts & Notifications** - Telegram, Email, Webhooks, Push
9. **Storage & Retention** - Local paths, cloud backup (S3, FTP, WebDAV)
10. **Advanced** - Schedules, privacy zones, AI detection zones
11. **Summary & Apply** - Review all settings, write config, start services

### 2. ONVIF/RTSP Camera Support
- **ONVIF Discovery** - WS-Discovery for automatic IP camera detection
- **ONVIF Profile** - Media profiles, PTZ, Imaging, Events
- **RTSP/HTTP MJPEG** - Generic IP camera support
- **PTZ Control** - Pan, Tilt, Zoom, Presets, Patrol tours
- **Camera Events** - Motion, Audio, Tampering, Analytics via ONVIF PullPoint

### 3. AI-Powered Detection (Optional, Local)
- **Object Detection** - Person, Vehicle, Animal, Package (YOLOv8n/YOLOv10n via ONNX Runtime)
- **Face Recognition** - Known persons database, stranger alerts
- **License Plate Recognition** - ALPR for vehicle logging
- **Audio Classification** - Glass break, dog bark, baby cry, gunshot
- **Behavior Analytics** - Loitering, line crossing, zone intrusion
- **Fallback** - Traditional motion detection when AI unavailable

### 4. Scheduling & Automation
- **Recording Schedules** - Per-camera cron expressions (e.g., "0 22 * * 1-5")
- **Motion Schedules** - Different sensitivity per time window
- **Profile Schedules** - Auto-switch Day/Night/Low-Bandwidth profiles
- **Privacy Schedules** - Disable recording/camera during specified hours
- **Action Rules** - If X then Y (e.g., "Person detected at Front Door → Telegram + Record + Siren")

### 5. Privacy & Compliance
- **Privacy Zones** - Polygon masks per camera (blur/blackout)
- **GDPR/CCPA** - Data export, deletion, consent logs
- **Audit Trail** - Immutable log of all admin actions
- **Encrypted Storage** - AES-256 for recordings at rest
- **Signed Firmware Updates** - Verify installer integrity

### 6. Cloud & Backup
- **S3 Compatible** - AWS S3, MinIO, Wasabi, Backblaze B2
- **FTP/SFTP** - Traditional backup targets
- **WebDAV** - Nextcloud, ownCloud, Synology
- **Selective Sync** - Events only, thumbnails only, full recordings
- **Bandwidth Throttling** - QoS for upload scheduling

### 7. Webhooks & Integrations
- **Generic Webhooks** - JSON payloads for events
- **Home Assistant** - MQTT discovery, native integration
- **MQTT** - Camera status, motion events, system metrics
- **IFTTT/Zapier** - Webhook triggers
- **NVR Integration** - Export to Frigate, Blue Iris, Shinobi

### 8. Mobile-First Dashboard (PWA)
- **Progressive Web App** - Installable, offline-capable
- **Touch-Optimized** - Swipe gestures, pinch-zoom, pull-to-refresh
- **Push Notifications** - Web Push API for motion alerts
- **Background Sync** - Queue actions when offline
- **Responsive Layout** - Single-column mobile, multi-column desktop
- **Dark/Light/Auto** - System preference detection

### 9. Enhanced Recording
- **Time-Lapse** - Configurable interval (1 frame per N seconds)
- **Pre-Event Buffer** - Circular buffer for pre-motion recording
- **Smart Segments** - Split on motion events, not just time
- **Thumbnail Grid** - Contact sheet for quick scanning
- **Export** - ZIP with manifest, MP4 concat, frame extraction

### 10. System Health & Observability
- **Prometheus Metrics** - /metrics endpoint for Grafana
- **OpenTelemetry** - Distributed tracing
- **Health Checks** - Camera connectivity, disk, CPU, memory, network
- **Auto-Recovery** - Restart failed cameras, failover to backup stream
- **Watchdog** - Hardware watchdog for headless deployments

---

## Technical Implementation Plan

### Phase 1: Foundation (Week 1-2)
- [ ] Camera abstraction layer (CameraSource interface)
- [ ] Multi-camera settings schema & migration
- [ ] ONVIF discovery & basic RTSP support
- [ ] Updated database schema for multi-camera

### Phase 2: Setup Wizard (Week 2-3)
- [ ] Multi-step wizard API endpoints
- [ ] Frontend wizard components (Vue/Alpine.js or enhanced vanilla JS)
- [ ] Camera detection UI with live preview
- [ ] Configuration validation & summary

### Phase 3: AI Detection (Week 3-4)
- [ ] ONNX Runtime integration
- [ ] YOLOv8n model (person/vehicle/animal)
- [ ] Detection zones & rules engine
- [ ] Face recognition (optional, face_recognition lib)

### Phase 4: Scheduling & Automation (Week 4-5)
- [ ] Cron-based scheduler (APScheduler)
- [ ] Action rules engine
- [ ] Profile switching
- [ ] Privacy zone rendering

### Phase 5: Cloud & Integrations (Week 5-6)
- [ ] S3/FTP/WebDAV backup
- [ ] Webhook system with retry/backoff
- [ ] MQTT publisher
- [ ] Home Assistant discovery

### Phase 6: Mobile PWA (Week 6-7)
- [ ] Service worker + manifest
- [ ] Web Push notifications
- [ ] Touch-optimized UI
- [ ] Offline queue

### Phase 7: Installer & Polish (Week 7-8)
- [ ] Python embeddable package
- [ ] Optimized Inno Setup (LZMA2 ultra64)
- [ ] Code signing
- [ ] Documentation

---

## Database Schema Changes (v3)

```sql
-- Cameras table (replaces single camera settings)
CREATE TABLE cameras (
    id TEXT PRIMARY KEY,           -- UUID
    name TEXT NOT NULL,
    type TEXT NOT NULL,            -- local, ip, virtual
    source TEXT NOT NULL,          -- index, RTSP URL, simulator
    backend TEXT DEFAULT 'auto',
    enabled BOOLEAN DEFAULT 1,
    group_id TEXT,                 -- FK to camera_groups
    profile_id TEXT,               -- FK to camera_profiles
    position TEXT,                 -- JSON: {x, y, z, rotation}
    privacy_zones TEXT,            -- JSON array of polygons
    detection_zones TEXT,          -- JSON array of polygons with rules
    onvif_config TEXT,             -- JSON: address, port, user, pass, profile
    ptz_presets TEXT,              -- JSON array
    audio_enabled BOOLEAN DEFAULT 0,
    audio_device TEXT,
    recording_enabled BOOLEAN DEFAULT 1,
    motion_enabled BOOLEAN DEFAULT 1,
    ai_detection_enabled BOOLEAN DEFAULT 0,
    ai_model TEXT DEFAULT 'yolov8n',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Camera Groups
CREATE TABLE camera_groups (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    description TEXT,
    camera_ids TEXT,               -- JSON array of camera IDs
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Camera Profiles (Day/Night/Low-Bandwidth presets)
CREATE TABLE camera_profiles (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    width INTEGER,
    height INTEGER,
    fps INTEGER,
    stream_fps INTEGER,
    jpeg_quality INTEGER,
    low_stream_width INTEGER,
    low_stream_fps INTEGER,
    low_stream_quality INTEGER,
    brightness INTEGER,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Schedules
CREATE TABLE schedules (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    camera_ids TEXT,               -- JSON array or "all"
    type TEXT NOT NULL,            -- recording, motion, profile, privacy
    cron_expression TEXT NOT NULL,
    config TEXT,                   -- JSON: profile_id, enabled, etc.
    timezone TEXT DEFAULT 'UTC',
    enabled BOOLEAN DEFAULT 1,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Action Rules (If This Then That)
CREATE TABLE action_rules (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    trigger_type TEXT NOT NULL,    -- motion, ai_detection, audio, schedule, camera_offline
    trigger_config TEXT,           -- JSON: camera_ids, object_classes, zones, etc.
    actions TEXT NOT NULL,         -- JSON array of actions
    cooldown_seconds INTEGER DEFAULT 60,
    enabled BOOLEAN DEFAULT 1,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Cloud Backup Config
CREATE TABLE cloud_backup (
    id TEXT PRIMARY KEY,
    type TEXT NOT NULL,            -- s3, ftp, webdav
    config TEXT NOT NULL,          -- JSON: credentials, paths, filters
    schedule_cron TEXT DEFAULT '0 3 * * *',  -- Daily at 3 AM
    filters TEXT,                  -- JSON: events_only, max_age_days, etc.
    bandwidth_limit_kbps INTEGER,
    enabled BOOLEAN DEFAULT 0,
    last_run TIMESTAMP,
    last_status TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Webhooks
CREATE TABLE webhooks (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    url TEXT NOT NULL,
    events TEXT NOT NULL,          -- JSON array: motion, recording, camera_offline, etc.
    secret TEXT,                   -- HMAC secret
    retry_policy TEXT,             -- JSON: max_retries, backoff
    enabled BOOLEAN DEFAULT 1,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Audit Log (immutable)
CREATE TABLE audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    user_id INTEGER,
    username TEXT,
    action TEXT NOT NULL,
    resource_type TEXT,
    resource_id TEXT,
    old_value TEXT,
    new_value TEXT,
    ip_address TEXT,
    user_agent TEXT,
    success BOOLEAN DEFAULT 1
);
```

---

## API Endpoints (New v3)

### Camera Management
```
GET    /api/v3/cameras              # List all cameras
POST   /api/v3/cameras              # Add camera
GET    /api/v3/cameras/{id}         # Get camera details
PUT    /api/v3/cameras/{id}         # Update camera
DELETE /api/v3/cameras/{id}         # Remove camera
POST   /api/v3/cameras/{id}/test    # Test connection
POST   /api/v3/cameras/discover     # ONVIF/RTSP discovery
POST   /api/v3/cameras/{id}/ptz     # PTZ control
GET    /api/v3/cameras/{id}/stream  # WebSocket stream
```

### Camera Groups & Profiles
```
GET    /api/v3/groups               # List groups
POST   /api/v3/groups               # Create group
PUT    /api/v3/groups/{id}          # Update group
GET    /api/v3/profiles             # List profiles
POST   /api/v3/profiles             # Create profile
```

### Schedules & Automation
```
GET    /api/v3/schedules            # List schedules
POST   /api/v3/schedules            # Create schedule
PUT    /api/v3/schedules/{id}       # Update schedule
GET    /api/v3/rules                # List action rules
POST   /api/v3/rules                # Create rule
PUT    /api/v3/rules/{id}           # Update rule
POST   /api/v3/rules/{id}/test      # Test rule
```

### AI Detection
```
GET    /api/v3/ai/models            # Available models
POST   /api/v3/ai/detect            # Run detection on frame
GET    /api/v3/ai/detections        # Recent detections
POST   /api/v3/ai/face/enroll       # Enroll face
GET    /api/v3/ai/face/known        # List known faces
```

### Cloud Backup & Webhooks
```
GET    /api/v3/backup               # Backup status
POST   /api/v3/backup               # Configure backup
POST   /api/v3/backup/run           # Trigger manual backup
GET    /api/v3/webhooks             # List webhooks
POST   /api/v3/webhooks             # Create webhook
```

### Setup Wizard
```
GET    /api/v3/setup/status         # Wizard progress
POST   /api/v3/setup/step/{n}       # Submit step n
GET    /api/v3/setup/step/{n}       # Get step n data
POST   /api/v3/setup/complete       # Finalize
POST   /api/v3/setup/skip           # Skip optional step
```

---

## Frontend Architecture (v3)

### Technology Stack
- **Alpine.js** - Lightweight reactive components (replace vanilla JS)
- **Tailwind CSS** - Utility-first styling (already using Bootstrap, consider migration)
- **Chart.js** - Metrics visualization
- **Leaflet** - Camera map view (geolocation)
- **WebRTC** - Low-latency streaming (replace WebSocket JPEG)
- **Service Worker** - PWA offline support
- **Workbox** - Caching strategies

### Component Structure
```
frontend/
├── static/
│   ├── js/
│   │   ├── app.js                 # Main entry, router, state
│   │   ├── components/
│   │   │   ├── CameraCard.js
│   │   │   ├── CameraGrid.js
│   │   │   ├── LiveView.js
│   │   │   ├── MotionTimeline.js
│   │   │   ├── SettingsWizard.js
│   │   │   ├── PrivacyZoneEditor.js
│   │   │   ├── DetectionZoneEditor.js
│   │   │   ├── PTZControl.js
│   │   │   ├── CloudBackupConfig.js
│   │   │   └── ActionRuleBuilder.js
│   │   ├── services/
│   │   │   ├── api.js
│   │   │   ├── websocket.js
│   │   │   ├── notifications.js
│   │   │   └── storage.js
│   │   └── pages/
│   │       ├── dashboard.js
│   │       ├── cameras.js
│   │       ├── recordings.js
│   │       ├── events.js
│   │       ├── settings.js
│   │       ├── setup-wizard.js
│   │       └── system.js
│   └── css/
│       ├── app.css
│       └── components/
├── templates/
│   ├── base.html
│   ├── setup-wizard.html
│   └── pages/
└── service-worker.js
```

---

## Installer Optimization (v3)

### Size Reduction Strategy
| Component | Current | v3 Target | Method |
|-----------|---------|-----------|--------|
| Python | 27 MB (installer) | 10.5 MB | Embeddable package |
| Wheels | 112 MB | 60 MB | Exclude unused, compile from source |
| VC++ Redist | 26 MB | 0 MB | Use system UCRT |
| Inno Compression | lzma2 | lzma2/ultra64 | Max compression |
| **Total Installer** | **165 MB** | **~75 MB** | **54% reduction** |

### Build Script Updates
```powershell
# build_installer.ps1 v3 additions:
-UseEmbeddablePython       # Use embeddable package instead of installer
-ExcludeUnusedWheels       # Only download wheels for actual dependencies
-UPXCompress               # Compress .pyd/.dll with UPX (optional)
-SignInstaller             # Code sign with certificate
```

---

## Migration Path (v2 → v3)

1. **Database Migration** - Automatic on first v3 startup
2. **Settings Migration** - Convert single-camera settings to multi-camera format
3. **Config Migration** - config/config.json → new schema
4. **Backward Compatibility** - v2 API endpoints deprecated but functional
5. **Rollback** - Backup before migration, restore script provided

---

## Testing Strategy

### Unit Tests
- Camera abstraction layer
- Settings validation
- Schedule engine
- Action rules engine
- AI detection pipeline

### Integration Tests
- ONVIF discovery
- RTSP streaming
- Multi-camera recording
- Cloud backup
- Webhook delivery

### E2E Tests (Playwright)
- Setup wizard flow
- Camera configuration
- Live view & playback
- Mobile PWA install
- Push notifications

### Load Tests
- 10+ simultaneous cameras
- 50+ concurrent viewers
- 24/7 recording stress test

---

## Documentation Updates

- [ ] V3_ARCHITECTURE.md - Technical architecture
- [ ] V3_API.md - Complete API reference
- [ ] V3_WIZARD.md - Setup wizard guide
- [ ] V3_ONVIF.md - IP camera integration
- [ ] V3_AI.md - AI detection configuration
- [ ] V3_AUTOMATION.md - Schedules & rules
- [ ] V3_CLOUD.md - Backup & webhooks
- [ ] V3_MOBILE.md - PWA & mobile guide
- [ ] V3_MIGRATION.md - Upgrade from v2
- [ ] V3_TROUBLESHOOTING.md - Common issues

---

## Version
**Lycandrone Server 3.0.0** - Target: Q1 2025