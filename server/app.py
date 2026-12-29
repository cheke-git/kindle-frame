from __future__ import annotations

import io
import os
from pathlib import Path
from typing import Any, Optional

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel

from .auth import AuthConfig
from .blob_store import VercelBlobStore
from .dashboard_renderer import (
    MESSAGES_PER_PAGE,
    get_note_card_geometry,
    get_overlay_geometry,
    render_dashboard_png,
    render_messages_png,
    render_note_card_png,
    render_overlay_png,
    render_weather_png,
)

from .image_optimizer import PRESETS, preview_photo_for_pw2
from .models import (
    ConfigPatch,
    DashboardData,
    FrameConfig,
    InviteCreate,
    InviteUpdate,
    ManifestResponse,
    Note,
    NoteCreate,
    NoteUpdate,
    PhotoEntry,
    PhotosReorder,
)
from .store import FrameStore, InviteInactiveError, QuotaExceededError
from .weather import WeatherService

BASE_DIR = Path(__file__).resolve().parent
PUBLIC_DIR = BASE_DIR / "public"
_FALLBACK_DATA_DIR = "/tmp/kindle-frame-data" if os.environ.get("VERCEL") else str(BASE_DIR / "data")
DEFAULT_DATA_DIR = Path(os.environ.get("KINDLE_FRAME_DATA_DIR", _FALLBACK_DATA_DIR))


class LoginRequest(BaseModel):
    password: str


def create_app(
    data_dir: Optional[Path] = None,
    enable_weather: bool = True,
    auth_config: Optional[AuthConfig] = None,
    store_override: Optional[Any] = None,
) -> FastAPI:
    app = FastAPI(title="Kindle Frame Server", version="0.2.0")
    auth = auth_config or AuthConfig()

    if store_override is not None:
        store = store_override
    elif data_dir is None and os.environ.get("BLOB_READ_WRITE_TOKEN", "").strip():
        store = VercelBlobStore(os.environ["BLOB_READ_WRITE_TOKEN"])
    else:
        store = FrameStore(data_dir or DEFAULT_DATA_DIR)

    weather_service = WeatherService(enabled=enable_weather)

    if PUBLIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=PUBLIC_DIR), name="static")

    def require_auth(request: Request) -> None:
        auth.require_auth(request)

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        index_path = PUBLIC_DIR / "index.html"
        if not index_path.exists():
            raise HTTPException(status_code=404, detail="Admin UI not found")
        return FileResponse(index_path)

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "storage": "vercel-blob" if isinstance(store, VercelBlobStore) else "local-disk",
            "authEnabled": auth.enabled,
        }

    @app.get("/api/auth/status")
    def auth_status(request: Request) -> dict[str, bool]:
        return {
            "protected": auth.enabled,
            "authenticated": auth.is_authenticated(request),
        }

    @app.post("/api/auth/login")
    def auth_login(payload: LoginRequest, request: Request, response: Response) -> dict[str, bool]:
        if not auth.verify_password(payload.password):
            raise HTTPException(status_code=401, detail="Invalid password")
        auth.set_session_cookie(response, request)
        return {"ok": True}

    @app.post("/api/auth/logout")
    def auth_logout(response: Response) -> dict[str, bool]:
        auth.clear_session_cookie(response)
        return {"ok": True}

    def _build_manifest() -> ManifestResponse:
        snap = store.get_snapshot()
        cfg = FrameConfig.model_validate(snap["config"])
        weather = weather_service.get_weather(cfg.weatherLocation)
        notes = [Note.model_validate(n) for n in snap.get("notes", [])]
        unread_notes = [n for n in notes if not n.read]
        latest_unread = unread_notes[0] if unread_notes else None
        photos = [PhotoEntry.model_validate(p) for p in snap.get("photos", [])]
        return ManifestResponse(
            version=snap["version"],
            updatedAt=snap["updatedAt"],
            configUpdatedAt=snap["configUpdatedAt"],
            config=cfg,
            dashboard=DashboardData(
                weather=weather,
                latestNote=latest_unread,
                unreadCount=len(unread_notes),
                notes=notes,
            ),
            photos=photos,
        )

    @app.get("/api/manifest.json", response_model=ManifestResponse, dependencies=[Depends(require_auth)])
    def get_manifest() -> ManifestResponse:
        return _build_manifest()

    @app.get("/api/kindle/sync.txt", response_class=PlainTextResponse, dependencies=[Depends(require_auth)])
    def get_kindle_sync_text() -> PlainTextResponse:
        """Line-oriented, BusyBox-sh-safe representation of manifest.json (no jq/python3 needed)."""
        manifest = _build_manifest()
        cfg = manifest.config
        w = manifest.dashboard.weather
        n = manifest.dashboard.latestNote

        def clean(val: object) -> str:
            return str(val if val is not None else "").replace("\r", " ").replace("\n", " ").replace("\t", " ")

        refresh_seconds = (cfg.refreshTimer.hours * 60 + cfg.refreshTimer.minutes) * 60
        temp_val = w.tempC if cfg.tempUnit == "C" else w.tempF
        high_val = w.highC if cfg.tempUnit == "C" else w.highF
        low_val = w.lowC if cfg.tempUnit == "C" else w.lowF
        has_ov, _, _, ov_x, ov_y = get_overlay_geometry(cfg, w, n)
        has_nc, _, _, nc_x, nc_y = get_note_card_geometry(cfg, n)

        def _all_weather_cities(c: FrameConfig) -> list[str]:
            seen: set[str] = set()
            cities: list[str] = []
            for raw_city in [c.weatherLocation, *c.weatherLocations]:
                cleaned = raw_city.strip()
                if cleaned and cleaned.lower() not in seen:
                    seen.add(cleaned.lower())
                    cities.append(cleaned)
            return cities or ["New Haven, CT"]

        city_count = len(_all_weather_cities(cfg))

        lines = [
            f"KV\tUPDATED_AT\t{clean(manifest.updatedAt)}",
            f"KV\tCONFIG_UPDATED_AT\t{clean(manifest.configUpdatedAt)}",
            f"KV\tREFRESH_SECONDS\t{refresh_seconds}",
            f"KV\tREFRESH_HOURS\t{cfg.refreshTimer.hours}",
            f"KV\tREFRESH_MINUTES\t{cfg.refreshTimer.minutes}",
            f"KV\tPHOTO_MODE\t{cfg.photoMode}",
            f"KV\tORIENTATION\t{cfg.orientation}",
            f"KV\tSHOW_PHOTO_OVERLAY\t{1 if cfg.showPhotoOverlay else 0}",
            f"KV\tOV_NOTES\t{1 if cfg.photoOverlay.notes else 0}",
            f"KV\tOV_WEATHER\t{1 if cfg.photoOverlay.weather else 0}",
            f"KV\tOV_DATE\t{1 if cfg.photoOverlay.date else 0}",
            f"KV\tHAS_OVERLAY\t{1 if has_ov else 0}",
            f"KV\tOVERLAY_X\t{ov_x}",
            f"KV\tOVERLAY_Y\t{ov_y}",
            f"KV\tHAS_NOTE_CARD\t{1 if has_nc else 0}",
            f"KV\tNOTE_CARD_X\t{nc_x}",
            f"KV\tNOTE_CARD_Y\t{nc_y}",
            f"KV\tDW_TIME\t{1 if cfg.dashboardWidgets.time else 0}",
            f"KV\tDW_BATTERY\t{1 if cfg.dashboardWidgets.battery else 0}",
            f"KV\tDW_WEATHER\t{1 if cfg.dashboardWidgets.weather else 0}",
            f"KV\tDW_NOTES\t{1 if cfg.dashboardWidgets.notes else 0}",
            f"KV\tDW_PHOTO_CONTROLS\t{1 if cfg.dashboardWidgets.photoControls else 0}",
            f"KV\tPOWER_MODE\t{cfg.powerMode}",
            f"KV\tSYNC_ON_MANUAL_WAKE\t{1 if cfg.syncOnManualWake else 0}",
            f"KV\tIDLE_SLEEP_SECONDS\t{cfg.idleSleepSeconds}",
            f"KV\tDASHBOARD_BRIGHTNESS\t{cfg.dashboardBrightness}",
            f"KV\tTIME_FORMAT\t{cfg.timeFormat}",
            f"KV\tTEMP_UNIT\t{cfg.tempUnit}",
            f"KV\tWEATHER_TEMP\t{clean(temp_val)}",
            f"KV\tWEATHER_HIGH\t{clean(high_val)}",
            f"KV\tWEATHER_LOW\t{clean(low_val)}",
            f"KV\tWEATHER_CONDITION\t{clean(w.condition)}",
            f"KV\tWEATHER_LOCATION\t{clean(w.location)}",
            f"KV\tWEATHER_CITY_COUNT\t{city_count}",
            f"KV\tNOTE_ID\t{clean(n.id if n else '')}",
            f"KV\tNOTE_TEXT\t{clean(n.text if n else '')}",
            f"KV\tNOTE_AUTHOR\t{clean(n.author if n else '')}",
            f"KV\tNOTE_CREATED_AT\t{clean(n.createdAt if n else '')}",
            f"KV\tUNREAD_COUNT\t{manifest.dashboard.unreadCount}",
        ]
        for p in manifest.photos:
            p_has_ov, _, _, p_ov_x, p_ov_y = get_overlay_geometry(cfg, w, n, caption=p.caption)
            is_guest = 1 if p.ownerInviteId else 0
            lines.append(
                f"PHOTO\t{clean(p.id)}\t{clean(p.sha256)}\t{clean(p.imageUrl)}\t{1 if p_has_ov else 0}\t{p_ov_x}\t{p_ov_y}\t{is_guest}"
            )
        return PlainTextResponse("\n".join(lines) + "\n")

    @app.get("/api/kindle/dashboard.png", dependencies=[Depends(require_auth)])
    def get_kindle_dashboard_png(
        battery: str = Query(default="--"),
        charging: int = Query(default=0),
        syncStatus: str = Query(default="Synced"),
        lastSync: str = Query(default="--:--"),
        orientation: Optional[str] = Query(default=None),
        photoMode: Optional[str] = Query(default=None),
        showPhotoOverlay: Optional[int] = Query(default=None),
        refreshHours: Optional[int] = Query(default=None),
        refreshMinutes: Optional[int] = Query(default=None),
    ) -> Response:
        """Render a sleek 758x1024 grayscale E-Ink Dashboard PNG for the Paperwhite 2."""
        manifest = _build_manifest()
        cfg = manifest.config.model_copy(deep=True)
        if orientation in ("portrait", "landscape"):
            cfg.orientation = orientation
        if photoMode in ("random", "sequential"):
            cfg.photoMode = photoMode
        if showPhotoOverlay in (0, 1):
            cfg.showPhotoOverlay = bool(showPhotoOverlay)
        if refreshHours is not None and refreshMinutes is not None:
            total = max(1, min(10080, refreshHours * 60 + refreshMinutes))
            cfg.refreshTimer.hours = total // 60
            cfg.refreshTimer.minutes = total % 60

        png_bytes = render_dashboard_png(
            config=cfg,
            weather=manifest.dashboard.weather,
            latest_note=manifest.dashboard.latestNote,
            battery_pct=battery,
            charging=bool(charging),
            sync_status=syncStatus,
            last_sync=lastSync,
            unread_count=manifest.dashboard.unreadCount,
            total_notes=len(manifest.dashboard.notes),
        )
        return Response(
            content=png_bytes,
            media_type="image/png",
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/kindle/weather.png", dependencies=[Depends(require_auth)])
    def get_kindle_weather_png(
        city: int = Query(default=0, ge=0),
        refresh: int = Query(default=0),
    ) -> Response:
        """Render the on-demand 758x1024 10-day multi-city E-Ink Weather screen."""
        manifest = _build_manifest()
        cfg = manifest.config
        seen: set[str] = set()
        cities: list[str] = []
        for raw_city in [cfg.weatherLocation, *cfg.weatherLocations]:
            cleaned = raw_city.strip()
            if cleaned and cleaned.lower() not in seen:
                seen.add(cleaned.lower())
                cities.append(cleaned)
        if not cities:
            cities = ["New Haven, CT"]

        idx = city % len(cities)
        forecast = weather_service.get_10day_forecast(cities[idx], force_refresh=bool(refresh))
        png_bytes = render_weather_png(
            config=cfg,
            forecast=forecast,
            city_index=idx,
            total_cities=len(cities),
        )
        return Response(
            content=png_bytes,
            media_type="image/png",
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/kindle/messages.png", dependencies=[Depends(require_auth)])
    def get_kindle_messages_png(
        page: int = Query(default=0, ge=0),
        syncStatus: str = Query(default="Synced"),
    ) -> Response:
        """Render the dedicated 758x1024 Messages inbox screen PNG."""
        manifest = _build_manifest()
        png_bytes = render_messages_png(
            notes=manifest.dashboard.notes,
            page=page,
            sync_status=syncStatus,
        )
        return Response(
            content=png_bytes,
            media_type="image/png",
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/kindle/messages.txt", response_class=PlainTextResponse, dependencies=[Depends(require_auth)])
    def get_kindle_messages_text(page: int = Query(default=0, ge=0)) -> PlainTextResponse:
        """BusyBox-safe metadata for the current Messages page (row index -> note id & read state)."""
        manifest = _build_manifest()
        notes = manifest.dashboard.notes
        total_pages = max(1, (len(notes) + MESSAGES_PER_PAGE - 1) // MESSAGES_PER_PAGE)
        clamped = max(0, min(page, total_pages - 1))
        start = clamped * MESSAGES_PER_PAGE
        visible = notes[start : start + MESSAGES_PER_PAGE]
        lines = [f"META\t{clamped}\t{total_pages}\t{manifest.dashboard.unreadCount}"]
        for idx, note in enumerate(visible):
            lines.append(f"ROW\t{idx}\t{note.id}\t{1 if note.read else 0}")
        return PlainTextResponse("\n".join(lines) + "\n")

    @app.get("/api/kindle/overlay.png", dependencies=[Depends(require_auth)])
    def get_kindle_overlay_png(
        orientation: Optional[str] = Query(default=None),
        showPhotoOverlay: Optional[int] = Query(default=None),
        photoId: Optional[str] = Query(default=None),
    ) -> Response:
        """Render the bottom black bar PNG (optional 1-line photo caption above Date | Weather)."""
        manifest = _build_manifest()
        cfg = manifest.config.model_copy(deep=True)
        if orientation in ("portrait", "landscape"):
            cfg.orientation = orientation
        if showPhotoOverlay in (0, 1):
            cfg.showPhotoOverlay = bool(showPhotoOverlay)

        caption = ""
        if photoId:
            match = next((p for p in manifest.photos if p.id == photoId), None)
            if match:
                caption = match.caption

        png_bytes = render_overlay_png(
            config=cfg,
            weather=manifest.dashboard.weather,
            latest_note=manifest.dashboard.latestNote,
            unread_count=manifest.dashboard.unreadCount,
            caption=caption,
        )
        if png_bytes is None:
            return Response(status_code=204)
        return Response(
            content=png_bytes,
            media_type="image/png",
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/kindle/note_card.png", dependencies=[Depends(require_auth)])
    def get_kindle_note_card_png(
        orientation: Optional[str] = Query(default=None),
        showPhotoOverlay: Optional[int] = Query(default=None),
    ) -> Response:
        """Render the centered floating unread message card PNG over the middle of the photo."""
        manifest = _build_manifest()
        cfg = manifest.config.model_copy(deep=True)
        if orientation in ("portrait", "landscape"):
            cfg.orientation = orientation
        if showPhotoOverlay in (0, 1):
            cfg.showPhotoOverlay = bool(showPhotoOverlay)

        png_bytes = render_note_card_png(
            config=cfg,
            latest_note=manifest.dashboard.latestNote,
            unread_count=manifest.dashboard.unreadCount,
        )
        if png_bytes is None:
            return Response(status_code=204)
        return Response(
            content=png_bytes,
            media_type="image/png",
            headers={"Cache-Control": "no-store"},
        )

    @app.patch("/api/config", dependencies=[Depends(require_auth)])
    def patch_config(patch: ConfigPatch) -> dict:
        try:
            applied, cfg, config_updated_at = store.patch_config(patch)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "applied": applied,
            "configUpdatedAt": config_updated_at,
            "config": cfg.model_dump(),
        }

    @app.post("/api/notes", response_model=Note, status_code=201, dependencies=[Depends(require_auth)])
    def create_note(payload: NoteCreate) -> Note:
        return store.set_note(payload)

    @app.post("/api/notes/mark-all-read", dependencies=[Depends(require_auth)])
    def mark_all_read() -> dict[str, int]:
        changed = store.mark_all_notes_read()
        return {"markedRead": changed}

    @app.patch("/api/notes/{note_id}", response_model=Note, dependencies=[Depends(require_auth)])
    def update_note(note_id: str, payload: NoteUpdate) -> Note:
        updated = store.set_note_read(note_id, payload.read)
        if updated is None:
            raise HTTPException(status_code=404, detail="Note not found")
        return updated

    @app.delete("/api/notes/{note_id}", status_code=204, dependencies=[Depends(require_auth)])
    def delete_single_note(note_id: str) -> None:
        if not store.delete_note(note_id):
            raise HTTPException(status_code=404, detail="Note not found")

    @app.delete("/api/notes", status_code=204, dependencies=[Depends(require_auth)])
    def delete_note() -> None:
        store.clear_note()

    @app.post("/api/photos/preview", dependencies=[Depends(require_auth)])
    async def preview_photo(
        file: UploadFile = File(...),
        preset: str = Form(default="balanced"),
    ) -> Response:
        """Return an upright 16-level dithered E-Ink PNG preview for the chosen B&W preset."""
        if preset not in PRESETS:
            raise HTTPException(status_code=400, detail=f"Invalid preset: {preset}")
        raw = await file.read()
        if not raw:
            raise HTTPException(status_code=400, detail="Empty file")
        try:
            png_bytes = preview_photo_for_pw2(raw, preset=preset)
        except (UnidentifiedImageError, OSError) as exc:
            raise HTTPException(status_code=400, detail="Unsupported or corrupted image") from exc
        return Response(
            content=png_bytes,
            media_type="image/png",
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/api/photos", status_code=201, dependencies=[Depends(require_auth)])
    async def upload_photos(
        files: list[UploadFile] = File(...),
        caption: str = Form(default=""),
        preset: str = Form(default="balanced"),
    ) -> dict:
        if not files:
            raise HTTPException(status_code=400, detail="No files provided")
        if preset not in PRESETS:
            raise HTTPException(status_code=400, detail=f"Invalid preset: {preset}")

        created: list[dict] = []
        for upload in files:
            raw = await upload.read()
            if not raw:
                raise HTTPException(status_code=400, detail=f"Empty file: {upload.filename}")
            try:
                entry = store.add_photo(raw, caption=caption, preset=preset)
            except (UnidentifiedImageError, OSError) as exc:
                raise HTTPException(
                    status_code=400,
                    detail=f"Unsupported or corrupted image: {upload.filename}",
                ) from exc
            created.append(entry.model_dump())

        return {"uploaded": created}

    @app.delete("/api/photos/{photo_id}", status_code=204, dependencies=[Depends(require_auth)])
    def remove_photo(photo_id: str) -> None:
        if not store.delete_photo(photo_id):
            raise HTTPException(status_code=404, detail="Photo not found")

    @app.patch("/api/photos/reorder", dependencies=[Depends(require_auth)])
    def reorder_photos(payload: PhotosReorder) -> dict:
        reordered = store.reorder_photos(payload.order)
        return {"photos": [p.model_dump() for p in reordered]}

    @app.get("/media/{filename}", dependencies=[Depends(require_auth)])
    def get_media(filename: str, upright: int = Query(default=0)) -> Response:
        raw = store.get_media_bytes(filename)
        if raw is None:
            raise HTTPException(status_code=404, detail="Media file not found")
        if upright == 1:
            with Image.open(io.BytesIO(raw)) as img:
                rotated = img.transpose(Image.Transpose.ROTATE_90)
                buf = io.BytesIO()
                rotated.save(buf, format="PNG", optimize=True)
            raw = buf.getvalue()
        return Response(
            content=raw,
            media_type="image/png",
            headers={"Cache-Control": "public, max-age=31536000, immutable"},
        )

    # ===== Admin Invite Management =====

    @app.get("/api/invites", dependencies=[Depends(require_auth)])
    def list_invites() -> dict:
        return {"invites": store.list_invites()}

    @app.post("/api/invites", status_code=201, dependencies=[Depends(require_auth)])
    def create_invite(payload: InviteCreate) -> dict:
        return store.create_invite(payload)

    @app.patch("/api/invites/{invite_id}", dependencies=[Depends(require_auth)])
    def update_invite(invite_id: str, payload: InviteUpdate) -> dict:
        updated = store.update_invite(invite_id, payload)
        if updated is None:
            raise HTTPException(status_code=404, detail="Invite not found")
        return updated

    @app.delete("/api/invites/{invite_id}", status_code=204, dependencies=[Depends(require_auth)])
    def delete_invite(invite_id: str) -> None:
        if not store.delete_invite(invite_id):
            raise HTTPException(status_code=404, detail="Invite not found")

    # ===== Scoped Guest Invite Page & APIs (no admin password needed; strictly scoped by code) =====

    @app.get("/invite/{code}", include_in_schema=False)
    def guest_invite_page(code: str) -> FileResponse:
        invite_html = PUBLIC_DIR / "invite.html"
        if not invite_html.exists():
            raise HTTPException(status_code=404, detail="Invite UI not found")
        return FileResponse(invite_html)

    @app.get("/api/invite/{code}")
    def get_guest_invite(code: str) -> dict:
        ctx = store.get_guest_context(code)
        if ctx is None:
            raise HTTPException(status_code=404, detail="Invite link not found")
        invite, owned = ctx
        return {
            "invite": {
                "name": invite.name,
                "maxPhotos": invite.maxPhotos,
                "usedCount": len(owned),
                "active": invite.active,
            },
            "photos": [
                {
                    **p.model_dump(),
                    "imageUrl": f"/api/invite/{code}/media/{Path(p.imageUrl).name}",
                }
                for p in owned
            ],
        }

    @app.post("/api/invite/{code}/preview")
    async def guest_preview_photo(
        code: str,
        file: UploadFile = File(...),
        preset: str = Form(default="balanced"),
    ) -> Response:
        ctx = store.get_guest_context(code)
        if ctx is None:
            raise HTTPException(status_code=404, detail="Invite link not found")
        invite, _ = ctx
        if not invite.active:
            raise HTTPException(status_code=403, detail="This invite link is currently paused")
        if preset not in PRESETS:
            raise HTTPException(status_code=400, detail=f"Invalid preset: {preset}")
        raw = await file.read()
        if not raw:
            raise HTTPException(status_code=400, detail="Empty file")
        try:
            png_bytes = preview_photo_for_pw2(raw, preset=preset)
        except (UnidentifiedImageError, OSError) as exc:
            raise HTTPException(status_code=400, detail="Unsupported or corrupted image") from exc
        return Response(content=png_bytes, media_type="image/png", headers={"Cache-Control": "no-store"})

    @app.post("/api/invite/{code}/photos", status_code=201)
    async def guest_upload_photo(
        code: str,
        file: UploadFile = File(...),
        caption: str = Form(default=""),
        preset: str = Form(default="balanced"),
    ) -> dict:
        if preset not in PRESETS:
            raise HTTPException(status_code=400, detail=f"Invalid preset: {preset}")
        raw = await file.read()
        if not raw:
            raise HTTPException(status_code=400, detail="Empty file")
        try:
            entry = store.add_guest_photo(code, raw, caption=caption, preset=preset)
        except InviteInactiveError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except QuotaExceededError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except (UnidentifiedImageError, OSError) as exc:
            raise HTTPException(status_code=400, detail="Unsupported or corrupted image") from exc
        if entry is None:
            raise HTTPException(status_code=404, detail="Invite link not found")
        data = entry.model_dump()
        data["imageUrl"] = f"/api/invite/{code}/media/{Path(entry.imageUrl).name}"
        return {"uploaded": data}

    @app.delete("/api/invite/{code}/photos/{photo_id}", status_code=204)
    def guest_delete_photo(code: str, photo_id: str) -> None:
        try:
            res = store.delete_guest_photo(code, photo_id)
        except InviteInactiveError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        if res is None:
            raise HTTPException(status_code=404, detail="Invite link not found")
        if res is False:
            raise HTTPException(status_code=403, detail="Photo not found or not owned by this invite")

    @app.get("/api/invite/{code}/media/{filename}")
    def guest_get_media(code: str, filename: str, upright: int = Query(default=0)) -> Response:
        owns = store.guest_owns_media(code, filename)
        if owns is None:
            raise HTTPException(status_code=404, detail="Invite link not found")
        if not owns:
            raise HTTPException(status_code=403, detail="Access denied")
        raw = store.get_media_bytes(filename)
        if raw is None:
            raise HTTPException(status_code=404, detail="Media file not found")
        if upright == 1:
            with Image.open(io.BytesIO(raw)) as img:
                rotated = img.transpose(Image.Transpose.ROTATE_90)
                buf = io.BytesIO()
                rotated.save(buf, format="PNG", optimize=True)
            raw = buf.getvalue()
        return Response(
            content=raw,
            media_type="image/png",
            headers={"Cache-Control": "public, max-age=31536000, immutable"},
        )

    return app


app = create_app()
