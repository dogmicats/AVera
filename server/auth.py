"""Authentication, Emby-grade Multi-User RBAC, Library Scoping, Capability Switches, Session Cookie + CSRF & IP 429 lockout."""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import ipaddress
import json
import secrets
import sqlite3
import threading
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
AUTH_POLICY_SETTINGS_KEY = "auth_login_policy"
_TOUCH_THROTTLE_SECONDS = 60.0
_TOUCH_CACHE_LOCK = threading.Lock()
_TOUCH_CACHE: dict[str, float] = {}

_UNSET = object()

_USER_SELECT_COLS = (
    "id, username, role, display_name, avatar_url, is_disabled, hidden_on_login, "
    "allowed_library_ids_json, can_download, can_use_ai, ai_daily_budget_usd, "
    "can_cast, can_edit_meta, max_concurrent_sessions, created_at, updated_at"
)


def hash_password(password: str, salt: str | None = None) -> tuple[str, str]:
    s = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), s.encode("utf-8"), PBKDF2_ITERS)
    return dk.hex(), s


def verify_password(password: str, password_hash: str, salt: str) -> bool:
    computed, _ = hash_password(password, salt)
    return hmac.compare_digest(computed, password_hash)


def hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def is_lan_ip(ip: str) -> bool:
    """Return True if the resolved client IP belongs to loopback / RFC1918 private / link-local LAN."""
    raw = (ip or "").strip().lower()
    if not raw or raw in ("testclient", "localhost"):
        return True
    # Strip IPv6 zone index or brackets if any
    if raw.startswith("[") and raw.endswith("]"):
        raw = raw[1:-1]
    if "%" in raw:
        raw = raw.split("%", 1)[0]
    try:
        addr = ipaddress.ip_address(raw)
    except ValueError:
        return False
    return bool(addr.is_loopback or addr.is_private or addr.is_link_local)


def parse_allowed_library_ids(raw: str | None) -> list[str] | None:
    """Decode `allowed_library_ids_json`: None -> all libraries allowed; list -> restricted set."""
    if raw is None:
        return None
    txt = str(raw).strip()
    if not txt or txt.lower() == "null":
        return None
    try:
        parsed = json.loads(txt)
    except Exception:
        return []
    if parsed is None:
        return None
    if not isinstance(parsed, list):
        return []
    out: list[str] = []
    seen: set[str] = set()
    for item in parsed:
        s = str(item).strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def serialize_allowed_library_ids(val: list[Any] | None) -> str | None:
    if val is None:
        return None
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in val:
        s = str(item).strip()
        if s and s not in seen:
            seen.add(s)
            cleaned.append(s)
    return json.dumps(cleaned, ensure_ascii=False)


def _validate_avatar_url(avatar_url: str) -> str:
    val = (avatar_url or "").strip()
    if not val:
        return ""
    if len(val) > 512:
        raise ValueError("头像地址长度不能超过 512 字符")
    low = val.lower()
    if low.startswith(("http://", "https://", "/")):
        return val
    raise ValueError("头像地址必须为 http(s):// 或站内相对路径")


@dataclass
class AuthPrincipal:
    user_id: int
    username: str
    role: str  # admin | viewer
    auth_mode: str  # cookie | bearer | scoped_token | signed | cast
    session_id: str = ""
    csrf_token: str = ""
    scope: str = ""
    display_name: str = ""
    avatar_url: str = ""
    is_disabled: bool = False
    hidden_on_login: bool = False
    allowed_library_ids: list[str] | None = None
    can_download: bool = True
    can_use_ai: bool = True
    ai_daily_budget_usd: float | None = None
    can_cast: bool = True
    can_edit_meta: bool = False
    max_concurrent_sessions: int = 0
    cast_canonical_key: str = ""
    cast_item_id: int | None = None

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    @property
    def effective_can_download(self) -> bool:
        return self.is_admin or bool(self.can_download)

    @property
    def effective_can_use_ai(self) -> bool:
        return self.is_admin or bool(self.can_use_ai)

    @property
    def effective_can_cast(self) -> bool:
        return self.is_admin or bool(self.can_cast)

    @property
    def effective_can_edit_meta(self) -> bool:
        return self.is_admin or bool(self.can_edit_meta)

    def to_me_dict(self) -> dict[str, Any]:
        caps = {
            "can_download": self.effective_can_download,
            "can_use_ai": self.effective_can_use_ai,
            "ai_daily_budget_usd": self.ai_daily_budget_usd,
            "can_cast": self.effective_can_cast,
            "can_edit_meta": self.effective_can_edit_meta,
            "max_concurrent_sessions": int(self.max_concurrent_sessions or 0),
        }
        return {
            "user_id": self.user_id,
            "id": self.user_id,
            "username": self.username,
            "display_name": self.display_name or self.username,
            "avatar_url": self.avatar_url,
            "role": self.role,
            "is_disabled": self.is_disabled,
            "hidden_on_login": self.hidden_on_login,
            "allowed_library_ids": None if self.is_admin else self.allowed_library_ids,
            "auth_mode": self.auth_mode,
            "scope": self.scope,
            "csrf_token": self.csrf_token,
            **caps,
            "capabilities": caps,
        }


class AuthService:
    def __init__(self, db: DatabaseManager, cookie_secure: bool = False) -> None:
        self.db = db
        self.cookie_secure = cookie_secure

    @staticmethod
    def _row_to_user_dict(row: sqlite3.Row, *, active_sessions: int | None = None) -> dict[str, Any]:
        role = str(row["role"] or "viewer")
        allowed_libs = parse_allowed_library_ids(row["allowed_library_ids_json"])
        budget = row["ai_daily_budget_usd"]
        out: dict[str, Any] = {
            "id": int(row["id"]),
            "username": str(row["username"]),
            "display_name": str(row["display_name"] or ""),
            "avatar_url": str(row["avatar_url"] or ""),
            "role": role,
            "is_disabled": bool(row["is_disabled"]),
            "hidden_on_login": bool(row["hidden_on_login"]),
            "allowed_library_ids": allowed_libs,
            "can_download": bool(row["can_download"]),
            "can_use_ai": bool(row["can_use_ai"]),
            "ai_daily_budget_usd": float(budget) if budget is not None else None,
            "can_cast": bool(row["can_cast"]),
            "can_edit_meta": True if role == "admin" else bool(row["can_edit_meta"]),
            "max_concurrent_sessions": int(row["max_concurrent_sessions"] or 0),
            "created_at": str(row["created_at"] or ""),
            "updated_at": str(row["updated_at"] or ""),
        }
        if active_sessions is not None:
            out["active_sessions"] = int(active_sessions)
        return out

    def principal_for_user(self, user_id: int, *, auth_mode: str = "cast") -> AuthPrincipal | None:
        with self.db.user_db() as conn:
            row = conn.execute(
                f"SELECT {_USER_SELECT_COLS} FROM users WHERE id = ?",
                (int(user_id),),
            ).fetchone()
        if not row or bool(row["is_disabled"]):
            return None
        return self._row_to_principal(row, auth_mode=auth_mode)

    @staticmethod
    def _row_to_principal(
        row: sqlite3.Row,
        *,
        auth_mode: str,
        session_id: str = "",
        csrf_token: str = "",
        scope: str = "",
        override_role: str | None = None,
    ) -> AuthPrincipal:
        role = override_role if override_role is not None else str(row["role"] or "viewer")
        budget = row["ai_daily_budget_usd"]
        return AuthPrincipal(
            user_id=int(row["user_id"] if "user_id" in row.keys() else row["id"]),
            username=str(row["username"]),
            role=role,
            auth_mode=auth_mode,
            session_id=session_id,
            csrf_token=csrf_token,
            scope=scope,
            display_name=str(row["display_name"] or ""),
            avatar_url=str(row["avatar_url"] or ""),
            is_disabled=bool(row["is_disabled"]),
            hidden_on_login=bool(row["hidden_on_login"]),
            allowed_library_ids=parse_allowed_library_ids(row["allowed_library_ids_json"]),
            can_download=bool(row["can_download"]),
            can_use_ai=bool(row["can_use_ai"]),
            ai_daily_budget_usd=float(budget) if budget is not None else None,
            can_cast=bool(row["can_cast"]),
            can_edit_meta=True if role == "admin" else bool(row["can_edit_meta"]),
            max_concurrent_sessions=int(row["max_concurrent_sessions"] or 0),
        )

    @staticmethod
    def _active_admin_count(conn: sqlite3.Connection, *, exclude_user_id: int | None = None) -> int:
        if exclude_user_id is not None:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM users WHERE role = 'admin' AND is_disabled = 0 AND id != ?",
                (int(exclude_user_id),),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM users WHERE role = 'admin' AND is_disabled = 0"
            ).fetchone()
        return int(row["n"] or 0)

    def has_any_user(self) -> bool:
        with self.db.user_db() as conn:
            row = conn.execute("SELECT COUNT(*) AS n FROM users").fetchone()
            return int(row["n"]) > 0

    @staticmethod
    def _is_placeholder_password(password: str) -> bool:
        raw = (password or "").strip()
        if len(raw) < 6:
            return True
        if raw.startswith("<") and raw.endswith(">"):
            return True
        low = raw.lower()
        return low in {
            "set_your_password",
            "your_password",
            "change_me",
            "changeme",
            "replace_me",
            "placeholder",
        }

    def ensure_initial_admin(self, password: str) -> bool:
        if self._is_placeholder_password(password) or self.has_any_user():
            return False
        self.create_user("admin", password, role="admin")
        return True

    def create_user(
        self,
        username: str,
        password: str,
        role: str = "viewer",
        *,
        display_name: str = "",
        avatar_url: str = "",
        is_disabled: bool = False,
        hidden_on_login: bool = False,
        allowed_library_ids: list[Any] | None = None,
        can_download: bool = True,
        can_use_ai: bool = True,
        ai_daily_budget_usd: float | None = None,
        can_cast: bool = True,
        can_edit_meta: bool | None = None,
        max_concurrent_sessions: int = 0,
    ) -> dict[str, Any]:
        uname = username.strip()
        if not uname or len(password) < 6:
            raise ValueError("Username required and password must be at least 6 characters")
        if role not in ("admin", "viewer"):
            raise ValueError("Role must be 'admin' or 'viewer'")
        clean_avatar = _validate_avatar_url(avatar_url)
        clean_display = (display_name or "").strip()[:80]
        if ai_daily_budget_usd is not None and float(ai_daily_budget_usd) < 0:
            raise ValueError("ai_daily_budget_usd 不能为负数")
        max_sess = max(0, int(max_concurrent_sessions or 0))
        eff_edit_meta = True if role == "admin" else bool(can_edit_meta if can_edit_meta is not None else False)
        libs_json = None if role == "admin" else serialize_allowed_library_ids(allowed_library_ids)

        pw_hash, salt = hash_password(password)
        now = utc_now_iso()
        with self.db.user_db() as conn:
            cur = conn.execute(
                "INSERT INTO users("
                "username, role, password_hash, salt, display_name, avatar_url, is_disabled, "
                "hidden_on_login, allowed_library_ids_json, can_download, can_use_ai, "
                "ai_daily_budget_usd, can_cast, can_edit_meta, max_concurrent_sessions, "
                "created_at, updated_at"
                ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    uname,
                    role,
                    pw_hash,
                    salt,
                    clean_display,
                    clean_avatar,
                    1 if is_disabled else 0,
                    1 if hidden_on_login else 0,
                    libs_json,
                    1 if can_download else 0,
                    1 if can_use_ai else 0,
                    float(ai_daily_budget_usd) if ai_daily_budget_usd is not None else None,
                    1 if can_cast else 0,
                    1 if eff_edit_meta else 0,
                    max_sess,
                    now,
                    now,
                ),
            )
            uid = int(cur.lastrowid)
            row = conn.execute(f"SELECT {_USER_SELECT_COLS} FROM users WHERE id = ?", (uid,)).fetchone()
        return self._row_to_user_dict(row, active_sessions=0)

    def list_users(self) -> list[dict[str, Any]]:
        now_iso = utc_now_iso()
        with self.db.user_db() as conn:
            rows = conn.execute(f"SELECT {_USER_SELECT_COLS} FROM users ORDER BY id ASC").fetchall()
            sess_counts = {
                int(r["user_id"]): int(r["cnt"])
                for r in conn.execute(
                    "SELECT user_id, COUNT(*) AS cnt FROM device_sessions "
                    "WHERE revoked_at = '' AND expires_at > ? GROUP BY user_id",
                    (now_iso,),
                ).fetchall()
            }
        return [self._row_to_user_dict(r, active_sessions=sess_counts.get(int(r["id"]), 0)) for r in rows]

    def get_user(self, user_id: int) -> dict[str, Any] | None:
        now_iso = utc_now_iso()
        with self.db.user_db() as conn:
            row = conn.execute(f"SELECT {_USER_SELECT_COLS} FROM users WHERE id = ?", (int(user_id),)).fetchone()
            if not row:
                return None
            cnt = int(
                conn.execute(
                    "SELECT COUNT(*) AS cnt FROM device_sessions "
                    "WHERE user_id = ? AND revoked_at = '' AND expires_at > ?",
                    (int(user_id), now_iso),
                ).fetchone()["cnt"]
                or 0
            )
        return self._row_to_user_dict(row, active_sessions=cnt)

    def _revoke_user_credentials_in_conn(
        self, conn: sqlite3.Connection, user_id: int, *, except_session_id: str = ""
    ) -> int:
        now_iso = utc_now_iso()
        if except_session_id:
            cur = conn.execute(
                "UPDATE device_sessions SET revoked_at = ? "
                "WHERE user_id = ? AND revoked_at = '' AND session_id != ?",
                (now_iso, int(user_id), except_session_id),
            )
        else:
            cur = conn.execute(
                "UPDATE device_sessions SET revoked_at = ? WHERE user_id = ? AND revoked_at = ''",
                (now_iso, int(user_id)),
            )
            conn.execute(
                "UPDATE scoped_tokens SET revoked_at = ? WHERE user_id = ? AND revoked_at = ''",
                (now_iso, int(user_id)),
            )
            conn.execute("DELETE FROM cast_tokens WHERE user_id = ?", (int(user_id),))
        return int(cur.rowcount or 0)

    def update_user(self, user_id: int, patch: dict[str, Any]) -> dict[str, Any]:
        uid = int(user_id)
        now_iso = utc_now_iso()
        revoked_sessions = 0
        with self.db.user_db() as conn:
            row = conn.execute(f"SELECT {_USER_SELECT_COLS} FROM users WHERE id = ?", (uid,)).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="用户不存在")

            cur_role = str(row["role"] or "viewer")
            cur_disabled = bool(row["is_disabled"])
            new_role = str(patch.get("role", cur_role))
            if new_role not in ("admin", "viewer"):
                raise HTTPException(status_code=400, detail="角色必须为 admin 或 viewer")
            new_disabled = bool(patch["is_disabled"]) if "is_disabled" in patch else cur_disabled

            # Hard protection: NEVER demote or disable the last active admin
            if cur_role == "admin" and not cur_disabled and (new_role != "admin" or new_disabled):
                if self._active_admin_count(conn, exclude_user_id=uid) == 0:
                    raise HTTPException(
                        status_code=409,
                        detail="系统必须至少保留一位启用状态的管理员账号，无法降级或停用最后一位管理员。",
                    )

            updates: dict[str, Any] = {"updated_at": now_iso}
            if "role" in patch:
                updates["role"] = new_role
                if new_role == "admin" and "can_edit_meta" not in patch:
                    updates["can_edit_meta"] = 1
            if "display_name" in patch:
                updates["display_name"] = str(patch["display_name"] or "").strip()[:80]
            if "avatar_url" in patch:
                try:
                    updates["avatar_url"] = _validate_avatar_url(str(patch["avatar_url"] or ""))
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from exc
            if "is_disabled" in patch:
                updates["is_disabled"] = 1 if new_disabled else 0
            if "hidden_on_login" in patch:
                updates["hidden_on_login"] = 1 if bool(patch["hidden_on_login"]) else 0
            if "allowed_library_ids" in patch:
                updates["allowed_library_ids_json"] = serialize_allowed_library_ids(patch["allowed_library_ids"])
            if "can_download" in patch:
                updates["can_download"] = 1 if bool(patch["can_download"]) else 0
            if "can_use_ai" in patch:
                updates["can_use_ai"] = 1 if bool(patch["can_use_ai"]) else 0
            if "ai_daily_budget_usd" in patch:
                bval = patch["ai_daily_budget_usd"]
                if bval is None:
                    updates["ai_daily_budget_usd"] = None
                else:
                    bf = float(bval)
                    if bf < 0:
                        raise HTTPException(status_code=400, detail="ai_daily_budget_usd 不能为负数")
                    updates["ai_daily_budget_usd"] = bf
            if "can_cast" in patch:
                updates["can_cast"] = 1 if bool(patch["can_cast"]) else 0
            if "can_edit_meta" in patch:
                updates["can_edit_meta"] = 1 if bool(patch["can_edit_meta"]) else 0
            if "max_concurrent_sessions" in patch:
                updates["max_concurrent_sessions"] = max(0, int(patch["max_concurrent_sessions"] or 0))

            set_sql = ", ".join(f"{k} = ?" for k in updates)
            conn.execute(f"UPDATE users SET {set_sql} WHERE id = ?", (*updates.values(), uid))

            if "role" in patch:
                conn.execute("UPDATE device_sessions SET role = ? WHERE user_id = ? AND revoked_at = ''", (new_role, uid))
                if cur_role == "admin" and new_role != "admin":
                    conn.execute(
                        "UPDATE scoped_tokens SET revoked_at = ? WHERE user_id = ? AND revoked_at = ''",
                        (now_iso, uid),
                    )
            if (
                ("can_cast" in patch and not bool(patch["can_cast"]))
                or "allowed_library_ids" in patch
                or ("role" in patch and cur_role == "admin" and new_role != "admin")
            ):
                conn.execute("DELETE FROM cast_tokens WHERE user_id = ?", (uid,))

            if new_disabled:
                revoked_sessions = self._revoke_user_credentials_in_conn(conn, uid)

            updated_row = conn.execute(f"SELECT {_USER_SELECT_COLS} FROM users WHERE id = ?", (uid,)).fetchone()
            cnt = int(
                conn.execute(
                    "SELECT COUNT(*) AS cnt FROM device_sessions "
                    "WHERE user_id = ? AND revoked_at = '' AND expires_at > ?",
                    (uid, now_iso),
                ).fetchone()["cnt"]
                or 0
            )
        user_dict = self._row_to_user_dict(updated_row, active_sessions=cnt)
        if new_disabled:
            user_dict["revoked_sessions"] = revoked_sessions
        return user_dict

    def set_disabled(self, user_id: int, disabled: bool = True) -> dict[str, Any]:
        uid = int(user_id)
        now_iso = utc_now_iso()
        revoked = 0
        with self.db.user_db() as conn:
            row = conn.execute(f"SELECT {_USER_SELECT_COLS} FROM users WHERE id = ?", (uid,)).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="用户不存在")
            if disabled and str(row["role"]) == "admin" and not bool(row["is_disabled"]):
                if self._active_admin_count(conn, exclude_user_id=uid) == 0:
                    raise HTTPException(
                        status_code=409,
                        detail="系统必须至少保留一位启用状态的管理员账号，无法停用最后一位管理员。",
                    )
            conn.execute(
                "UPDATE users SET is_disabled = ?, updated_at = ? WHERE id = ?",
                (1 if disabled else 0, now_iso, uid),
            )
            if disabled:
                revoked = self._revoke_user_credentials_in_conn(conn, uid)
            updated_row = conn.execute(f"SELECT {_USER_SELECT_COLS} FROM users WHERE id = ?", (uid,)).fetchone()
        return {
            "ok": True,
            "user": self._row_to_user_dict(updated_row, active_sessions=0 if disabled else None),
            "revoked_sessions": revoked,
        }

    def delete_user(self, user_id: int) -> dict[str, Any]:
        uid = int(user_id)
        with self.db.user_db() as conn:
            row = conn.execute(f"SELECT {_USER_SELECT_COLS} FROM users WHERE id = ?", (uid,)).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="用户不存在")
            if str(row["role"]) == "admin" and not bool(row["is_disabled"]):
                if self._active_admin_count(conn, exclude_user_id=uid) == 0:
                    raise HTTPException(
                        status_code=409,
                        detail="系统必须至少保留一位启用状态的管理员账号，无法删除最后一位管理员。",
                    )
            revoked = self._revoke_user_credentials_in_conn(conn, uid)
            conn.execute("DELETE FROM device_sessions WHERE user_id = ?", (uid,))
            conn.execute("DELETE FROM scoped_tokens WHERE user_id = ?", (uid,))
            conn.execute("DELETE FROM users WHERE id = ?", (uid,))
        return {"ok": True, "deleted_id": uid, "username": str(row["username"]), "revoked_sessions": revoked}

    def reset_password(self, user_id: int, new_password: str, *, revoke_sessions: bool = True) -> dict[str, Any]:
        if len(new_password or "") < 6:
            raise HTTPException(status_code=400, detail="新密码长度不能少于 6 位")
        uid = int(user_id)
        pw_hash, salt = hash_password(new_password)
        now_iso = utc_now_iso()
        revoked = 0
        with self.db.user_db() as conn:
            row = conn.execute("SELECT id, username FROM users WHERE id = ?", (uid,)).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="用户不存在")
            conn.execute(
                "UPDATE users SET password_hash = ?, salt = ?, updated_at = ? WHERE id = ?",
                (pw_hash, salt, now_iso, uid),
            )
            if revoke_sessions:
                revoked = self._revoke_user_credentials_in_conn(conn, uid)
        return {"ok": True, "user_id": uid, "username": str(row["username"]), "revoked_sessions": revoked}

    def update_own_profile(
        self,
        user_id: int,
        *,
        display_name: str | None = None,
        avatar_url: str | None = None,
    ) -> dict[str, Any]:
        uid = int(user_id)
        now_iso = utc_now_iso()
        updates: dict[str, Any] = {"updated_at": now_iso}
        if display_name is not None:
            updates["display_name"] = str(display_name).strip()[:80]
        if avatar_url is not None:
            try:
                updates["avatar_url"] = _validate_avatar_url(str(avatar_url))
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        with self.db.user_db() as conn:
            row = conn.execute("SELECT id FROM users WHERE id = ?", (uid,)).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="用户不存在")
            set_sql = ", ".join(f"{k} = ?" for k in updates)
            conn.execute(f"UPDATE users SET {set_sql} WHERE id = ?", (*updates.values(), uid))
            updated = conn.execute(f"SELECT {_USER_SELECT_COLS} FROM users WHERE id = ?", (uid,)).fetchone()
        return {"ok": True, "user": self._row_to_user_dict(updated)}

    def change_own_password(
        self,
        user_id: int,
        old_password: str,
        new_password: str,
        *,
        keep_session_id: str = "",
    ) -> dict[str, Any]:
        if len(new_password or "") < 6:
            raise HTTPException(status_code=400, detail="新密码长度不能少于 6 位")
        uid = int(user_id)
        now_iso = utc_now_iso()
        with self.db.user_db() as conn:
            row = conn.execute(
                "SELECT id, password_hash, salt FROM users WHERE id = ?", (uid,)
            ).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="用户不存在")
            if not verify_password(old_password or "", row["password_hash"], row["salt"]):
                raise HTTPException(status_code=400, detail="当前密码不正确")
            pw_hash, salt = hash_password(new_password)
            conn.execute(
                "UPDATE users SET password_hash = ?, salt = ?, updated_at = ? WHERE id = ?",
                (pw_hash, salt, now_iso, uid),
            )
            revoked = self._revoke_user_credentials_in_conn(conn, uid, except_session_id=keep_session_id)
        return {"ok": True, "revoked_other_sessions": revoked}

    def get_auth_settings(self) -> dict[str, Any]:
        defaults = {
            "hide_users_on_wan": True,
            "hide_all_public_users": False,
            "session_limit_policy": "evict_oldest",  # evict_oldest | reject
        }
        with self.db.user_db() as conn:
            row = conn.execute(
                "SELECT value_json FROM app_settings WHERE key = ?", (AUTH_POLICY_SETTINGS_KEY,)
            ).fetchone()
        if not row:
            return defaults
        try:
            saved = json.loads(row["value_json"] or "{}")
            if isinstance(saved, dict):
                out = dict(defaults)
                if "hide_users_on_wan" in saved:
                    out["hide_users_on_wan"] = bool(saved["hide_users_on_wan"])
                if "hide_all_public_users" in saved:
                    out["hide_all_public_users"] = bool(saved["hide_all_public_users"])
                if saved.get("session_limit_policy") in ("evict_oldest", "reject"):
                    out["session_limit_policy"] = str(saved["session_limit_policy"])
                return out
        except Exception:
            pass
        return defaults

    def update_auth_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        cur = self.get_auth_settings()
        if "hide_users_on_wan" in patch and patch["hide_users_on_wan"] is not None:
            cur["hide_users_on_wan"] = bool(patch["hide_users_on_wan"])
        if "hide_all_public_users" in patch and patch["hide_all_public_users"] is not None:
            cur["hide_all_public_users"] = bool(patch["hide_all_public_users"])
        if "session_limit_policy" in patch and patch["session_limit_policy"] is not None:
            pol = str(patch["session_limit_policy"]).strip()
            if pol not in ("evict_oldest", "reject"):
                raise HTTPException(status_code=400, detail="session_limit_policy 必须为 evict_oldest 或 reject")
            cur["session_limit_policy"] = pol
        with self.db.user_db() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO app_settings(key, value_json, is_secret, updated_at) VALUES(?,?,0,?)",
                (AUTH_POLICY_SETTINGS_KEY, json.dumps(cur, ensure_ascii=False), utc_now_iso()),
            )
        return cur

    def list_public_users(self, *, is_lan: bool) -> dict[str, Any]:
        """Minimal zero-login user picker: NEVER leaks role, last_seen_at, disabled or hidden users."""
        policy = self.get_auth_settings()
        if policy["hide_all_public_users"]:
            return {"items": [], "hidden_reason": "globally_hidden"}
        if policy["hide_users_on_wan"] and not is_lan:
            return {"items": [], "hidden_reason": "wan_auto_hidden"}
        with self.db.user_db() as conn:
            rows = conn.execute(
                "SELECT id, username, display_name, avatar_url FROM users "
                "WHERE is_disabled = 0 AND hidden_on_login = 0 ORDER BY id ASC"
            ).fetchall()
        items = [
            {
                "id": int(r["id"]),
                "username": str(r["username"]),
                "display_name": str(r["display_name"] or r["username"]),
                "avatar_url": str(r["avatar_url"] or ""),
            }
            for r in rows
        ]
        return {"items": items, "hidden_reason": ""}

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
                f"SELECT {_USER_SELECT_COLS}, password_hash, salt FROM users WHERE username = ?",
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

        if bool(user["is_disabled"]):
            raise HTTPException(status_code=403, detail="该账号已被管理员停用，无法登录。")

        self.clear_login_failures(ip)
        sess = self.create_session(
            user_id=int(user["id"]),
            role=str(user["role"]),
            device_name=device_name,
            device_type=device_type,
            ip=ip,
            user_agent=user_agent,
        )
        u_dict = self._row_to_user_dict(user)
        out: dict[str, Any] = {
            "session_id": sess["session_id"],
            "csrf_token": sess["csrf_token"],
            "user": u_dict,
            "expires_at": sess["expires_at"],
            "evicted_sessions": sess.get("evicted_sessions", 0),
            "session_notice": sess.get("session_notice", ""),
        }
        return out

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
        """Mint a persistent device session bound to an existing enabled user, enforcing max_concurrent_sessions."""
        session_id = secrets.token_urlsafe(32)
        csrf_token = secrets.token_urlsafe(24)
        now_dt = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
        now_iso = now_dt.isoformat().replace("+00:00", "Z")
        exp_iso = (now_dt + dt.timedelta(days=SESSION_TTL_DAYS)).isoformat().replace("+00:00", "Z")
        policy = self.get_auth_settings()
        evicted_count = 0
        session_notice = ""

        with self.db.user_db() as conn:
            urow = conn.execute(
                "SELECT is_disabled, role, max_concurrent_sessions FROM users WHERE id = ?",
                (int(user_id),),
            ).fetchone()
            if urow:
                if bool(urow["is_disabled"]):
                    raise HTTPException(status_code=403, detail="该账号已被管理员停用，无法创建会话。")
                role = str(urow["role"] or role)
                max_sess = int(urow["max_concurrent_sessions"] or 0)
                if max_sess > 0:
                    active_rows = conn.execute(
                        "SELECT session_id FROM device_sessions "
                        "WHERE user_id = ? AND revoked_at = '' AND expires_at > ? "
                        "ORDER BY last_seen_at ASC, rowid ASC",
                        (int(user_id), now_iso),
                    ).fetchall()
                    if len(active_rows) >= max_sess:
                        if policy.get("session_limit_policy") == "reject":
                            raise HTTPException(
                                status_code=429,
                                detail=f"已达到同时在线设备上限（{max_sess} 台），请先在其他设备退出登录。",
                            )
                        need_evict = len(active_rows) - max_sess + 1
                        to_evict = [str(r["session_id"]) for r in active_rows[:need_evict]]
                        for old_sid in to_evict:
                            conn.execute(
                                "UPDATE device_sessions SET revoked_at = ? WHERE session_id = ?",
                                (now_iso, old_sid),
                            )
                        evicted_count = len(to_evict)
                        session_notice = (
                            f"已达到同时在线设备上限（{max_sess} 台），已自动下线最早登录的 {evicted_count} 台设备。"
                        )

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
            "evicted_sessions": evicted_count,
            "session_notice": session_notice,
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
        if scope in ("mcp:read", "mcp:curate", "mcp:admin", "read", "curate", "admin"):
            # A dedicated assistant grant is not a general REST session.
            # Keep the two documented compatibility calls, by actual route.
            route = getattr(request.scope.get("route"), "path", "") or path
            if method in ("GET", "HEAD") and route in {
                "/api/v1/catalog/items", "/api/v1/mcp/capabilities", "/api/v1/health", "/api/v1/capabilities", "/mcp/info",
            }:
                return
            if method == "POST" and route == "/mcp":
                return
            if (method == "POST" and route == "/api/v1/libraries/{library_key}/notify"
                    and scope in ("mcp:curate", "mcp:admin", "curate", "admin")):
                return
            raise HTTPException(status_code=403, detail="此授权仅供助手工具使用，请本人登录 AVera 处理。")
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

    def _should_touch(self, cache_key: str) -> bool:
        now = time.monotonic()
        with _TOUCH_CACHE_LOCK:
            last = _TOUCH_CACHE.get(cache_key)
            if last is not None and (now - last) < _TOUCH_THROTTLE_SECONDS:
                return False
            if len(_TOUCH_CACHE) > 2048:
                cutoff = now - _TOUCH_THROTTLE_SECONDS
                stale = [k for k, ts in _TOUCH_CACHE.items() if ts < cutoff]
                for k in stale:
                    _TOUCH_CACHE.pop(k, None)
            _TOUCH_CACHE[cache_key] = now
            return True

    def _resolve_session(self, session_id: str, auth_mode: str, *, touch: bool = True) -> AuthPrincipal | None:
        now_iso = utc_now_iso()
        with self.db.user_db() as conn:
            row = conn.execute(
                "SELECT s.session_id, s.user_id, s.csrf_token, s.expires_at, s.revoked_at, "
                "u.username, u.role, u.display_name, u.avatar_url, u.is_disabled, u.hidden_on_login, "
                "u.allowed_library_ids_json, u.can_download, u.can_use_ai, u.ai_daily_budget_usd, "
                "u.can_cast, u.can_edit_meta, u.max_concurrent_sessions "
                "FROM device_sessions s JOIN users u ON u.id = s.user_id "
                "WHERE s.session_id = ?",
                (session_id,),
            ).fetchone()
            if not row:
                return None
            if row["revoked_at"] or row["expires_at"] < now_iso or bool(row["is_disabled"]):
                return None
            if touch and self._should_touch(f"s:{session_id}"):
                conn.execute(
                    "UPDATE device_sessions SET last_seen_at = ? WHERE session_id = ?",
                    (now_iso, session_id),
                )
        return self._row_to_principal(
            row,
            auth_mode=auth_mode,
            session_id=str(row["session_id"]),
            csrf_token=str(row["csrf_token"]),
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
                "SELECT t.token_id, t.user_id, t.scope, t.revoked_at, "
                "u.username, u.role, u.display_name, u.avatar_url, u.is_disabled, u.hidden_on_login, "
                "u.allowed_library_ids_json, u.can_download, u.can_use_ai, u.ai_daily_budget_usd, "
                "u.can_cast, u.can_edit_meta, u.max_concurrent_sessions "
                "FROM scoped_tokens t JOIN users u ON u.id = t.user_id "
                "WHERE t.token_hash = ?",
                (thash,),
            ).fetchone()
            if not row or row["revoked_at"] or bool(row["is_disabled"]):
                return None
            if self._should_touch(f"t:{row['token_id']}"):
                conn.execute(
                    "UPDATE scoped_tokens SET last_used_at = ? WHERE token_id = ?",
                    (now_iso, row["token_id"]),
                )
        eff_role = "admin" if row["scope"] in ("mcp:admin", "api") and row["role"] == "admin" else "viewer"
        return self._row_to_principal(
            row,
            auth_mode="scoped_token",
            scope=str(row["scope"]),
            override_role=eff_role,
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

    def list_admin_sessions(self, *, active_only: bool = True) -> list[dict[str, Any]]:
        """List server-wide sessions joined with user info (never exposing plaintext session_id)."""
        now_iso = utc_now_iso()
        with self.db.user_db() as conn:
            where = "WHERE s.revoked_at = '' AND s.expires_at > ?" if active_only else ""
            params: tuple[Any, ...] = (now_iso,) if active_only else ()
            rows = conn.execute(
                "SELECT s.session_id, s.user_id, s.device_name, s.device_type, s.ip, s.user_agent, "
                "s.created_at, s.last_seen_at, s.expires_at, s.revoked_at, "
                "u.username, u.display_name, u.avatar_url, u.role, u.is_disabled "
                f"FROM device_sessions s JOIN users u ON u.id = s.user_id {where} "
                "ORDER BY s.last_seen_at DESC",
                params,
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            sid = str(d.pop("session_id", ""))
            d["session_ref"] = sid[:12]
            d["display_name"] = str(d.get("display_name") or d.get("username") or "")
            d["is_disabled"] = bool(d.get("is_disabled"))
            d["is_active"] = (not bool(d.get("revoked_at"))) and str(d.get("expires_at") or "") > now_iso and not d["is_disabled"]
            out.append(d)
        return out

    def revoke_session(self, session_id: str, *, owner_user_id: int | None = None) -> bool:
        sid = (session_id or "").strip()
        if len(sid) < 12 or "%" in sid:
            return False
        now_iso = utc_now_iso()
        with self.db.user_db() as conn:
            if owner_user_id is not None:
                cur = conn.execute(
                    "UPDATE device_sessions SET revoked_at = ? "
                    "WHERE user_id = ? AND (session_id = ? OR substr(session_id, 1, ?) = ?)",
                    (now_iso, int(owner_user_id), sid, len(sid), sid),
                )
            else:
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

    def owned_grants(self, user_id: int) -> list[dict[str, str]]:
        """Connection labels and activity only. Issued credentials cannot be read back."""
        with self.db.user_db() as conn:
            return [dict(row) for row in conn.execute(
                "SELECT token_id AS id,name,scope,created_at,last_used_at FROM scoped_tokens "
                "WHERE user_id=? AND revoked_at='' ORDER BY created_at DESC,token_id",
                (user_id,),
            )]

    def revoke_own_grant(self, user_id: int, grant_id: str) -> bool:
        with self.db.user_db() as conn:
            return conn.execute(
                "UPDATE scoped_tokens SET revoked_at=? WHERE token_id=? AND user_id=? AND revoked_at=''",
                (utc_now_iso(), grant_id, user_id),
            ).rowcount == 1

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
