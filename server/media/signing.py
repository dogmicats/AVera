"""Short-lived & bucket-quantized read-only HMAC-SHA256 signed URLs (?exp=&sig=)."""

from __future__ import annotations

import hashlib
import hmac
import time

IMAGE_TTL_SEC = 86400        # 24h max lifetime (>= 18h remaining within any 6h bucket)
IMAGE_BUCKET_SEC = 21600     # 6h quantization window for stable client/ETag caching
STREAM_TTL_SEC = 43200       # 12h lifetime (prevents 60m cutoff on long 2-4h videos)
STREAM_BUCKET_SEC = 3600     # 1h quantization window


class MediaSigner:
    def __init__(self, secret: str, default_ttl_sec: int = IMAGE_TTL_SEC) -> None:
        self._secret = secret.encode("utf-8")
        self.default_ttl_sec = default_ttl_sec

    def sign(
        self,
        resource_path: str,
        ttl_sec: int | None = None,
        bucket_sec: int | None = None,
    ) -> tuple[int, str]:
        now = int(time.time())
        ttl = int(ttl_sec if ttl_sec is not None else self.default_ttl_sec)
        bsec = int(bucket_sec) if bucket_sec is not None else 0
        if bsec > 1 and ttl > 0:
            # Constant exp across the entire [k*bsec, (k+1)*bsec) window with >= (ttl - bsec) remaining
            exp = ((now // bsec) + 1) * bsec + max(0, ttl - bsec)
        else:
            exp = now + ttl
        msg = f"{resource_path}|{exp}".encode("utf-8")
        sig = hmac.new(self._secret, msg, hashlib.sha256).hexdigest()[:32]
        return exp, sig

    def signed_url(
        self,
        resource_path: str,
        ttl_sec: int | None = None,
        bucket_sec: int | None = None,
    ) -> str:
        exp, sig = self.sign(resource_path, ttl_sec=ttl_sec, bucket_sec=bucket_sec)
        sep = "&" if "?" in resource_path else "?"
        return f"{resource_path}{sep}exp={exp}&sig={sig}"

    def signed_image_url(self, resource_path: str) -> str:
        return self.signed_url(resource_path, ttl_sec=IMAGE_TTL_SEC, bucket_sec=IMAGE_BUCKET_SEC)

    def signed_stream_url(self, resource_path: str, ttl_sec: int | None = None) -> str:
        ttl = STREAM_TTL_SEC if ttl_sec is None else max(60, int(ttl_sec))
        bsec = STREAM_BUCKET_SEC if ttl >= STREAM_BUCKET_SEC * 2 else 0
        return self.signed_url(resource_path, ttl_sec=ttl, bucket_sec=bsec)

    def verify(self, resource_path: str, exp: int, sig: str) -> bool:
        if not sig or exp < int(time.time()):
            return False
        msg = f"{resource_path}|{exp}".encode("utf-8")
        expected = hmac.new(self._secret, msg, hashlib.sha256).hexdigest()[:32]
        return hmac.compare_digest(expected, sig)
