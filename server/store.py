from __future__ import annotations

import json
import os
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from .image_optimizer import optimize_photo_for_pw2
from .models import (
    ConfigPatch,
    FrameConfig,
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


class FrameStore:
    """Thread-safe JSON + media file store for Kindle Frame state."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = Path(data_dir)
        self.media_dir = self.data_dir / "media"
        self.state_file = self.data_dir / "state.json"
        self._lock = threading.RLock()

        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.media_dir.mkdir(parents=True, exist_ok=True)
        self._state = self._load_or_init()

    def _default_state(self) -> dict[str, Any]:
        now = utc_now_iso()
        return {
            "version": 1,
            "updatedAt": now,
            "configUpdatedAt": now,
            "config": FrameConfig().model_dump(),
            "notes": [],
            "photos": [],
        }

    def _load_or_init(self) -> dict[str, Any]:
        if self.state_file.exists():
            raw = json.loads(self.state_file.read_text(encoding="utf-8"))
            raw["config"] = FrameConfig.model_validate(raw.get("config", {})).model_dump()
            raw.setdefault("version", 1)
            raw.setdefault("updatedAt", utc_now_iso())
            raw.setdefault("configUpdatedAt", raw["updatedAt"])
            migrated = False
            # Migrate legacy single latestNote -> notes[]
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

            raw.setdefault("photos", [])
            # Migrate legacy 2-variant entries if present
            for p in raw["photos"]:
                if "imageUrl" not in p:
                    p["imageUrl"] = p.get("portraitUrl") or p.get("landscapeUrl") or f"/media/{p['id']}.png"
                    p.setdefault("naturalOrientation", "portrait")
                    p.pop("portraitUrl", None)
                    p.pop("landscapeUrl", None)
                    migrated = True
            if migrated:
                self._persist(raw)
            return raw

        state = self._default_state()
        self._persist(state)
        return state

    def _persist(self, state: dict[str, Any]) -> None:
        tmp = self.state_file.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
        os.replace(tmp, self.state_file)

    def get_snapshot(self) -> dict[str, Any]:
        with self._lock:
            return json.loads(json.dumps(self._state))

    def patch_config(self, patch: ConfigPatch) -> tuple[bool, FrameConfig, str]:
        """Apply partial config update using configUpdatedAt last-write-wins.

        Returns (applied, current_config, current_config_updated_at).
        """
        with self._lock:
            server_ts = self._state["configUpdatedAt"]
            if patch.configUpdatedAt is not None:
                incoming_dt = _parse_iso(patch.configUpdatedAt)
                server_dt = _parse_iso(server_ts)
                if incoming_dt < server_dt:
                    return (
                        False,
                        FrameConfig.model_validate(self._state["config"]),
                        server_ts,
                    )

            current = FrameConfig.model_validate(self._state["config"]).model_dump()
            updates = patch.model_dump(exclude_none=True, exclude={"configUpdatedAt"})

            for key, value in updates.items():
                if isinstance(value, dict) and isinstance(current.get(key), dict):
                    current[key].update(value)
                else:
                    current[key] = value

            validated = FrameConfig.model_validate(current)
            new_ts = patch.configUpdatedAt or utc_now_iso()
            self._state["config"] = validated.model_dump()
            self._state["configUpdatedAt"] = new_ts
            self._state["updatedAt"] = utc_now_iso()
            self._persist(self._state)
            return True, validated, new_ts

    def set_note(self, payload: NoteCreate) -> Note:
        """Append a new unread note to the front of the inbox (keeping up to 30)."""
        with self._lock:
            now = utc_now_iso()
            note = Note(
                id=f"n_{uuid.uuid4().hex[:8]}",
                text=payload.text.strip(),
                author=payload.author.strip(),
                createdAt=now,
                read=False,
            )
            notes = self._state.setdefault("notes", [])
            notes.insert(0, note.model_dump())
            del notes[30:]
            self._state["updatedAt"] = now
            self._persist(self._state)
            return note

    def set_note_read(self, note_id: str, read: bool) -> Optional[Note]:
        with self._lock:
            for item in self._state.get("notes", []):
                if item["id"] == note_id:
                    item["read"] = bool(read)
                    self._state["updatedAt"] = utc_now_iso()
                    self._persist(self._state)
                    return Note.model_validate(item)
            return None

    def mark_all_notes_read(self) -> int:
        with self._lock:
            changed = 0
            for item in self._state.get("notes", []):
                if not item.get("read", False):
                    item["read"] = True
                    changed += 1
            if changed:
                self._state["updatedAt"] = utc_now_iso()
                self._persist(self._state)
            return changed

    def delete_note(self, note_id: str) -> bool:
        with self._lock:
            notes = self._state.get("notes", [])
            idx = next((i for i, n in enumerate(notes) if n["id"] == note_id), None)
            if idx is None:
                return False
            notes.pop(idx)
            self._state["updatedAt"] = utc_now_iso()
            self._persist(self._state)
            return True

    def clear_note(self) -> None:
        with self._lock:
            self._state["notes"] = []
            self._state["updatedAt"] = utc_now_iso()
            self._persist(self._state)

    def add_photo(self, raw_bytes: bytes, caption: str = "", preset: str = "balanced") -> PhotoEntry:
        optimized = optimize_photo_for_pw2(raw_bytes, preset=preset)
        photo_id = f"p_{uuid.uuid4().hex[:8]}"
        file_name = f"{photo_id}.png"

        (self.media_dir / file_name).write_bytes(optimized.png_bytes)

        now = utc_now_iso()
        entry = PhotoEntry(
            id=photo_id,
            sha256=optimized.sha256,
            imageUrl=f"/media/{file_name}",
            naturalOrientation=optimized.natural_orientation,
            caption=caption.strip(),
            uploadedAt=now,
        )

        with self._lock:
            self._state["photos"].append(entry.model_dump())
            self._state["updatedAt"] = now
            self._persist(self._state)
        return entry

    def delete_photo(self, photo_id: str) -> bool:
        with self._lock:
            photos = self._state["photos"]
            idx = next((i for i, p in enumerate(photos) if p["id"] == photo_id), None)
            if idx is None:
                return False

            photos.pop(idx)
            self._state["updatedAt"] = utc_now_iso()
            self._persist(self._state)

        for name in (f"{photo_id}.png", f"{photo_id}_portrait.png", f"{photo_id}_landscape.png"):
            path = self.media_dir / name
            if path.exists():
                path.unlink()
        return True

    def reorder_photos(self, ordered_ids: list[str]) -> list[PhotoEntry]:
        with self._lock:
            by_id = {p["id"]: p for p in self._state["photos"]}
            reordered = [by_id[pid] for pid in ordered_ids if pid in by_id]
            seen = {p["id"] for p in reordered}
            # Preserve any photos omitted from the order list at the end
            for p in self._state["photos"]:
                if p["id"] not in seen:
                    reordered.append(p)

            self._state["photos"] = reordered
            self._state["updatedAt"] = utc_now_iso()
            self._persist(self._state)
            return [PhotoEntry.model_validate(p) for p in reordered]

    def get_media_path(self, filename: str) -> Optional[Path]:
        # Prevent path traversal
        safe_name = Path(filename).name
        if safe_name != filename or not safe_name.endswith(".png"):
            return None
        path = self.media_dir / safe_name
        return path if path.exists() else None

    def get_media_bytes(self, filename: str) -> Optional[bytes]:
        path = self.get_media_path(filename)
        return path.read_bytes() if path is not None else None
