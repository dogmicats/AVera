"""Authentication, RBAC (admin/viewer), Session Cookie + CSRF, IP 429 lockout, and device sessions."""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import secrets
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

from fastapi import HTTPException, Request, Response

from server.config import LOGIN_LOCKOUT_SECONDS, LOGIN_MAX_FAILURES
from server.db.connection import DatabaseManager, utc_now_iso

SESSION_COOKIE_NAME = "avera_session"
CSRF_HEADER_NAME = "x-avera-csrf"
SESSION_TTL_DAYS = 30
PBKDF2_ITERS = 200_000


def hash_password(password: str, salt: str | None = None) -> tuple[str, str]:
    s = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), s.encode("utf-8"), PBKDF2_ITERS)
    return dk.hex(), s


def verify_password(password: str, password_hash: str, salt: str) -> bool:
    computed, _ = hash_password(password, salt)
    return hmac.compare_digest(computed, password_hash)


def hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


@dataclass
class AuthPrincipal:
    user_id: int
    username: str
    role: str  # admin | viewer
    auth_mode: str  # cookie | bearer | scoped_token
    session_id: str = ""
    csrf_token: str = ""
    scope: str = ""


class AuthService:
    def __init__(self, db: DatabaseManager, cookie_secure: bool = False) -> None:
        self.db = db
        self.cookie_secure = cookie_secure

    def has_any_user(self) -> bool:
        with self.db.user_db() as conn:
            row = conn.execute("SELECT COUNT(*) AS n FROM users").fetchone()
            return int(row["n"]) > 0

    def ensure_initial_admin(self, password: str) -> bool:
        if not password or self.has_any_user():
            return False
        self.create_user("admin", password, role="admin")
        return True

    def create_user(self, username: str, password: str, role: str = "viewer") -> dict[str, Any]:
        uname = username.strip()
        if not uname or len(password) < 6:
            raise ValueError("Username required and password must be at least 6 characters")
        if role not in ("admin", "viewer"):
            raise ValueError("Role must be 'admin' or 'viewer'")
        pw_hash, salt = hash_password(password)
        now = utc_now_iso()
        with self.db.user_db() as conn:
            cur = conn.execute(
                "INSERT INTO users(username, role, password_hash, salt, created_at, updated_at) "
                "VALUES(?,?,?,?,?,?)",
                (uname, role, pw_hash, salt, now, now),
            )
            uid = int(cur.lastrowid)
        return {"id": uid, "username": uname, "role": role, "created_at": now}

    def check_ip_lockout(self, ip: str) -> int:
        """Return remaining lockout seconds if IP is locked, else 0."""
        now_ts = time.time()
        with self.db.user_db() as conn:
            row = conn.execute(
                "SELECT fail_count, locked_until FROM login_attempts WHERE ip = ?", (ip,)
            ).fetchone()
        if not row:
            return 0
        locked_until = float(row["locked_until"] or 0)
        if locked_until > now_ts:
            return int(locked_until - now_ts) + 1
        return 0

    def record_login_failure(self, ip: str) -> tuple[int, int]:
        """Increment failure count; lock IP for LOGIN_LOCKOUT_SECONDS upon reaching LOGIN_MAX_FAILURES."""
        now_ts = time.time()
        now_iso = utc_now_iso()
        with self.db.user_db() as conn:
            row = conn.execute(
                "SELECT fail_count, locked_until, updated_at FROM login_attempts WHERE ip = ?", (ip,)
            ).fetchone()
            prev_fails = int(row["fail_count"] or 0) if row else 0
            prev_locked = float(row["locked_until"] or 0.0) if row else 0.0
            stale = False
            if row:
                if prev_locked > 0 and prev_locked <= now_ts:
                    stale = True
                else:
                    try:
                        prev_dt = dt.datetime.fromisoformat(str(row["updated_at"] or "").replace("Z", "+00:00"))
                        if (dt.datetime.now(dt.timezone.utc) - prev_dt).total_seconds() > LOGIN_LOCKOUT_SECONDS:
                            stale = True
                    except Exception:
                        pass
            fails = 1 if (not row or stale) else (prev_fails + 1)
            locked_until = 0.0
            if fails >= LOGIN_MAX_FAILURES:
                locked_until = now_ts + LOGIN_LOCKOUT_SECONDS
            conn.execute(
                "INSERT INTO login_attempts(ip, fail_count, locked_until, updated_at) VALUES(?,?,?,?) "
                "ON CONFLICT(ip) DO UPDATE SET fail_count=excluded.fail_count, "
                "locked_until=excluded.locked_until, updated_at=excluded.updated_at",
                (ip, fails, locked_until, now_iso),
            )
        return fails, (LOGIN_LOCKOUT_SECONDS if locked_until > 0 else 0)

    def clear_login_failures(self, ip: str) -> None:
        with self.db.user_db() as conn:
            conn.execute("DELETE FROM login_attempts WHERE ip = ?", (ip,))

    def login(
        self,
        username: str,
        password: str,
        ip: str,
        device_name: str = "Web Browser",
        device_type: str = "web",
        user_agent: str = "",
    ) -> dict[str, Any]:
        remaining = self.check_ip_lockout(ip)
        if remaining > 0:
            raise HTTPException(
                status_code=429,
                detail=f"Too many failed login attempts. Locked for {remaining}s.",
                headers={"Retry-After": str(remaining)},
            )

        with self.db.user_db() as conn:
            user = conn.execute(
                "SELECT id, username, role, password_hash, salt FROM users WHERE username = ?",
                (username.strip(),),
            ).fetchone()

        if not user or not verify_password(password, user["password_hash"], user["salt"]):
            fails, lock_sec = self.record_login_failure(ip)
            if lock_sec > 0:
                raise HTTPException(
                    status_code=429,
                    detail=f"Account login locked after {fails} failed attempts. Retry after {lock_sec}s.",
                    headers={"Retry-After": str(lock_sec)},
                )
            raise HTTPException(status_code=401, detail="Invalid username or password")

        self.clear_login_failures(ip)
        sess = self.create_session(
            user_id=int(user["id"]),
            role=str(user["role"]),
            device_name=device_name,
            device_type=device_type,
            ip=ip,
            user_agent=user_agent,
        )
        return {
            "session_id": sess["session_id"],
            "csrf_token": sess["csrf_token"],
            "user": {"id": int(user["id"]), "username": user["username"], "role": user["role"]},
            "expires_at": sess["expires_at"],
        }

    def create_session(
        self,
        *,
        user_id: int,
        role: str,
        device_name: str = "AVera Client",
        device_type: str = "mobile",
        ip: str = "",
        user_agent: str = "",
    ) -> dict[str, Any]:
        """Mint a persistent device session bound to an existing authenticated user."""
        session_id = secrets.token_urlsafe(32)
        csrf_token = secrets.token_urlsafe(24)
        now_dt = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
        now_iso = now_dt.isoformat().replace("+00:00", "Z")
        exp_iso = (now_dt + dt.timedelta(days=SESSION_TTL_DAYS)).isoformat().replace("+00:00", "Z")
        with self.db.user_db() as conn:
            conn.execute(
                "INSERT INTO device_sessions(session_id, user_id, role, device_name, device_type, "
                "csrf_token, ip, user_agent, created_at, last_seen_at, expires_at, revoked_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,'')",
                (
                    session_id,
                    int(user_id),
                    role,
                    device_name[:80],
                    device_type[:24],
                    csrf_token,
                    ip[:64],
                    user_agent[:200],
                    now_iso,
                    now_iso,
                    exp_iso,
                ),
            )
        return {
            "session_id": session_id,
            "bearer_token": session_id,
            "csrf_token": csrf_token,
            "expires_at": exp_iso,
        }

    def set_session_cookie(self, response: Response, session_id: str) -> None:
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=session_id,
            httponly=True,
            secure=self.cookie_secure,
            samesite="strict",
            max_age=SESSION_TTL_DAYS * 86400,
            path="/",
        )

    def clear_session_cookie(self, response: Response) -> None:
        response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")

    def authenticate_request(self, request: Request, *, enforce_csrf: bool = True) -> AuthPrincipal:
        # Strict security invariant: URL ?token= is permanently banned (DESIGN_CLIENTS_PARITY.md §4.2)
        if "token" in request.query_params:
            raise HTTPException(
                status_code=401,
                detail="URL query ?token= authentication is disabled for security. Use Session Cookie or Authorization header.",
            )

        auth_header = request.headers.get("authorization", "").strip()
        cookie_sid = request.cookies.get(SESSION_COOKIE_NAME, "").strip()

        if auth_header.lower().startswith("bearer "):
            raw = auth_header[7:].strip()
            principal = self._resolve_bearer(raw)
            if principal:
                if principal.auth_mode == "scoped_token":
                    self._enforce_scoped_token_policy(request, principal)
                return principal
            raise HTTPException(status_code=401, detail="Invalid or revoked bearer token")

        if cookie_sid:
            principal = self._resolve_session(cookie_sid, auth_mode="cookie")
            if not principal:
                raise HTTPException(status_code=401, detail="Session expired or revoked")
            if enforce_csrf and request.method.upper() in ("POST", "PUT", "PATCH", "DELETE"):
                self._verify_csrf_and_origin(request, principal.csrf_token)
            return principal

        raise HTTPException(status_code=401, detail="Authentication required")

    def _enforce_scoped_token_policy(self, request: Request, principal: AuthPrincipal) -> None:
        """Enforce least-privilege boundaries for scoped tokens (P1-5)."""
        scope = (principal.scope or "").strip().lower()
        path = (request.url.path or "").rstrip("/")
        method = request.method.upper()
        if scope in ("mcp:read", "read"):
            if path == "/mcp" or path.startswith("/mcp/"):
                return
            if method in ("GET", "HEAD"):
                return
            raise HTTPException(
                status_code=403,
                detail="Read-only scoped token cannot perform write operations outside /mcp",
            )
        if scope == "userscript":
            allowed_paths = {
                "/api/v1/catalog/check-batch",
                "/api/v1/pool/import-batch",
                "/api/v1/capabilities",
                "/api/v1/health",
            }
            if path in allowed_paths:
                return
            raise HTTPException(
                status_code=403,
                detail="Userscript token is restricted to check-batch, pool import-batch and capabilities",
            )

    def _verify_csrf_and_origin(self, request: Request, expected_csrf: str) -> None:
        got_csrf = request.headers.get(CSRF_HEADER_NAME, "").strip()
        if not got_csrf or not hmac.compare_digest(got_csrf, expected_csrf):
            raise HTTPException(status_code=403, detail="Invalid or missing CSRF token")
        origin = request.headers.get("origin", "").strip()
        if origin:
            host = request.headers.get("host", "").strip().lower()
            origin_netloc = (urlparse(origin).netloc or "").strip().lower()
            if host and origin_netloc != host:
                raise HTTPException(status_code=403, detail="Cross-origin request blocked")

    def verify_csrf_and_origin(self, request: Request, expected_csrf: str) -> None:
        self._verify_csrf_and_origin(request, expected_csrf)

    def _resolve_session(self, session_id: str, auth_mode: str) -> AuthPrincipal | None:
        now_iso = utc_now_iso()
        with self.db.user_db() as conn:
            row = conn.execute(
                "SELECT s.session_id, s.user_id, s.role, s.csrf_token, s.expires_at, s.revoked_at, u.username "
                "FROM device_sessions s JOIN users u ON u.id = s.user_id "
                "WHERE s.session_id = ?",
                (session_id,),
            ).fetchone()
            if not row:
                return None
            if row["revoked_at"] or row["expires_at"] < now_iso:
                return None
            conn.execute(
                "UPDATE device_sessions SET last_seen_at = ? WHERE session_id = ?",
                (now_iso, session_id),
            )
        return AuthPrincipal(
            user_id=int(row["user_id"]),
            username=row["username"],
            role=row["role"],
            auth_mode=auth_mode,
            session_id=row["session_id"],
            csrf_token=row["csrf_token"],
        )

    def _resolve_bearer(self, raw: str) -> AuthPrincipal | None:
        # Try device session first
        p = self._resolve_session(raw, auth_mode="bearer")
        if p:
            return p
        # Try scoped token
        thash = hash_token(raw)
        now_iso = utc_now_iso()
        with self.db.user_db() as conn:
            row = conn.execute(
                "SELECT t.token_id, t.user_id, t.scope, t.revoked_at, u.username, u.role "
                "FROM scoped_tokens t JOIN users u ON u.id = t.user_id "
                "WHERE t.token_hash = ?",
                (thash,),
            ).fetchone()
            if not row or row["revoked_at"]:
                return None
            conn.execute(
                "UPDATE scoped_tokens SET last_used_at = ? WHERE token_id = ?",
                (now_iso, row["token_id"]),
            )
        role = "admin" if row["scope"] in ("mcp:admin", "api") and row["role"] == "admin" else "viewer"
        return AuthPrincipal(
            user_id=int(row["user_id"]),
            username=row["username"],
            role=role,
            auth_mode="scoped_token",
            scope=row["scope"],
        )

    def list_sessions(self, user_id: int | None = None) -> list[dict[str, Any]]:
        with self.db.user_db() as conn:
            if user_id is not None:
                rows = conn.execute(
                    "SELECT session_id, user_id, role, device_name, device_type, ip, user_agent, "
                    "created_at, last_seen_at, expires_at, revoked_at "
                    "FROM device_sessions WHERE user_id = ? ORDER BY last_seen_at DESC",
                    (user_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT session_id, user_id, role, device_name, device_type, ip, user_agent, "
                    "created_at, last_seen_at, expires_at, revoked_at "
                    "FROM device_sessions ORDER BY last_seen_at DESC"
                ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            sid = str(d.pop("session_id", ""))
            # Never leak plaintext session_id in listing; expose 12-char session_ref handle only
            d["session_ref"] = sid[:12]
            out.append(d)
        return out

    def revoke_session(self, session_id: str) -> bool:
        sid = (session_id or "").strip()
        if len(sid) < 12 or "%" in sid:
            return False
        now_iso = utc_now_iso()
        with self.db.user_db() as conn:
            cur = conn.execute(
                "UPDATE device_sessions SET revoked_at = ? "
                "WHERE session_id = ? OR substr(session_id, 1, ?) = ?",
                (now_iso, sid, len(sid), sid),
            )
            return cur.rowcount > 0

    def resolve_bearer(self, raw: str) -> AuthPrincipal | None:
        return self._resolve_bearer(raw)

    def resolve_cookie_session(self, raw: str) -> AuthPrincipal | None:
        return self._resolve_session(raw, auth_mode="cookie")

    def create_scoped_token(self, user_id: int, name: str, scope: str) -> dict[str, Any]:
        scope_map = {"read": "mcp:read", "curate": "mcp:curate", "admin": "mcp:admin"}
        norm_scope = scope_map.get(scope.strip(), scope.strip())
        if norm_scope not in ("userscript", "mcp:read", "mcp:curate", "mcp:admin", "api"):
            raise ValueError("Unsupported token scope")
        token_id = secrets.token_hex(8)
        raw_token = f"avr_{secrets.token_urlsafe(32)}"
        now_iso = utc_now_iso()
        with self.db.user_db() as conn:
            conn.execute(
                "INSERT INTO scoped_tokens(token_id, user_id, name, scope, token_hash, created_at) "
                "VALUES(?,?,?,?,?,?)",
                (token_id, user_id, name.strip() or norm_scope, norm_scope, hash_token(raw_token), now_iso),
            )
        # Raw token is shown ONLY once upon creation
        return {"token_id": token_id, "name": name, "scope": norm_scope, "token": raw_token, "created_at": now_iso}
