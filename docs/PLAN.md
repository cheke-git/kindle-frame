# Kindle Frame — PRD, Architecture & Decisions

## 1. Product Requirements

### Target Hardware
- **Kindle Paperwhite 2 (6th Gen, `90D4`)**, Firmware `5.10.1.1`, jailbroken via **WinterBreak2** (KPM installed).
- Display: `758 × 1024` pixels, 16-level grayscale E-Ink, capacitive touchscreen, built-in frontlight, Wi-Fi.

### User Experience
1. **Photo View (Default / Priority):**
   - Full-screen dithered B&W photo in either **Portrait** (`758×1024`) or **Landscape** (`1024×758`).
   - **Configurable Photo Overlay (Optional):** Controlled by a master toggle (`showPhotoOverlay`) plus per-item cloud toggles (`config.photoOverlay`):
     - **Latest Note** (`notes`): note text, who wrote it (`author`), and timestamp (`createdAt`)
     - **Weather** (`weather`): temp & condition (`°F` / `°C`)
     - **Date** (`date`): current date (no live clock, avoiding stale time in deep sleep)
     - When `showPhotoOverlay` is `false` (or all overlay items are off), the photo renders completely clean with no overlay.
2. **Wake & Sleep Behavior:**
   - **Scheduled `rtcwake` (Background Refresh):** Never shows the Dashboard — silently syncs, renders the next photo (plus optional latest-note overlay), and returns to sleep.
   - **Manual Wake Only (Power button in `deep-sleep`, or tap-on-glass in `tap-idle`):** Immediately draws the **Dashboard** from cache (~0.3s) and triggers a fast background sync (`syncOnManualWake: true` by default):
     1. Fetches tiny `manifest.json` (~1–2 KB) first and immediately updates the Dashboard with the freshest **latest note**, **weather**, and **config**.
     2. Incrementally downloads only new/changed photos (by `sha256`) and prunes deleted ones in the background—zero image downloads when photos haven't changed.
     3. Reconciles any setting changes made on the Dashboard back to the cloud before turning Wi-Fi off.
   - **Always Return to Photo on Sleep:** Whenever the Kindle turns off again — via **Back to Photo**, pressing the **power button**, or after the idle timeout (`idleSleepSeconds`, e.g., 45s) — it automatically switches back to and renders the **Photo View** before entering sleep. The resting E-Ink screen is always a photo, never the Dashboard.
3. **Dashboard View (Configurable Widgets):**
   - Displays cloud-configurable widgets (each toggleable on/off in the cloud app):
     1. **Time** — live clock + date (`12h` / `24h`)
     2. **Battery** — charge % + charging state (and last sync time)
     3. **Weather** — current temp, condition, high/low (`°F` / `°C`, location)
     4. **Notes** — latest note with `author` and `createdAt` timestamp
     5. **Photo Controls** — touch controls for:
        - **Next Photo** (immediately advances and renders)
        - **Order Mode:** `Random` ↔ `Sequential`
        - **Orientation:** `Portrait` ↔ `Landscape`
        - **Photo Overlay:** `On` ↔ `Off` (master toggle for configured overlay items)
        - **Refresh Photo Timer (`HH:MM`):** adjustable hours & minutes (via `− / +` steppers + quick presets)
        - **Sync Now** (manual check for new cloud photos, notes & config)
        - **Back to Photo**
4. **Cloud Admin / Uploader (Phone & PC Web UI):**
   - Upload/delete/reorder photos.
   - Auto-optimizes uploads into grayscale dithered `portrait` (`758×1024`) and `landscape` (`1024×758`) PNGs.
   - Post/clear a **Note** (with author name + automatic server timestamp).
   - Configure all device & dashboard settings: refresh timer (`HH:MM`), photo mode, orientation, photo overlay (master on/off + individual toggles for **Notes**, **Weather**, and **Date**), wake mode (`deep-sleep` vs `tap-idle`), weather location/units, clock format, and which Dashboard widgets are enabled.

---

## 2. Manifest API Contract (`GET /api/manifest.json`)

```json
{
  "version": 1,
  "updatedAt": "2026-12-22T21:30:00Z",
  "configUpdatedAt": "2026-12-22T21:25:00Z",
  "config": {
    "refreshTimer": {
      "hours": 2,
      "minutes": 0
    },
    "photoMode": "random",
    "orientation": "portrait",
    "showPhotoOverlay": true,
    "photoOverlay": {
      "notes": true,
      "weather": true,
      "date": true
    },
    "powerMode": "deep-sleep",
    "syncOnManualWake": true,
    "idleSleepSeconds": 45,
    "timeFormat": "12h",
    "tempUnit": "F",
    "weatherLocation": "New Haven, CT",
    "dashboardWidgets": {
      "time": true,
      "battery": true,
      "weather": true,
      "notes": true,
      "photoControls": true
    }
  },
  "dashboard": {
    "weather": {
      "tempF": 38,
      "condition": "Clear",
      "highF": 42,
      "lowF": 29
    },
    "latestNote": {
      "id": "n_014",
      "text": "Have a great day!",
      "author": "Ezequiel",
      "createdAt": "2026-12-22T21:15:00Z"
    }
  },
  "photos": [
    {
      "id": "p_001",
      "sha256": "a3f9...",
      "imageUrl": "/media/p_001.png",
      "naturalOrientation": "landscape",
      "caption": "East Rock Sunset"
    }
  ]
}
```

### Config Sync Precedence (Cloud ↔ Kindle)
- **Two-way last-write-wins via `configUpdatedAt`:**
  - When a setting (`orientation`, `photoMode`, `showPhotoOverlay`, `refreshTimer`) is changed on the Kindle Dashboard, it takes effect immediately locally and records a local `configUpdatedAt`.
  - On the next Wi-Fi sync (`rtcwake` or `Sync Now`), if local `configUpdatedAt` is newer than the server's, the Kindle pushes its changes via `PATCH /api/config`; if the server's is newer, the Kindle adopts the cloud config.

### Incremental Sync Logic (on Kindle)
1. **Trigger:** Runs on every scheduled `rtcwake`, on every **manual wake** (when `syncOnManualWake` is `true`, running in the background right after the cached Dashboard renders), and on tapping **Sync Now**.
2. Bring up Wi-Fi, reconcile config (`PATCH /api/config` if local edits are newer), and fetch `manifest.json` (~1–2 KB, with timeout fallback so offline mode still works seamlessly).
3. Immediately apply fresh `dashboard.weather`, `dashboard.latestNote`, and `config` (refreshing the Dashboard right away if awake).
4. Compare `photos[].sha256` against local `/mnt/us/kindleframe/cache/`:
   - Download only missing/changed PNGs (zero image transfers when nothing changed).
   - Delete cached PNGs no longer present in `manifest.json`.
5. On scheduled wake (or when returning to sleep after manual wake): pick/render photo + optional configured overlay (`notes`, `weather`, `date` when `showPhotoOverlay` is `true`) via `fbink`, turn Wi-Fi off, schedule next `rtcwake`, enter sleep.

---

## 3. Architecture & Decisions Log

### Decision 1: Pre-render & Dither One Long-Edge-Matched PNG in the Cloud
- **Why:** The 2014 PW2 has a single-core 1GHz ARM CPU and 256MB RAM. Doing high-quality Floyd-Steinberg dithering + resizing on the server takes milliseconds and delivers instant, razor-sharp 16-level grayscale PNGs (~150–300 KB each) to the Kindle.
- **Single-Variant Rule:** Each uploaded photo is auto-cropped to its own natural orientation (landscape `width > height` → `1024×758` rotated 90° CW to `758×1024`; portrait/square → `758×1024`) so the photo's long edge always fills the PW2's `1024px` long edge, cutting storage and sync bandwidth in half. The `orientation` setting controls where the edge-to-edge black overlay bar sits (bottom edge for Portrait, left edge for Landscape).

### Decision 2: Power Mode Toggle (`deep-sleep` vs `tap-idle`)
- **Risk:** In `mem` deep sleep, the PW2 touchscreen controller powers off—only the physical bottom power button or `rtcwake` can wake it.
- **Mitigation:** Support both modes in config:
  - `deep-sleep` (default): Wake via bottom power button or 2h timer → **2–4 weeks battery**.
  - `tap-idle`: Keep touchscreen awake with Wi-Fi off → direct **tap-on-glass** wakes the Dashboard button → **3–5 days battery** (or unlimited on USB power).

### Decision 3: TLS Compatibility for 2014 Kindle (`5.10.1.1`)
- **Risk:** Stock `curl` / OpenSSL on Firmware `5.10.1.1` cannot validate modern TLS 1.3 / Let's Encrypt certificates.
- **Mitigation:** Develop & verify on local LAN HTTP first, then deploy a modern static ARMv7 `curl` + updated `cacert.pem` into `/mnt/us/kindleframe/bin/` for cloud HTTPS sync.

---

## 4. Future Goals & Backlog
- **Phone-First Web UI / PWA:** Dedicated mobile layout ("Add to Home Screen" app feel) for effortless photo uploads and quick family messaging from a phone.
- **In-Browser Crop & Light/Contrast Adjuster:** Let users fine-tune crop framing and E-Ink brightness/contrast per photo before saving.
- **Optional `tap-idle` Mode:** Keep touchscreen awake (Wi-Fi off) for direct tap-on-glass wake when plugged into USB power.
- **Boot Auto-Start Hook:** Automatically resume `frame_daemon.sh` ~30s after reboot (leaving a safe SSH recovery window).
