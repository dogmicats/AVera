"""Manage optional previews without granting control of a provider or a playback URL."""
from __future__ import annotations

import sqlite3
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from server.api.v1.router import get_ctx, require_admin
from server.auth import AuthPrincipal
from server.media.preview_budget import Deferred
from server.media.preview_control import MESSAGES
from server.rbac import assert_source_allowed


class Choice(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    library_key: str = Field(min_length=1, max_length=256)
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    action: Literal["light", "deep", "pause", "resume", "off"]


def _admin(request: Request, response: Response, user: AuthPrincipal = Depends(require_admin)):
    if user.auth_mode not in ("bearer", "cookie") or not user.session_id:
        raise HTTPException(403, "请用本人的管理员账号登录。")
    if request.query_params:
        raise HTTPException(400, "请使用片源设置中的预览选项。")
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return user


def _checked(fn, *args):
    try:
        return fn(*args)
    except Deferred as exc:
        raise HTTPException(409, MESSAGES.get(str(exc), MESSAGES["changed"])) from None
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, AttributeError):
        raise HTTPException(503, "暂时无法核对网盘预览。请稍后刷新设置，正常播放不受影响。") from None


def preview_router():
    router = APIRouter(prefix="/preview-limits")

    @router.get("")
    def read(user=Depends(_admin), ctx=Depends(get_ctx)):
        return _checked(ctx.previews.snapshot, user.user_id)

    @router.post("")
    def change(payload: Choice, user=Depends(_admin), ctx=Depends(get_ctx)):
        return _checked(ctx.previews.choose, user.user_id, payload.library_key, payload.revision, payload.action)

    @router.get("/sources/{source_id}")
    def images(source_id: int = Path(gt=0, le=2**53 - 1), user=Depends(_admin), ctx=Depends(get_ctx)):
        assert_source_allowed(ctx, user, source_id)
        return _checked(ctx.previews.pictures, user.user_id, user.session_id, source_id)

    @router.get("/sources/{source_id}/status")
    def status(source_id: int = Path(gt=0, le=2**53 - 1), user=Depends(_admin), ctx=Depends(get_ctx)):
        assert_source_allowed(ctx, user, source_id)
        return _checked(ctx.previews.pictures, user.user_id, user.session_id, source_id, False)

    return router
