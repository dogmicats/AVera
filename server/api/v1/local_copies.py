"""Manual saving is a stronger permission than watching a title or downloading to one device."""

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from server.api.v1.router import get_ctx, require_admin, require_user
from server.auth import AuthPrincipal
from server.context import AppContext
from server.ingest.local_copies import CopyIssue, ISSUES
from server.rbac import assert_item_allowed, assert_source_allowed, resolve_allowed_library_keys


class SaveChoice(BaseModel):
    source_id: int = Field(gt=0)
    item_id: int = Field(gt=0)
    target_library_key: str = Field(min_length=1, max_length=256)
    choice: str = Field(min_length=1, max_length=128)


def _failure(exc: CopyIssue):
    code = str(exc)
    raise HTTPException(status_code=403 if code == "permission" else 409,
                        detail=ISSUES.get(code, ISSUES["source"])) from None


def build_local_copies_router():
    router = APIRouter(prefix="/api/v1/local-copies", tags=["Local copies"])

    @router.get("")
    def list_copies(item_id: int = Query(0, ge=0), user: AuthPrincipal = Depends(require_user),
                    ctx: AppContext = Depends(get_ctx)):
        if not item_id and not user.is_admin:
            raise HTTPException(403, "请在有权限的影片详情中查看片源。")
        if item_id:
            assert_item_allowed(ctx, user, item_id=item_id)
        return ctx.local_copies.list(user.user_id, item_id, admin=user.is_admin,
                                     allowed=resolve_allowed_library_keys(ctx, user))

    @router.get("/candidates")
    def candidates(q: str = Query("", max_length=160), user: AuthPrincipal = Depends(require_admin),
                   ctx: AppContext = Depends(get_ctx)):
        return {"items": ctx.local_copies.candidates(q)}

    @router.post("")
    def save(payload: SaveChoice, user: AuthPrincipal = Depends(require_admin),
             ctx: AppContext = Depends(get_ctx)):
        assert_source_allowed(ctx, user, payload.source_id)
        try:
            return ctx.local_copies.submit(user.user_id, payload.item_id, payload.source_id,
                                           payload.target_library_key, payload.choice)
        except CopyIssue as exc:
            _failure(exc)

    @router.post("/{job_id}/retry")
    def retry(job_id: str, user: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)):
        try:
            return ctx.local_copies.retry(user.user_id, job_id)
        except CopyIssue as exc:
            _failure(exc)

    return router
