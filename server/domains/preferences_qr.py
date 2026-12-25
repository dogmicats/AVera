"""M3.5c Cloud User Preferences & Mobile QR Scan Short-Code Authorization Login (M4 Strong Dependencies)."""

from __future__ import annotations

import datetime as dt
import json
import secrets
import string
from typing import Any

from server.auth import AuthService
from server.config import REPO_ROOT
from server.db.connection import DatabaseManager, utc_now_iso


def load_official_theme_keys() -> tuple[tuple[str, ...], str]:
    """Dynamically load official theme keys & defaultTheme from packages/design-tokens/tokens.json (P0-6)."""
    fallback = ("rose", "violet", "indigo", "teal", "mint", "amber", "coral", "graphite")
    tokens_file = REPO_ROOT / "packages" / "design-tokens" / "tokens.json"
    try:
        data = json.loads(tokens_file.read_text(encoding="utf-8"))
        keys = tuple(str(p["key"]).strip().lower() for p in (data.get("palettes") or []) if p.get("key"))
        default_th = str(data.get("defaultTheme") or "rose").strip().lower()
        if keys:
            return keys, (default_th if default_th in keys else keys[0])
    except Exception:
        pass
    return fallback, "rose"


OFFICIAL_THEME_KEYS, DEFAULT_THEME_KEY = load_official_theme_keys()

DEFAULT_USER_PREFERENCES: dict[str, Any] = {
    "card_title_fields": ["number", "title", "actors"],  # DESIGN_UI_RULES.md §2.1 default
    "card_title_separator": " · ",
    "theme": DEFAULT_THEME_KEY,
    "home_modules": ["hero", "continue", "recommend", "libraries", "rows"],
    "daily_preset": "balanced",
    "explore_ratio": 0.25,
    "grid_columns": 3,
    "still_columns": 2,
}

_QR_ALPHABET = string.ascii_uppercase + string.digits
_QR_TTL_SECONDS = 300


class PreferencesAndQRService:
    """Manages cloud-synced user UI preferences and mobile QR authorization short-code login."""

    def __init__(self, db: DatabaseManager, auth: AuthService) -> None:
        self.db = db
        self.auth = auth

    # ------------------------------------------------------------------
    # Cloud User Preferences (`GET/PUT /api/v1/user/preferences`)
    # ------------------------------------------------------------------

    def get_preferences(self, user_id: int = 1) -> dict[str, Any]:
        merged = dict(DEFAULT_USER_PREFERENCES)
        updated_at = ""
        with self.db.user_db() as uconn:
            row = uconn.execute(
                "SELECT prefs_json, updated_at FROM user_preferences WHERE user_id = ?",
                (user_id,),
            ).fetchone()
        if row:
            updated_at = str(row["updated_at"] or "")
            try:
                saved = json.loads(row["prefs_json"] or "{}")
                if isinstance(saved, dict):
                    merged.update(saved)
            except Exception:
                pass
        return {"ok": True, "preferences": merged, "updated_at": updated_at}

    def update_preferences(self, patch: dict[str, Any], user_id: int = 1) -> dict[str, Any]:
        cur = self.get_preferences(user_id=user_id)["preferences"]
        allowed_title_fields = {
            "number",
            "title",
            "original_title",
            "actors",
            "release",
            "release_date",
            "year",
            "studio",
            "series",
        }
        if "card_title_fields" in patch and isinstance(patch["card_title_fields"], list):
            cleaned = [str(f) for f in patch["card_title_fields"] if str(f) in allowed_title_fields]
            if cleaned:
                cur["card_title_fields"] = cleaned[:5]
        if "card_title_separator" in patch:
            cur["card_title_separator"] = str(patch["card_title_separator"] or " · ")[:8]
        if "theme" in patch:
            th = str(patch["theme"] or DEFAULT_THEME_KEY).strip().lower()
            valid_keys, default_th = load_official_theme_keys()
            cur["theme"] = th if th in valid_keys else default_th
        if "home_modules" in patch and isinstance(patch["home_modules"], list):
            cur["home_modules"] = [str(m)[:32] for m in patch["home_modules"][:12] if str(m).strip()]
        if "daily_preset" in patch and str(patch["daily_preset"]) in ("taste", "balanced", "explore"):
            cur["daily_preset"] = str(patch["daily_preset"])
        if "explore_ratio" in patch and patch["explore_ratio"] is not None:
            cur["explore_ratio"] = round(max(0.0, min(0.5, float(patch["explore_ratio"]))), 3)
        if "grid_columns" in patch and patch["grid_columns"] is not None:
            cur["grid_columns"] = max(2, min(4, int(patch["grid_columns"])))
        if "still_columns" in patch and patch["still_columns"] is not None:
            cur["still_columns"] = max(1, min(4, int(patch["still_columns"])))
        # Allow extensible client-safe UI keys prefixed with `ui_`
        for k, v in patch.items():
            if isinstance(k, str) and k.startswith("ui_") and len(k) <= 40:
                cur[k] = v

        now = utc_now_iso()
        with self.db.user_db() as uconn:
            uconn.execute(
                "INSERT INTO user_preferences(user_id, prefs_json, updated_at) VALUES(?,?,?) "
                "ON CONFLICT(user_id) DO UPDATE SET prefs_json=excluded.prefs_json, updated_at=excluded.updated_at",
                (user_id, json.dumps(cur, ensure_ascii=False), now),
            )
        return {"ok": True, "preferences": cur, "updated_at": now}

    # ------------------------------------------------------------------
    # Mobile QR Scan Short-Code Login (`create` -> `approve` -> `poll`)
    # ------------------------------------------------------------------

    _QR_MAX_PENDING = 40
    _QR_CREATE_WINDOW = 60.0
    _QR_CREATE_LIMIT = 20
    _QR_POLL_WINDOW = 60.0
    _QR_POLL_LIMIT = 90

    def _check_qr_rate(self, bucket: str, ip: str, limit: int, window: float) -> None:
        import time as _time
        import threading as _threading
        lock = getattr(self, "_qr_rl_lock", None)
        if lock is None:
            lock = _threading.Lock()
            self._qr_rl_lock = lock
            self._qr_rl_hits: dict[tuple[str, str], list[float]] = {}
        key = (bucket, (ip or "local").strip())
        now = _time.monotonic()
        with lock:
            hits = [ts for ts in self._qr_rl_hits.get(key, []) if now - ts < window]
            if len(hits) >= limit:
                raise PermissionError("请求过于频繁，请稍后再试")
            hits.append(now)
            self._qr_rl_hits[key] = hits
            if len(self._qr_rl_hits) > 512:
                self._qr_rl_hits = {k: v for k, v in self._qr_rl_hits.items() if v and now - v[-1] < window}

    def create_qr_session(self, *, device_name: str = "Mobile App", ip: str = "") -> dict[str, Any]:
        self._check_qr_rate("create", ip, self._QR_CREATE_LIMIT, self._QR_CREATE_WINDOW)
        code = "".join(secrets.choice(_QR_ALPHABET) for _ in range(8))
        poll_secret = secrets.token_urlsafe(24)
        now_dt = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
        now_iso = now_dt.isoformat().replace("+00:00", "Z")
        exp_iso = (now_dt + dt.timedelta(seconds=_QR_TTL_SECONDS)).isoformat().replace("+00:00", "Z")
        with self.db.user_db() as uconn:
            uconn.execute("DELETE FROM qr_login_sessions WHERE expires_at < ?", (now_iso,))
            pending_cnt = int(
                uconn.execute("SELECT COUNT(*) AS c FROM qr_login_sessions WHERE state = 'pending'").fetchone()["c"] or 0
            )
            if pending_cnt >= self._QR_MAX_PENDING:
                uconn.execute(
                    "DELETE FROM qr_login_sessions WHERE code IN ("
                    "SELECT code FROM qr_login_sessions WHERE state = 'pending' ORDER BY created_at ASC LIMIT ?)",
                    (pending_cnt - self._QR_MAX_PENDING + 1,),
                )
            uconn.execute(
                "INSERT INTO qr_login_sessions(code, state, device_name, created_at, expires_at) VALUES(?, 'pending', ?, ?, ?)",
                (code, (device_name or "Mobile App").strip()[:64], now_iso, exp_iso),
            )
        secrets_map = getattr(self, "_qr_poll_secrets", None)
        if secrets_map is None:
            secrets_map = {}
            self._qr_poll_secrets = secrets_map
        secrets_map[code] = poll_secret
        if len(secrets_map) > 128:
            for k in list(secrets_map.keys())[:-64]:
                secrets_map.pop(k, None)
        return {
            "ok": True,
            "code": code,
            "poll_secret": poll_secret,
            "state": "pending",
            "qr_uri": f"avera://qr-login?code={code}",
            "expires_in": _QR_TTL_SECONDS,
            "expires_at": exp_iso,
        }

    def approve_qr_session(self, code: str, *, user_id: int, role: str, ip: str = "") -> dict[str, Any]:
        c = (code or "").strip().upper()
        now_iso = utc_now_iso()
        with self.db.user_db() as uconn:
            uconn.execute("BEGIN IMMEDIATE")
            row = uconn.execute("SELECT * FROM qr_login_sessions WHERE code = ?", (c,)).fetchone()
            if not row:
                raise FileNotFoundError("扫码短码不存在或已失效")
            if str(row["expires_at"]) < now_iso:
                uconn.execute("UPDATE qr_login_sessions SET state = 'expired' WHERE code = ?", (c,))
                raise ValueError("扫码短码已过期，请在移动端刷新二维码")
            if str(row["state"]) != "pending":
                raise ValueError("该扫码短码已被使用")
            dev_name = str(row["device_name"] or "Mobile App")
            cur = uconn.execute(
                "UPDATE qr_login_sessions SET state = 'approving' WHERE code = ? AND state = 'pending'",
                (c,),
            )
            if cur.rowcount != 1:
                raise ValueError("该扫码短码已被使用")

        # Mint a real persistent device session bound to the approving user
        sess = self.auth.create_session(
            user_id=user_id,
            role=role,
            device_name=dev_name,
            device_type="mobile",
            ip=ip,
            user_agent="AVera-QR-Login",
        )
        with self.db.user_db() as uconn:
            uconn.execute(
                "UPDATE qr_login_sessions SET state = 'approved', approved_user_id = ?, bearer_token = ?, csrf_token = ? "
                "WHERE code = ? AND state = 'approving'",
                (user_id, sess["bearer_token"], sess["csrf_token"], c),
            )
        return {"ok": True, "code": c, "state": "approved", "device_name": dev_name}

    def poll_qr_session(self, code: str, *, poll_secret: str = "", ip: str = "") -> dict[str, Any]:
        self._check_qr_rate("poll", ip, self._QR_POLL_LIMIT, self._QR_POLL_WINDOW)
        c = (code or "").strip().upper()
        expected_secret = getattr(self, "_qr_poll_secrets", {}).get(c)
        if expected_secret and poll_secret and not secrets.compare_digest(poll_secret, expected_secret):
            return {"ok": False, "state": "forbidden", "detail": "轮询凭证不匹配"}
        now_iso = utc_now_iso()
        with self.db.user_db() as uconn:
            uconn.execute("BEGIN IMMEDIATE")
            row = uconn.execute("SELECT * FROM qr_login_sessions WHERE code = ?", (c,)).fetchone()
            if not row:
                return {"ok": False, "state": "expired", "detail": "短码不存在或已过期"}
            if str(row["expires_at"]) < now_iso and str(row["state"]) == "pending":
                uconn.execute("UPDATE qr_login_sessions SET state = 'expired' WHERE code = ?", (c,))
                return {"ok": True, "state": "expired"}
            st = str(row["state"])
            if st == "approved":
                bearer = str(row["bearer_token"])
                csrf = str(row["csrf_token"])
                uid = int(row["approved_user_id"])
                # One-time pickup: scrub token immediately so polling cannot replay it!
                uconn.execute(
                    "UPDATE qr_login_sessions SET state = 'consumed', bearer_token = '', csrf_token = '' "
                    "WHERE code = ? AND state = 'approved'",
                    (c,),
                )
                getattr(self, "_qr_poll_secrets", {}).pop(c, None)
                return {
                    "ok": True,
                    "state": "approved",
                    "user_id": uid,
                    "bearer_token": bearer,
                    "csrf_token": csrf,
                }
            return {"ok": True, "state": "pending" if st == "approving" else st}
