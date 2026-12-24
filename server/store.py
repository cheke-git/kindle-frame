from __future__ import annotations

import json
import os
import secrets
import threading
import uuid
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from .image_optimizer import optimize_photo_for_pw2
from .models import (
    ConfigPatch,
    FrameConfig,
    InviteCreate,
    InviteEntry,
    InviteUpdate,
    Note,
    NoteCreate,
    PhotoEntry,
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _parse_iso(ts: str) -> datetime:
    normalized = ts.strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    dt = datetime.fromisoformat(normalized)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


class QuotaExceededError(Exception):
    """Raised when an invited guest reaches their maxPhotos quota."""


class InviteInactiveError(Exception):
    """Raised when an invite has been paused/revoked."""


class BaseFrameStore(ABC):
    """Shared business logic for local-disk and Vercel Blob storage backends."""

    @abstractmethod
    def _begin_state(self) -> tuple[dict[str, Any], Any]:
        """Load current state and backend-specific commit context."""

    @abstractmethod
    def _commit_state(self, state: dict[str, Any], ctx: Any) -> None:
        """Persist updated state."""

    @abstractmethod
    def _put_media(self, file_name: str, data: bytes) -> Optional[str]:
        """Store PNG bytes and optionally return an external blob URL."""

    @abstractmethod
    def _delete_media(self, photo_record: dict[str, Any]) -> None:
        """Delete stored PNG bytes for a removed photo."""

    @abstractmethod
    def get_media_bytes(self, filename: str) -> Optional[bytes]:
        """Read PNG bytes for a stored media file."""

    def _default_state(self) -> dict[str, Any]:
        now = utc_now_iso()
        return {
            "version": 1,
            "updatedAt": now,
            "configUpdatedAt": now,
            "config": FrameConfig().model_dump(),
            "notes": [],
            "invites": [],
            "photos": [],
        }

    def _normalize_state(self, raw: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        migrated = False
        raw["config"] = FrameConfig.model_validate(raw.get("config", {})).model_dump()
        raw.setdefault("version", 1)
        raw.setdefault("updatedAt", utc_now_iso())
        raw.setdefault("configUpdatedAt", raw["updatedAt"])

        if "notes" not in raw:
            legacy = raw.pop("latestNote", None)
            if legacy:
                legacy.setdefault("read", False)
                raw["notes"] = [legacy]
            else:
                raw["notes"] = []
            migrated = True
        else:
            raw.pop("latestNote", None)
            for n in raw["notes"]:
                if "read" not in n:
                    n["read"] = False
                    migrated = True

        if "invites" not in raw:
            raw["invites"] = []
            migrated = True

        raw.setdefault("photos", [])
        for p in raw["photos"]:
            if "imageUrl" not in p:
                p["imageUrl"] = p.get("portraitUrl") or p.get("landscapeUrl") or f"/media/{p['id']}.png"
                p.setdefault("naturalOrientation", "portrait")
                p.pop("portraitUrl", None)
                p.pop("landscapeUrl", None)
                migrated = True

        return raw, migrated

    def get_snapshot(self) -> dict[str, Any]:
        state, _ = self._begin_state()
        return state

    # ----- Config -----

    def patch_config(self, patch: ConfigPatch) -> tuple[bool, FrameConfig, str]:
        state, ctx = self._begin_state()
        server_ts = state["configUpdatedAt"]
        if patch.configUpdatedAt is not None:
            if _parse_iso(patch.configUpdatedAt) < _parse_iso(server_ts):
                return False, FrameConfig.model_validate(state["config"]), server_ts

        current = FrameConfig.model_validate(state["config"]).model_dump()
        updates = patch.model_dump(exclude_none=True, exclude={"configUpdatedAt"})
        for key, value in updates.items():
            if isinstance(value, dict) and isinstance(current.get(key), dict):
                current[key].update(value)
            else:
                current[key] = value

        validated = FrameConfig.model_validate(current)
        new_ts = patch.configUpdatedAt or utc_now_iso()
        state["config"] = validated.model_dump()
        state["configUpdatedAt"] = new_ts
        state["updatedAt"] = utc_now_iso()
        self._commit_state(state, ctx)
        return True, validated, new_ts

    # ----- Notes -----

    def set_note(self, payload: NoteCreate) -> Note:
        state, ctx = self._begin_state()
        now = utc_now_iso()
        note = Note(
            id=f"n_{uuid.uuid4().hex[:8]}",
            text=payload.text.strip(),
            author=payload.author.strip(),
            createdAt=now,
            read=False,
        )
        notes = state.setdefault("notes", [])
        notes.insert(0, note.model_dump())
        del notes[30:]
        state["updatedAt"] = now
        self._commit_state(state, ctx)
        return note

    def set_note_read(self, note_id: str, read: bool) -> Optional[Note]:
        state, ctx = self._begin_state()
        for item in state.get("notes", []):
            if item["id"] == note_id:
                item["read"] = bool(read)
                state["updatedAt"] = utc_now_iso()
                self._commit_state(state, ctx)
                return Note.model_validate(item)
        return None

    def mark_all_notes_read(self) -> int:
        state, ctx = self._begin_state()
        changed = 0
        for item in state.get("notes", []):
            if not item.get("read", False):
                item["read"] = True
                changed += 1
        if changed:
            state["updatedAt"] = utc_now_iso()
            self._commit_state(state, ctx)
        return changed

    def delete_note(self, note_id: str) -> bool:
        state, ctx = self._begin_state()
        notes = state.get("notes", [])
        idx = next((i for i, n in enumerate(notes) if n["id"] == note_id), None)
        if idx is None:
            return False
        notes.pop(idx)
        state["updatedAt"] = utc_now_iso()
        self._commit_state(state, ctx)
        return True

    def clear_note(self) -> None:
        state, ctx = self._begin_state()
        state["notes"] = []
        state["updatedAt"] = utc_now_iso()
        self._commit_state(state, ctx)

    # ----- Photos -----

    def add_photo(
        self,
        raw_bytes: bytes,
        caption: str = "",
        preset: str = "balanced",
        owner_invite_id: Optional[str] = None,
        uploaded_by: Optional[str] = None,
    ) -> PhotoEntry:
        optimized = optimize_photo_for_pw2(raw_bytes, preset=preset)
        photo_id = f"p_{uuid.uuid4().hex[:8]}"
        file_name = f"{photo_id}.png"
        blob_url = self._put_media(file_name, optimized.png_bytes)

        now = utc_now_iso()
        entry = PhotoEntry(
            id=photo_id,
            sha256=optimized.sha256,
            imageUrl=f"/media/{file_name}",
            naturalOrientation=optimized.natural_orientation,
            caption=caption.strip(),
            uploadedAt=now,
            ownerInviteId=owner_invite_id,
            uploadedBy=uploaded_by,
        )

        state, ctx = self._begin_state()
        record = entry.model_dump()
        if blob_url:
            record["_blobUrl"] = blob_url
        state["photos"].append(record)
        state["updatedAt"] = now
        self._commit_state(state, ctx)
        return entry

    def delete_photo(self, photo_id: str) -> bool:
        state, ctx = self._begin_state()
        photos = state.get("photos", [])
        idx = next((i for i, p in enumerate(photos) if p["id"] == photo_id), None)
        if idx is None:
            return False
        removed = photos.pop(idx)
        state["updatedAt"] = utc_now_iso()
        self._commit_state(state, ctx)
        self._delete_media(removed)
        return True

    def reorder_photos(self, ordered_ids: list[str]) -> list[PhotoEntry]:
        state, ctx = self._begin_state()
        by_id = {p["id"]: p for p in state.get("photos", [])}
        reordered = [by_id[pid] for pid in ordered_ids if pid in by_id]
        seen = {p["id"] for p in reordered}
        for p in state.get("photos", []):
            if p["id"] not in seen:
                reordered.append(p)
        state["photos"] = reordered
        state["updatedAt"] = utc_now_iso()
        self._commit_state(state, ctx)
        return [PhotoEntry.model_validate(p) for p in reordered]

    # ----- Invites & Scoped Guest Operations -----

    def list_invites(self) -> list[dict[str, Any]]:
        state, _ = self._begin_state()
        photos = state.get("photos", [])
        counts: dict[str, int] = {}
        for p in photos:
            oid = p.get("ownerInviteId")
            if oid:
                counts[oid] = counts.get(oid, 0) + 1
        result: list[dict[str, Any]] = []
        for inv in state.get("invites", []):
            item = InviteEntry.model_validate(inv).model_dump()
            item["usedCount"] = counts.get(item["id"], 0)
            result.append(item)
        return result

    def create_invite(self, payload: InviteCreate) -> dict[str, Any]:
        state, ctx = self._begin_state()
        now = utc_now_iso()
        entry = InviteEntry(
            id=f"inv_{uuid.uuid4().hex[:8]}",
            code=secrets.token_urlsafe(12),
            name=payload.name.strip(),
            maxPhotos=payload.maxPhotos,
            active=True,
            createdAt=now,
        )
        state.setdefault("invites", []).append(entry.model_dump())
        state["updatedAt"] = now
        self._commit_state(state, ctx)
        out = entry.model_dump()
        out["usedCount"] = 0
        return out

    def update_invite(self, invite_id: str, payload: InviteUpdate) -> Optional[dict[str, Any]]:
        state, ctx = self._begin_state()
        for inv in state.get("invites", []):
            if inv["id"] == invite_id:
                if payload.name is not None:
                    inv["name"] = payload.name.strip()
                if payload.maxPhotos is not None:
                    inv["maxPhotos"] = payload.maxPhotos
                if payload.active is not None:
                    inv["active"] = payload.active
                state["updatedAt"] = utc_now_iso()
                self._commit_state(state, ctx)
                used = sum(1 for p in state.get("photos", []) if p.get("ownerInviteId") == invite_id)
                out = InviteEntry.model_validate(inv).model_dump()
                out["usedCount"] = used
                return out
        return None

    def delete_invite(self, invite_id: str) -> bool:
        """Delete an invite while keeping all photos previously uploaded by that guest."""
        state, ctx = self._begin_state()
        invites = state.get("invites", [])
        idx = next((i for i, inv in enumerate(invites) if inv["id"] == invite_id), None)
        if idx is None:
            return False
        invites.pop(idx)
        state["updatedAt"] = utc_now_iso()
        self._commit_state(state, ctx)
        return True

    def get_guest_context(self, code: str) -> Optional[tuple[InviteEntry, list[PhotoEntry]]]:
        state, _ = self._begin_state()
        inv_raw = next((i for i in state.get("invites", []) if i.get("code") == code), None)
        if inv_raw is None:
            return None
        invite = InviteEntry.model_validate(inv_raw)
        owned = [
            PhotoEntry.model_validate(p)
            for p in state.get("photos", [])
            if p.get("ownerInviteId") == invite.id
        ]
        return invite, owned

    def add_guest_photo(
        self,
        code: str,
        raw_bytes: bytes,
        caption: str = "",
        preset: str = "balanced",
    ) -> Optional[PhotoEntry]:
        ctx_pair = self.get_guest_context(code)
        if ctx_pair is None:
            return None
        invite, owned = ctx_pair
        if not invite.active:
            raise InviteInactiveError("This invite link is currently paused.")
        if len(owned) >= invite.maxPhotos:
            raise QuotaExceededError(
                f"Photo limit reached ({invite.maxPhotos}/{invite.maxPhotos}). Delete an older photo to add a new one."
            )
        return self.add_photo(
            raw_bytes,
            caption=caption,
            preset=preset,
            owner_invite_id=invite.id,
            uploaded_by=invite.name,
        )

    def delete_guest_photo(self, code: str, photo_id: str) -> Optional[bool]:
        """Delete a photo only if it belongs to the invite.

        Returns None if invite not found, False if photo not owned/found, True if deleted.
        """
        ctx_pair = self.get_guest_context(code)
        if ctx_pair is None:
            return None
        invite, owned = ctx_pair
        if not invite.active:
            raise InviteInactiveError("This invite link is currently paused.")
        if not any(p.id == photo_id for p in owned):
            return False
        return self.delete_photo(photo_id)

    def guest_owns_media(self, code: str, filename: str) -> Optional[bool]:
        ctx_pair = self.get_guest_context(code)
        if ctx_pair is None:
            return None
        _, owned = ctx_pair
        return any(p.imageUrl == f"/media/{filename}" for p in owned)


class FrameStore(BaseFrameStore):
    """Thread-safe local JSON + media file store for Kindle Frame state."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = Path(data_dir)
        self.media_dir = self.data_dir / "media"
        self.state_file = self.data_dir / "state.json"
        self._lock = threading.RLock()

        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.media_dir.mkdir(parents=True, exist_ok=True)
        self._state = self._load_or_init()

    def _load_or_init(self) -> dict[str, Any]:
        if self.state_file.exists():
            raw = json.loads(self.state_file.read_text(encoding="utf-8"))
            state, migrated = self._normalize_state(raw)
            if migrated:
                self._persist(state)
            return state
        state = self._default_state()
        self._persist(state)
        return state

    def _persist(self, state: dict[str, Any]) -> None:
        tmp = self.state_file.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
        os.replace(tmp, self.state_file)

    def _begin_state(self) -> tuple[dict[str, Any], Any]:
        with self._lock:
            return json.loads(json.dumps(self._state)), None

    def _commit_state(self, state: dict[str, Any], ctx: Any) -> None:
        with self._lock:
            self._state = state
            self._persist(self._state)

    def _put_media(self, file_name: str, data: bytes) -> Optional[str]:
        (self.media_dir / file_name).write_bytes(data)
        return None

    def _delete_media(self, photo_record: dict[str, Any]) -> None:
        pid = photo_record["id"]
        for name in (f"{pid}.png", f"{pid}_portrait.png", f"{pid}_landscape.png"):
            path = self.media_dir / name
            if path.exists():
                path.unlink()

    def get_media_path(self, filename: str) -> Optional[Path]:
        safe_name = Path(filename).name
        if safe_name != filename or not safe_name.endswith(".png"):
            return None
        path = self.media_dir / safe_name
        return path if path.exists() else None

    def get_media_bytes(self, filename: str) -> Optional[bytes]:
        path = self.get_media_path(filename)
        return path.read_bytes() if path is not None else None
