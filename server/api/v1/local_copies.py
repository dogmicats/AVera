"""Manual saving is a stronger permission than watching a title or downloading to one device."""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, StrictBool, ConfigDict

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


class SaveBatch(BaseModel):
    items: list[SaveChoice] = Field(min_length=1, max_length=1024)


class SpaceTarget(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target_library_key: str = Field(min_length=1, max_length=256)


class CancelSave(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm: StrictBool


class QueueAction(BaseModel):
    action: Literal["pause", "retry"]
    job_ids: list[str] = Field(min_length=1, max_length=1024)


def _failure(exc: CopyIssue):
    code = str(exc)
    raise HTTPException(status_code=403 if code == "permission" else 409,
                        detail=ISSUES.get(code, ISSUES["source"])) from None


def build_local_copies_router():
    router = APIRouter(prefix="/api/v1/local-copies", tags=["Local copies"])

    @router.get("")
    def list_copies(item_id: int = Query(0, ge=0), user: AuthPrincipal = Depends(require_user),
                    bucket: Literal["recent", "active", "attention", "ready"] = "recent",
                    offset: int = Query(0, ge=0, le=1_000_000), q: str = Query("", max_length=160),
                    ctx: AppContext = Depends(get_ctx)):
        if not item_id and not user.is_admin:
            raise HTTPException(403, "请在有权限的影片详情中查看片源。")
        if item_id:
            assert_item_allowed(ctx, user, item_id=item_id)
        return ctx.local_copies.list(user.user_id, item_id, admin=user.is_admin,
                                     allowed=resolve_allowed_library_keys(ctx, user), bucket=bucket,
                                     offset=offset, q=q)

    @router.post("/space")
    def space(payload: SpaceTarget, user: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)):
        try:
            available = ctx.local_copies.available_space(user.user_id, payload.target_library_key)
        except CopyIssue as exc:
            _failure(exc)
        except OSError:
            available = None
        return {"available_bytes": available}

    @router.get("/batch-history")
    def batch_history(batch_id: int = Query(0, ge=0, le=2**53-1), offset: int = Query(0, ge=0, le=1024),
                      user: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)):
        from server.ingest.copy_history import history
        return history(ctx.local_copies, user.user_id, batch_id, offset,
                       resolve_allowed_library_keys(ctx, user))

    @router.get("/batch")
    def plan(q: str = Query("", max_length=160), actor_id: int = Query(0, ge=0),
             target_library_key: str = Query("", max_length=256), offset: int = Query(0, ge=0, le=1_000_000),
             user: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)):
        from server.ingest.copy_queue import preview
        try:
            return preview(ctx.local_copies, user.user_id, q=q, actor_id=actor_id,
                           target_key=target_library_key, offset=offset)
        except CopyIssue as exc:
            _failure(exc)

    @router.post("/batch")
    def batch(payload: SaveBatch, user: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)):
        from server.ingest.copy_queue import submit_batch
        try:
            return submit_batch(ctx.local_copies, user.user_id, payload.items)
        except CopyIssue as exc:
            _failure(exc)
        except OSError:
            _failure(CopyIssue("target"))

    @router.post("/control")
    def control(payload: QueueAction, user: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)):
        op = ctx.local_copies.pause if payload.action == "pause" else ctx.local_copies.retry
        done, rejected = [], []
        for job_id in dict.fromkeys(payload.job_ids):
            try:
                info = op(user.user_id, job_id)
                if info["state"] in (("paused",) if payload.action == "pause" else ("queued", "copying")) or info.get("pausing"):
                    done.append(job_id)
                else:
                    rejected.append({"job_id": job_id, "message": "任务状态已变化，请刷新查看。"})
            except CopyIssue as exc:
                rejected.append({"job_id": job_id, "message": ISSUES.get(str(exc), ISSUES["source"])})
        return {"accepted": done, "rejected": rejected}

    @router.get("/candidates")
    def candidates(q: str = Query("", max_length=160), user: AuthPrincipal = Depends(require_admin),
                   ctx: AppContext = Depends(get_ctx)):
        return {"items": ctx.local_copies.candidates(q, owner=user.user_id)}

    @router.post("")
    def save(payload: SaveChoice, user: AuthPrincipal = Depends(require_admin),
             ctx: AppContext = Depends(get_ctx)):
        assert_source_allowed(ctx, user, payload.source_id)
        try:
            return ctx.local_copies.submit(user.user_id, payload.item_id, payload.source_id,
                                           payload.target_library_key, payload.choice)
        except CopyIssue as exc:
            _failure(exc)

    @router.post("/{job_id}/pause")
    def pause(job_id: str, user: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx),
              generation: int | None = Query(None, ge=0, le=2**53 - 1)):
        try:
            return ctx.local_copies.pause(user.user_id, job_id, generation=generation)
        except CopyIssue as exc:
            _failure(exc)

    @router.post("/{job_id}/cancel")
    def cancel(job_id: str, payload: CancelSave, generation: int = Query(ge=1, le=2**53 - 1),
               user: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)):
        if not payload.confirm or not user.session_id or user.auth_mode not in ("cookie", "bearer"):
            raise HTTPException(403, "请从自己的保存任务确认取消。")
        try:
            return ctx.local_copies.cancel(user.user_id, job_id, generation=generation)
        except CopyIssue as exc:
            _failure(exc)

    @router.post("/{job_id}/unlock")
    def unlock(job_id: str, payload: CancelSave, generation: int = Query(ge=1, le=2**53 - 1),
               user: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)):
        if not payload.confirm or not user.session_id or user.auth_mode not in ("cookie", "bearer"):
            raise HTTPException(403, "请从本人的保存任务确认解锁。")
        try:
            return ctx.local_copies.unlock(user.user_id, job_id, generation=generation)
        except CopyIssue as exc:
            _failure(exc)

    @router.post("/{job_id}/forget")
    def forget(job_id: str, payload: CancelSave, generation: int = Query(ge=1, le=2**53 - 1),
               user: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)):
        if not payload.confirm or not user.session_id or user.auth_mode not in ("cookie", "bearer"):
            raise HTTPException(403, "请从本人的保存任务确认移除记录。")
        try:
            return ctx.local_copies.forget(user.user_id, job_id, generation, resolve_allowed_library_keys(ctx, user))
        except CopyIssue as exc:
            _failure(exc)

    @router.post("/{job_id}/discard")
    def discard(job_id: str, user: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)):
        try:
            return ctx.local_copies.discard(user.user_id, job_id)
        except CopyIssue as exc:
            _failure(exc)

    @router.post("/{job_id}/retry")
    def retry(job_id: str, user: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx),
              generation: int | None = Query(None, ge=0, le=2**53 - 1)):
        try:
            return ctx.local_copies.retry(user.user_id, job_id, generation=generation)
        except CopyIssue as exc:
            _failure(exc)

    return router
