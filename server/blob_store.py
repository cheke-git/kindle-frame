from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

import requests

from .store import BaseFrameStore

BLOB_API_BASE = "https://blob.vercel-storage.com"
BLOB_API_VERSION = "7"
STATE_PREFIX = "kindle-frame/state"
MEDIA_PREFIX = "kindle-frame/media/"


class VercelBlobStore(BaseFrameStore):
    """Zero-database persistent store backed by Vercel Blob (versioned state.json + PNGs).

    Inherits all business logic (config, notes, photos, invites) from BaseFrameStore.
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

    def _begin_state(self) -> tuple[dict[str, Any], list[str]]:
        blobs = [
            b for b in self._list_blobs(STATE_PREFIX, limit=50)
            if str(b.get("pathname", "")).endswith(".json")
        ]
        blobs.sort(key=lambda b: b.get("uploadedAt", ""), reverse=True)
        urls = [b["url"] for b in blobs if b.get("url")]

        for url in urls:
            resp = requests.get(url, timeout=self.timeout)
            if resp.status_code == 200:
                state, _ = self._normalize_state(resp.json())
                return state, urls

        state = self._default_state()
        self._commit_state(state, [])
        return state, []

    def _commit_state(self, state: dict[str, Any], ctx: Any) -> None:
        old_urls: list[str] = ctx or []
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

    def _put_media(self, file_name: str, data: bytes) -> Optional[str]:
        blob_url = self._put_blob(
            f"{MEDIA_PREFIX}{file_name}",
            data,
            content_type="image/png",
            cache_max_age=31536000,
            random_suffix=False,
        )
        self._media_urls[file_name] = blob_url
        return blob_url

    def _delete_media(self, photo_record: dict[str, Any]) -> None:
        pid = photo_record["id"]
        file_name = f"{pid}.png"
        blob_url = photo_record.get("_blobUrl") or self._find_blob_url(f"{MEDIA_PREFIX}{file_name}")
        if blob_url:
            try:
                self._delete_urls([blob_url])
            except Exception:
                pass
        self._media_urls.pop(file_name, None)

    def get_media_bytes(self, filename: str) -> Optional[bytes]:
        safe_name = Path(filename).name
        if safe_name != filename or not safe_name.endswith(".png"):
            return None

        url = self._media_urls.get(safe_name)
        if not url:
            state, _ = self._begin_state()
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
        return resp.content if resp.status_code == 200 else None
