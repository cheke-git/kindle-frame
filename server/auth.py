from __future__ import annotations

import hashlib
import hmac
import os
import time
from typing import Optional

from fastapi import HTTPException, Request, Response

COOKIE_NAME = "kf_session"
SESSION_TTL_SECONDS = 60 * 60 * 24 * 30  # 30 days


class AuthConfig:
    """Lightweight password (browser cookie) + bearer token (Kindle) protection.

    If neither ADMIN_PASSWORD nor KINDLE_TOKEN is configured, auth is disabled
    for frictionless local LAN development.
    """

    def __init__(
        self,
        admin_password: Optional[str] = None,
        kindle_token: Optional[str] = None,
        session_secret: Optional[str] = None,
    ) -> None:
        self.admin_password = (
            admin_password if admin_password is not None else os.environ.get("ADMIN_PASSWORD", "")
        ).strip()
        self.kindle_token = (
            kindle_token if kindle_token is not None else os.environ.get("KINDLE_TOKEN", "")
        ).strip()
        raw_secret = (
            session_secret
            if session_secret is not None
            else os.environ.get("SESSION_SECRET", "")
        ).strip()
        # Derive a deterministic signing key from secret/password so serverless instances agree
        seed = raw_secret or f"kf:{self.admin_password}:{self.kindle_token}"
        self._signing_key = hashlib.sha256(seed.encode("utf-8")).digest()

    @property
    def enabled(self) -> bool:
        return bool(self.admin_password or self.kindle_token)

    def _sign(self, payload: str) -> str:
        return hmac.new(self._signing_key, payload.encode("utf-8"), hashlib.sha256).hexdigest()

    def make_session_token(self) -> str:
        exp = int(time.time()) + SESSION_TTL_SECONDS
        payload = f"admin:{exp}"
        return f"{payload}.{self._sign(payload)}"

    def verify_session_token(self, token: Optional[str]) -> bool:
        if not token or "." not in token:
            return False
        payload, sig = token.rsplit(".", 1)
        if not hmac.compare_digest(sig, self._sign(payload)):
            return False
        try:
            _, exp_str = payload.split(":", 1)
            return int(exp_str) > int(time.time())
        except ValueError:
            return False

    def verify_password(self, candidate: str) -> bool:
        if not self.admin_password:
            return True
        return hmac.compare_digest(candidate, self.admin_password)

    def verify_bearer(self, auth_header: Optional[str]) -> bool:
        if not auth_header or not auth_header.startswith("Bearer "):
            return False
        token = auth_header[7:].strip()
        if self.kindle_token and hmac.compare_digest(token, self.kindle_token):
            return True
        if self.admin_password and hmac.compare_digest(token, self.admin_password):
            return True
        return False

    def is_authenticated(self, request: Request) -> bool:
        if not self.enabled:
            return True
        if self.verify_session_token(request.cookies.get(COOKIE_NAME)):
            return True
        if self.verify_bearer(request.headers.get("authorization")):
            return True
        return False

    def require_auth(self, request: Request) -> None:
        if not self.is_authenticated(request):
            raise HTTPException(status_code=401, detail="Authentication required")

    def set_session_cookie(self, response: Response, request: Request) -> None:
        is_https = (
            request.url.scheme == "https"
            or request.headers.get("x-forwarded-proto", "") == "https"
        )
        response.set_cookie(
            key=COOKIE_NAME,
            value=self.make_session_token(),
            max_age=SESSION_TTL_SECONDS,
            httponly=True,
            samesite="lax",
            secure=is_https,
            path="/",
        )

    def clear_session_cookie(self, response: Response) -> None:
        response.delete_cookie(key=COOKIE_NAME, path="/")
