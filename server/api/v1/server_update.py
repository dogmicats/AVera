"""Interactive administrator commands to a separately installed local supervisor."""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field

from server.api.v1.router import get_ctx, require_admin
from server.auth import AuthPrincipal
from server.config import VERSION
from server.upgrade_wire import Pair


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["upgrade", "schedule", "now", "tonight", "cancel", "rollback"]
    instance: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    target: str = Field(pattern=r"^[a-f0-9]{64}$")
    job_id: str = Field(pattern=r"^([0-9a-f]{32})?$")
    revision: int = Field(ge=0, le=2**53 - 1)


class Enrollment(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["prepare", "cancel"]


class UpdateRoute(APIRoute):
    def get_route_handler(self):
        original = super().get_route_handler()

        async def private(request: Request):
            try:
                response = await original(request)
            except RequestValidationError:
                response = JSONResponse({"detail": "请刷新后选择当前提供的版本和时间。"}, 422)
            except HTTPException as exc:
                response = JSONResponse({"detail": exc.detail if exc.status_code not in (401, 403)
                                         else "请用本人的管理员账号登录。"}, exc.status_code)
            response.headers["Cache-Control"] = "private, no-store"
            response.headers["Referrer-Policy"] = "no-referrer"
            return response

        return private


def _principal(request: Request, user: AuthPrincipal = Depends(require_admin)):
    if user.auth_mode not in {"bearer", "cookie"} or not user.session_id:
        raise HTTPException(403)
    if request.query_params:
        raise HTTPException(400, "请使用当前服务器的版本与更新入口。")
    return user


def _describe_offer(result: dict) -> dict:
    """Same release label does not imply the same bytes. Never grant an operation here."""
    offer, job = result.get("available"), result.get("job")
    if offer is None:
        return result
    if not isinstance(offer, dict) or job is not None and not isinstance(job, dict):
        raise ValueError("update response")

    def valid(value):
        return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None

    previous = (job or {}).get("state") in ("failed", "restored")
    if not valid(offer.get("target")) or previous and not valid(job.get("target")):
        # Old clients also require a usable target to initiate a change.
        offer = {"target": "", "version": "", "notes": ""}
        kind = "invalid"
    elif previous and job["target"] == offer["target"]:
        kind = "retry"
    elif previous and offer.get("version") and job.get("version") == offer["version"]:
        kind = "replacement"
    else:
        kind = "new"
    return {**result, "available": {**offer, "kind": kind}}


def _request(principal: AuthPrincipal, ctx, change: Change | None = None):
    location = os.environ.get("AVERA_UPGRADE_CONNECTION", "").strip()
    if not location:
        if change:
            raise HTTPException(409, "这台服务器还没有接入升级服务。")
        from server.upgrade_enrollment import handover
        return {
            "enrollment": handover(ctx.settings, VERSION, principal),
            "paired": False, "instance": "", "current": VERSION,
            "server_name": ctx.settings.server_name or "当前服务器",
            "reason": "not_installed", "zone": "", "night": "",
            "message": "这台服务器尚未接入自动更新。请在安装这台服务器的设备上配对升级服务。现有备份和手动更新仍可用。",
            "available": None, "rollback": None, "job": None,
        }
    try:
        pair = Pair.load(Path(location))
        if change and change.instance != pair.instance:
            raise HTTPException(409, "连接的服务器已变更，请重新查看版本。")
        result = pair.call(principal.user_id, principal.session_id, change.model_dump() if change else None)
        if result.get("error") == "denied":
            raise HTTPException(403)
        if result.get("error") == "changed":
            raise HTTPException(409, "当前任务或目标版本已变化。请先核对最新进度。")
        if result.get("instance") != pair.instance or result.get("paired") is not True:
            raise ValueError("identity")
        return _describe_offer(result)
    except (ValueError, TypeError, KeyError, OSError, AttributeError, RecursionError):
        # A lost reply can follow a committed request. Never retry the write here.
        raise HTTPException(503, "暂时无法确认升级进度。请稍后刷新查看，先不要重复提交。") from None


def build_server_update_router():
    router = APIRouter(prefix="/api/v1/update", route_class=UpdateRoute)

    @router.get("/server")
    def status(user=Depends(_principal), ctx=Depends(get_ctx)):
        return _request(user, ctx)

    @router.post("/enrollment")
    def prepare_enrollment(payload: Enrollment, user=Depends(_principal), ctx=Depends(get_ctx)):
        from server.upgrade_enrollment import handover
        if os.getenv("AVERA_UPGRADE_CONNECTION"):
            raise HTTPException(409, "这台服务器已有更新服务，请检查连接。")
        try:
            result = handover(ctx.settings, VERSION, user, payload.action)
        except (PermissionError, ValueError, OSError):
            raise HTTPException(409, "当前无法更改接入许可，请重新检查安装状态。") from None
        if result["state"] in {"unsupported", "busy"}:
            raise HTTPException(409, result["message"])
        return _request(user, ctx)

    @router.post("/server")
    def change_server(change: Change, user=Depends(_principal), ctx=Depends(get_ctx)):
        return _request(user, ctx, change)

    return router
