from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any, Optional

import requests

from .image_optimizer import optimize_photo_for_pw2
from .models import (
    ConfigPatch,
    FrameConfig,
    Note,
    NoteCreate,
    PhotoEntry,
)
from .store import _parse_iso, utc_now_iso

BLOB_API_BASE = "https://blob.vercel-storage.com"
BLOB_API_VERSION = "7"
STATE_PREFIX = "kindle-frame/state"
MEDIA_PREFIX = "kindle-frame/media/"


class VercelBlobStore:
    """Zero-database persistent store backed by Vercel Blob (versioned state.json + PNGs).

    Every state write uses a unique random suffix (`x-add-random-suffix: 1`) so Vercel's
    Blob CDN never serves a stale cached state.json, and older state snapshots are pruned.
    """

    def __init__(self, token: str, timeout_seconds: float = 15.0) -> None:
        self.token = token.strip()
        self.timeout = timeout_seconds
        self._media_urls: dict[str, str] = {}

    def _headers(self, extra: Optional[dict[str, str]] = None) -> dict[str, str]:
        h = {
            "Authorization": f"Bearer {self.token}",
            "x-api-version": BLOB_API_VERSION,
        }
        if extra:
            h.update(extra)
        return h

    def _put_blob(
        self,
        pathname: str,
        data: bytes,
        content_type: str,
        cache_max_age: int = 0,
        random_suffix: bool = False,
    ) -> str:
        resp = requests.put(
            f"{BLOB_API_BASE}/{pathname.lstrip('/')}",
            data=data,
            headers=self._headers(
                {
                    "x-content-type": content_type,
                    "x-add-random-suffix": "1" if random_suffix else "0",
                    "x-allow-overwrite": "1",
                    "x-cache-control-max-age": str(cache_max_age),
                }
            ),
            timeout=self.timeout,
        )
        resp.raise_for_status()
        return resp.json()["url"]

    def _delete_urls(self, urls: list[str]) -> None:
        if not urls:
            return
        resp = requests.post(
            f"{BLOB_API_BASE}/delete",
            json={"urls": urls},
            headers=self._headers({"Content-Type": "application/json"}),
            timeout=self.timeout,
        )
        resp.raise_for_status()

    def _list_blobs(self, prefix: str, limit: int = 50) -> list[dict[str, Any]]:
        resp = requests.get(
            BLOB_API_BASE,
            params={"prefix": prefix, "limit": limit},
            headers=self._headers(),
            timeout=self.timeout,
        )
        resp.raise_for_status()
        return resp.json().get("blobs", [])

    def _find_blob_url(self, pathname: str) -> Optional[str]:
        for item in self._list_blobs(pathname, limit=10):
            if item.get("pathname") == pathname:
                return item.get("url")
        return None

    def _list_state_blobs_newest_first(self) -> list[dict[str, Any]]:
        blobs = [
            b for b in self._list_blobs(STATE_PREFIX, limit=50)
            if str(b.get("pathname", "")).endswith(".json")
        ]
        blobs.sort(key=lambda b: b.get("uploadedAt", ""), reverse=True)
        return blobs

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

    def _load_state(self) -> tuple[dict[str, Any], list[str]]:
        """Load the latest strongly-consistent state snapshot and return (state, existing_urls)."""
        blobs = self._list_state_blobs_newest_first()
        urls = [b["url"] for b in blobs if b.get("url")]

        for url in urls:
            resp = requests.get(url, timeout=self.timeout)
            if resp.status_code == 200:
                raw = resp.json()
                raw["config"] = FrameConfig.model_validate(raw.get("config", {})).model_dump()
                raw.setdefault("version", 1)
                raw.setdefault("updatedAt", utc_now_iso())
                raw.setdefault("configUpdatedAt", raw["updatedAt"])
                raw.setdefault("notes", [])
                raw.setdefault("photos", [])
                return raw, urls

        state = self._default_state()
        self._save_state(state, old_urls=[])
        return state, []

    def _save_state(self, state: dict[str, Any], old_urls: list[str]) -> None:
        """Write a brand-new immutable state snapshot URL (zero CDN staleness) and prune old ones."""
        body = json.dumps(state, indent=2).encode("utf-8")
        new_url = self._put_blob(
            f"{STATE_PREFIX}.json",
            body,
            content_type="application/json",
            cache_max_age=31536000,
            random_suffix=True,
        )
        to_delete = [u for u in old_urls if u != new_url]
        if to_delete:
            try:
                self._delete_urls(to_delete)
            except Exception:
                pass

    def get_snapshot(self) -> dict[str, Any]:
        state, _ = self._load_state()
        return state

    def patch_config(self, patch: ConfigPatch) -> tuple[bool, FrameConfig, str]:
        state, old_urls = self._load_state()
        server_ts = state["configUpdatedAt"]
        if patch.configUpdatedAt is not None:
            incoming_dt = _parse_iso(patch.configUpdatedAt)
            server_dt = _parse_iso(server_ts)
            if incoming_dt < server_dt:
                return (
                    False,
                    FrameConfig.model_validate(state["config"]),
                    server_ts,
                )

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
        self._save_state(state, old_urls)
        return True, validated, new_ts

    def set_note(self, payload: NoteCreate) -> Note:
        state, old_urls = self._load_state()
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
        self._save_state(state, old_urls)
        return note

    def set_note_read(self, note_id: str, read: bool) -> Optional[Note]:
        state, old_urls = self._load_state()
        for item in state.get("notes", []):
            if item["id"] == note_id:
                item["read"] = bool(read)
                state["updatedAt"] = utc_now_iso()
                self._save_state(state, old_urls)
                return Note.model_validate(item)
        return None

    def mark_all_notes_read(self) -> int:
        state, old_urls = self._load_state()
        changed = 0
        for item in state.get("notes", []):
            if not item.get("read", False):
                item["read"] = True
                changed += 1
        if changed:
            state["updatedAt"] = utc_now_iso()
            self._save_state(state, old_urls)
        return changed

    def delete_note(self, note_id: str) -> bool:
        state, old_urls = self._load_state()
        notes = state.get("notes", [])
        idx = next((i for i, n in enumerate(notes) if n["id"] == note_id), None)
        if idx is None:
            return False
        notes.pop(idx)
        state["updatedAt"] = utc_now_iso()
        self._save_state(state, old_urls)
        return True

    def clear_note(self) -> None:
        state, old_urls = self._load_state()
        state["notes"] = []
        state["updatedAt"] = utc_now_iso()
        self._save_state(state, old_urls)

    def add_photo(self, raw_bytes: bytes, caption: str = "", preset: str = "balanced") -> PhotoEntry:
        optimized = optimize_photo_for_pw2(raw_bytes, preset=preset)
        photo_id = f"p_{uuid.uuid4().hex[:8]}"
        file_name = f"{photo_id}.png"
        blob_url = self._put_blob(
            f"{MEDIA_PREFIX}{file_name}",
            optimized.png_bytes,
            content_type="image/png",
            cache_max_age=31536000,
            random_suffix=False,
        )
        self._media_urls[file_name] = blob_url

        now = utc_now_iso()
        entry = PhotoEntry(
            id=photo_id,
            sha256=optimized.sha256,
            imageUrl=f"/media/{file_name}",
            naturalOrientation=optimized.natural_orientation,
            caption=caption.strip(),
            uploadedAt=now,
        )

        state, old_urls = self._load_state()
        record = entry.model_dump()
        record["_blobUrl"] = blob_url
        state["photos"].append(record)
        state["updatedAt"] = now
        self._save_state(state, old_urls)
        return entry

    def delete_photo(self, photo_id: str) -> bool:
        state, old_urls = self._load_state()
        photos = state.get("photos", [])
        idx = next((i for i, p in enumerate(photos) if p["id"] == photo_id), None)
        if idx is None:
            return False

        removed = photos.pop(idx)
        state["updatedAt"] = utc_now_iso()
        self._save_state(state, old_urls)

        blob_url = removed.get("_blobUrl") or self._find_blob_url(f"{MEDIA_PREFIX}{photo_id}.png")
        if blob_url:
            try:
                self._delete_urls([blob_url])
            except Exception:
                pass
        self._media_urls.pop(f"{photo_id}.png", None)
        return True

    def reorder_photos(self, ordered_ids: list[str]) -> list[PhotoEntry]:
        state, old_urls = self._load_state()
        by_id = {p["id"]: p for p in state.get("photos", [])}
        reordered = [by_id[pid] for pid in ordered_ids if pid in by_id]
        seen = {p["id"] for p in reordered}
        for p in state.get("photos", []):
            if p["id"] not in seen:
                reordered.append(p)
        state["photos"] = reordered
        state["updatedAt"] = utc_now_iso()
        self._save_state(state, old_urls)
        return [PhotoEntry.model_validate(p) for p in reordered]

    def get_media_bytes(self, filename: str) -> Optional[bytes]:
        safe_name = Path(filename).name
        if safe_name != filename or not safe_name.endswith(".png"):
            return None

        url = self._media_urls.get(safe_name)
        if not url:
            state, _ = self._load_state()
            for p in state.get("photos", []):
                if p.get("imageUrl") == f"/media/{safe_name}" and p.get("_blobUrl"):
                    url = p["_blobUrl"]
                    break
            if not url:
                url = self._find_blob_url(f"{MEDIA_PREFIX}{safe_name}")
            if url:
                self._media_urls[safe_name] = url

        if not url:
            return None

        resp = requests.get(url, timeout=self.timeout)
        if resp.status_code != 200:
            return None
        return resp.content
