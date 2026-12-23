# Kindle Frame — Agent & Developer Handoff Guide

Open this workspace (`C:\dev\kindle-frame`) as a Project in Antigravity to build both the **Cloud Photo/Config Control Panel** and the **Kindle Paperwhite 2 Client**.

## Hardware Target (Already Jailbroken!)
- **Device:** Kindle Paperwhite 2 (6th Gen, serial prefix `90D4`)
- **Resolution:** `758 × 1024` (portrait) / `1024 × 758` (landscape), 16-level grayscale E-Ink
- **Firmware:** `5.10.1.1` (unregistered, permanently capped at `5.12.2.2`)
- **Jailbreak:** **WinterBreak2** (completed, KPM built-in)
- **Next hardware step:** Confirm `;kpm update` and SSH (`dropbear-ssh` / USBNetwork) + `fbink` on the Kindle.

## Product Vision
A **cloud-managed, standalone E-Ink Photo Frame + Interactive Dashboard Switcher** for a jailbroken Kindle Paperwhite 2:

1. **Photo-First Default View:**
   - Displays full-screen, e-ink-optimized (dithered 16-level grayscale) photos.
   - Optional, cloud-configurable **photo overlay** (`showPhotoOverlay` master toggle + individual toggles for **latest note** with author & timestamp, **weather**, and **date**; completely hidden when off).
2. **Wake & Dashboard Switcher:**
   - Waking the Kindle shows a subtle **Dashboard** button over the photo (or jumps to the Dashboard).
   - **Dashboard View** shows cloud-configurable widgets (**Time**, **Battery**, **Weather**, **Notes**) + a **Photo Controls** widget:
     - **Next Photo**
     - **Mode:** `Random` vs. `Sequential`
     - **Orientation:** `Portrait` vs. `Landscape`
     - **Refresh Photo Timer (`HH:MM`)**
     - **Toggle Photo Note Overlay** on/off
     - **Back to Photo**
3. **Cloud Config & Incremental Checksum Sync:**
   - Web admin panel lets the user upload photos from phone/PC and edit settings (refresh interval e.g. `2h`, mode, orientation, overlay config, dashboard text/location).
   - Server pre-optimizes each photo into exact `758×1024` (portrait) and `1024×758` (landscape) dithered grayscale PNGs and publishes a tiny `manifest.json` with `sha256` checksums.
   - On each wake cycle (e.g., every 2 hours via `rtcwake`), the Kindle connects to Wi-Fi, fetches `manifest.json`, **only downloads new/changed photos** (deleting removed ones), picks the next photo, renders with `fbink`, turns Wi-Fi off, and returns to sleep.

## Critical PW2 (`5.10.1.1`) Hardware Guardrails
- **Deep Sleep vs. Tap-to-Wake:** In `mem` deep sleep (2–4 weeks battery), the touchscreen is powered off; pressing the **bottom power button** wakes the device immediately to show the Dashboard button. An optional **Light-Idle mode** (Wi-Fi off, touchscreen active) enables direct tap-on-glass wake (~3–5 days battery, or unlimited on USB power). Support both as a config toggle.
- **Old TLS/SSL on 2014 Firmware:** Stock `curl`/OpenSSL on `5.10.1.1` rejects modern TLS 1.3 / Let's Encrypt HTTPS certificates. Bundle a fresh CA cert file (`cacert.pem`) and/or a modern static ARMv7 `curl` binary on the Kindle (or test over local LAN HTTP first before cloud deploy).

## Recommended Build Slices
1. **Slice 1 — Cloud/Local Server + Image Optimizer:** Simple web app + API (`POST /api/photos`, `GET /api/manifest.json`, `PATCH /api/config`) using `sharp` for exact 758×1024 / 1024×758 grayscale dithering + `sha256` manifest.
2. **Slice 2 — Kindle Sync & Render Script (`fbink`):** Shell/Python script deployed via SSH to `/mnt/us/kindleframe/` that syncs `manifest.json`, caches photos by `sha256`, renders photo + optional overlay, and schedules `rtcwake`.
3. **Slice 3 — Interactive Touch UI:** Touch-event listener (`/dev/input/event*`) for Dashboard button, Next Photo, Random/Sequential, Portrait/Landscape, and Back to Photo.
4. **Slice 4 — Cloud Deployment:** Deploy the web control panel + storage (e.g., Cloudflare Pages/Workers + R2, or Vercel + R2/Supabase) and verify HTTPS from the PW2.

See [docs/PLAN.md](docs/PLAN.md) for the full PRD, API contract, and architectural decisions.
