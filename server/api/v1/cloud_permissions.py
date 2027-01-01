"""Administrative, folder-scoped controls. No filesystem paths accepted from callers."""
from typing import Literal
import sqlite3
import subprocess

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from server.api.v1.router import get_ctx, require_admin
from server.media import cloud_permissions as grants, cloud_reads
from server.media.preview_budget import Deferred
from server.rbac import assert_library_allowed, assert_source_allowed


class Change(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    revision: str = Field(pattern="^[a-f0-9]{64}$")
    policy: grants.Policy
    acknowledge: bool = False


class RequestRead(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    source_id: int = Field(gt=0, le=2**53-1)
    revision: str = Field(pattern="^[a-f0-9]{64}$")
    action: Literal["probe", "cover", "subtitle"]
    full: bool = False
    consent: str = Field("", max_length=64)


class Decision(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    id: int = Field(gt=0, le=2**53-1)
    version: str = Field(min_length=1, max_length=128)
    action: Literal["approve", "archive", "recycle", "restore", "recheck"]
    confirm: bool


def checked(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    except (sqlite3.Error, OSError, subprocess.SubprocessError, Deferred, RuntimeError):
        raise HTTPException(409, "请检查挂载、读写权限、文件格式和 FFmpeg。操作已停止，请核对结果。") from None


def cloud_router():
    def admin(key: str, response: Response, user=Depends(require_admin), ctx=Depends(get_ctx)):
        if user.auth_mode not in ("bearer", "cookie") or not user.session_id:
            raise HTTPException(403, "请用本人的管理员账号登录。")
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        assert_library_allowed(ctx, user, key)
        return user

    router = APIRouter(prefix="/cloud-permissions/{key}")

    @router.get("")
    def show(key: str, ctx=Depends(get_ctx), user=Depends(admin)):
        return checked(grants.snapshot, ctx.db, key)

    @router.put("")
    def update(key: str, payload: Change, ctx=Depends(get_ctx), user=Depends(admin)):
        return checked(grants.save, ctx.db, key, payload.revision, payload.policy, payload.acknowledge, user.user_id)

    @router.get("/sources")
    def listing(key: str, q: str = Query("", max_length=150), ctx=Depends(get_ctx), user=Depends(admin)):
        return {"items": checked(grants.listing, ctx.db, key, q)}

    @router.post("/prepare")
    def prepare(key: str, payload: RequestRead, ctx=Depends(get_ctx), user=Depends(admin)):
        assert_source_allowed(ctx, user, payload.source_id)
        return checked(cloud_reads.prepare, ctx.db, key, payload.source_id, payload.revision, payload.action)

    @router.post("/read")
    def run(key: str, payload: RequestRead, ctx=Depends(get_ctx), user=Depends(admin)):
        assert_source_allowed(ctx,user,payload.source_id)
        return checked(cloud_reads.read, ctx, key, payload.source_id, payload.revision,
                       payload.action, full=payload.full, consent=payload.consent)

    @router.get("/wash")
    def wash(key: str, cursor: str = Query("", pattern=r"^(?:[0-3]-[0-9]{1,18})?$"),
             ctx=Depends(get_ctx), user=Depends(admin)):
        from server.scraper.cloud_wash import pending
        return checked(pending, ctx, key, cursor)

    @router.post("/wash")
    def decide(key: str, payload: Decision, ctx=Depends(get_ctx), user=Depends(admin)):
        from server.scraper.cloud_wash import decide
        return checked(decide, ctx, key, payload, user.user_id)

    return router
