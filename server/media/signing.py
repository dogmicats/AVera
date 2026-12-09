"""Short-lived read-only HMAC-SHA256 signed URLs (?exp=&sig=) for media & thumbnails."""

from __future__ import annotations

import hashlib
import hmac
import time


class MediaSigner:
    def __init__(self, secret: str, default_ttl_sec: int = 3600) -> None:
        self._secret = secret.encode("utf-8")
        self.default_ttl_sec = default_ttl_sec

    def sign(self, resource_path: str, ttl_sec: int | None = None) -> tuple[int, str]:
        exp = int(time.time()) + int(ttl_sec if ttl_sec is not None else self.default_ttl_sec)
        msg = f"{resource_path}|{exp}".encode("utf-8")
        sig = hmac.new(self._secret, msg, hashlib.sha256).hexdigest()[:32]
        return exp, sig

    def signed_url(self, resource_path: str, ttl_sec: int | None = None) -> str:
        exp, sig = self.sign(resource_path, ttl_sec=ttl_sec)
        sep = "&" if "?" in resource_path else "?"
        return f"{resource_path}{sep}exp={exp}&sig={sig}"

    def verify(self, resource_path: str, exp: int, sig: str) -> bool:
        if not sig or exp < int(time.time()):
            return False
        msg = f"{resource_path}|{exp}".encode("utf-8")
        expected = hmac.new(self._secret, msg, hashlib.sha256).hexdigest()[:32]
        return hmac.compare_digest(expected, sig)
