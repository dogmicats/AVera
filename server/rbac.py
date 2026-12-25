"""Server-side RBAC enforcement helpers: Library Scoping & Capability Gates (DESIGN_CLIENTS_PARITY.md §4.2.1).

NEVER rely on frontend UI hiding — every catalog, search, recommendation, playback, download,
cast, metadata-override and consumable AI endpoint calls these guards directly.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import HTTPException

from server.auth import AuthPrincipal

if TYPE_CHECKING:
    from server.context import AppContext
    from server.db.connection import DatabaseManager


def resolve_allowed_library_keys(ctx: AppContext, principal: AuthPrincipal) -> set[str] | None:
    """Resolve `principal.allowed_library_ids` into canonical `libraries.library_key` set.

    Returns:
        - `None` if principal is admin or has unrestricted access (`allowed_library_ids is None`).
        - `set[str]` (possibly empty) if restricted to specific libraries.
    """
    if principal.is_admin or principal.allowed_library_ids is None:
        return None
    return library_keys_for_ids(ctx.db, principal.allowed_library_ids)


def library_keys_for_ids(db: DatabaseManager, library_ids: list[str]) -> set[str]:
    """Resolve the same library scope for interactive and scheduled operations."""
    wanted = {str(x).strip() for x in library_ids if str(x).strip()}
    if not wanted:
        return set()
    allowed_keys: set[str] = set()
    with db.catalog_db() as cconn:
        for row in cconn.execute("SELECT id, library_key FROM libraries").fetchall():
            lid = str(row["id"])
            lkey = str(row["library_key"] or "")
            if lkey in wanted or lid in wanted:
                if lkey:
                    allowed_keys.add(lkey)
    # Also retain any literal library_key entries in case sources exist before library registration
    for tok in wanted:
        if not tok.isdigit():
            allowed_keys.add(tok)
    return allowed_keys


def assert_library_allowed(ctx: AppContext, principal: AuthPrincipal, library_key: str) -> None:
    allowed = resolve_allowed_library_keys(ctx, principal)
    if allowed is None:
        return
    if str(library_key or "") not in allowed:
        raise HTTPException(status_code=403, detail="当前账号未被授权访问该媒体库。")


def resolve_cast_principal(ctx: AppContext, ct: str) -> AuthPrincipal | None:
    """Validate a cast token and return a library-scoped AuthPrincipal bound to its active owner."""
    tok = (ct or "").strip()
    if not tok:
        return None
    info = ctx.search_stats_tier.validate_cast_token(tok)
    if not info:
        return None
    uid = int(info.get("user_id") or 0)
    if uid <= 0:
        return None
    principal = ctx.auth.principal_for_user(uid, auth_mode="cast")
    if principal is None or not principal.effective_can_cast:
        return None
    principal.cast_canonical_key = str(info.get("canonical_key") or "")
    raw_iid = info.get("item_id")
    principal.cast_item_id = int(raw_iid) if raw_iid is not None else None
    return principal


def assert_item_allowed(
    ctx: AppContext,
    principal: AuthPrincipal,
    *,
    canonical_key: str = "",
    item_id: int | None = None,
) -> None:
    ck_norm = (canonical_key or "").strip()
    if item_id is not None and ck_norm:
        with ctx.db.catalog_db() as cconn:
            pair = cconn.execute(
                "SELECT id, canonical_key FROM catalog_items WHERE id = ?", (int(item_id),)
            ).fetchone()
        if not pair or str(pair["canonical_key"] or "") != ck_norm:
            raise HTTPException(status_code=403, detail="影片标识参数不一致，访问已被拒绝。")
    if principal.auth_mode == "cast":
        bound_key = principal.cast_canonical_key
        bound_id = principal.cast_item_id
        if bound_key not in ("", "*") or bound_id is not None:
            with ctx.db.catalog_db() as cconn:
                if item_id is not None:
                    item = cconn.execute(
                        "SELECT id, canonical_key FROM catalog_items WHERE id = ?", (item_id,)
                    ).fetchone()
                else:
                    item = cconn.execute(
                        "SELECT id, canonical_key FROM catalog_items WHERE canonical_key = ?", (ck_norm,)
                    ).fetchone()
            if (not item
                or (bound_id is not None and int(item["id"]) != bound_id)
                or (bound_key not in ("", "*") and item["canonical_key"] != bound_key)):
                raise HTTPException(status_code=403, detail="Cast token is bound to another item")
    allowed = resolve_allowed_library_keys(ctx, principal)
    if allowed is None:
        return
    with ctx.db.catalog_db() as cconn:
        iid = item_id
        if iid is None and ck_norm:
            row = cconn.execute(
                "SELECT id FROM catalog_items WHERE canonical_key = ?", (ck_norm,)
            ).fetchone()
            if not row:
                return  # Let endpoint raise 404 naturally
            iid = int(row["id"])
        elif iid is not None:
            exists = cconn.execute("SELECT 1 FROM catalog_items WHERE id = ?", (int(iid),)).fetchone()
            if not exists:
                return
        if iid is None:
            return
        src_libs = {
            str(r["library_key"] or "")
            for r in cconn.execute(
                "SELECT DISTINCT library_key FROM catalog_sources WHERE item_id = ?", (int(iid),)
            ).fetchall()
        }
    if not (src_libs & allowed):
        raise HTTPException(status_code=403, detail="当前账号未被授权访问该影片所属媒体库。")


def assert_source_allowed(ctx: AppContext, principal: AuthPrincipal, source_id: int) -> None:
    allowed = resolve_allowed_library_keys(ctx, principal)
    if allowed is None and principal.auth_mode != "cast":
        return
    with ctx.db.catalog_db() as cconn:
        row = cconn.execute(
            "SELECT library_key, item_id FROM catalog_sources WHERE id = ?", (int(source_id),)
        ).fetchone()
    if not row:
        return  # Let endpoint return 404 naturally
    if principal.auth_mode == "cast":
        assert_item_allowed(ctx, principal, item_id=int(row["item_id"]))
    if allowed is not None and str(row["library_key"] or "") not in allowed:
        raise HTTPException(status_code=403, detail="当前账号未被授权访问该媒体库资源。")


def assert_can_download(principal: AuthPrincipal) -> None:
    if not principal.effective_can_download:
        raise HTTPException(status_code=403, detail="当前账号未开启离线下载权限，请联系管理员。")


def assert_can_cast(principal: AuthPrincipal) -> None:
    if not principal.effective_can_cast:
        raise HTTPException(status_code=403, detail="当前账号未开启投屏权限，请联系管理员。")


def assert_can_edit_meta(principal: AuthPrincipal) -> None:
    if not principal.effective_can_edit_meta:
        raise HTTPException(status_code=403, detail="当前账号未开启编辑元数据权限，请联系管理员。")


def assert_can_use_ai(ctx: AppContext, principal: AuthPrincipal) -> None:
    if not principal.effective_can_use_ai:
        raise HTTPException(status_code=403, detail="当前账号未开启 AI 功能权限，请联系管理员。")
    if principal.ai_daily_budget_usd is not None:
        budget = float(principal.ai_daily_budget_usd)
        spent = ctx.llm.today_user_cost_usd(principal.user_id)
        if spent >= budget:
            raise HTTPException(
                status_code=429,
                detail=f"当前账号今日 AI 消费额度已达上限（${spent:.4f} / ${budget:.4f}），明天将自动重置。",
            )
