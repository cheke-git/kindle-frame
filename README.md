# Kindle Frame

A **cloud-configured, standalone E-Ink Photo Frame & Interactive Dashboard** for a jailbroken **Kindle Paperwhite 2** (`758×1024`, Firmware `5.10.1.1`, WinterBreak2).

## What It Does
- **Cloud Control Panel:** Upload photos from your phone or PC; automatically resizes, crops, and dithers them for Paperwhite 2 grayscale e-ink in both **Portrait** and **Landscape**, and exposes a checksummed `manifest.json`.
- **Smart Incremental Sync:** The Kindle wakes on your configured schedule (e.g., every 2 hours), checks `manifest.json`, **only downloads photos whose `sha256` changed**, updates the display, and goes back to sleep.
- **Photo-First + Interactive Dashboard:** Displays your photo full-screen (with an optional, cloud-configurable overlay for **latest note** with author & timestamp, **weather**, and **date** — or completely clean when off). Waking the Kindle reveals a **Dashboard** button with configurable widgets (**Time**, **Battery**, **Weather**, **Notes**, and **Photo Controls** for Next Photo, Random/Sequential, Portrait/Landscape, Refresh Timer `HH:MM`, Overlay On/Off, and Back to Photo).

## Quick Start (Control Panel Server)
```powershell
.venv\Scripts\python.exe -m uvicorn server.app:app --host 0.0.0.0 --port 8080 --reload
```
Then open `http://localhost:8080` (or `http://<your-pc-ip>:8080` from your phone/Kindle on the same Wi-Fi).

Run tests:
```powershell
.venv\Scripts\python.exe -m pytest -v server\tests
```

## Deploy to Vercel (Zero Database — Vercel Blob)
1. Push this repo to GitHub and import it in [Vercel](https://vercel.com/new) (Vercel auto-detects `vercel.json`, `api/index.py`, and `requirements.txt`).
2. In your Vercel project → **Storage** → **Create Database** → **Blob** (this automatically sets `BLOB_READ_WRITE_TOKEN`).
3. In **Settings → Environment Variables**, add:
   - `ADMIN_PASSWORD` — password for the web/phone control panel
   - `KINDLE_TOKEN` — secret token for your Paperwhite 2 (can be any random string)
4. Redeploy, then point your Kindle at your Vercel URL:
   ```powershell
   .\kindle\deploy.ps1 -KindleIp 10.0.0.132 -ServerUrl "https://your-app.vercel.app" -KindleToken "<YOUR_KINDLE_TOKEN>" -StartFrame
   ```
   *(For PW2 `5.10.1.1` HTTPS TLS 1.3 compatibility, place a static `armel` `curl` binary and `cacert.pem` into `/mnt/us/kindleframe/bin/` — `sync_and_render.sh` and `dashboard.sh` auto-detect them.)*

## Docs
- [AGENTS.md](AGENTS.md) — Handoff context & build slices for Antigravity
- [docs/PLAN.md](docs/PLAN.md) — Full PRD, `manifest.json` contract, PW2 hardware constraints, and decisions
