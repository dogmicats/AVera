"""Only the signed local mobile channel is reachable here. No upgrade commands."""
from __future__ import annotations

from cryptography.exceptions import InvalidSignature
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.background import BackgroundTask

from server import phone_releases
from server.api.v1.router import require_user
from server.auth import AuthPrincipal

_HEADERS = {"Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff"}
_BAD_RELEASE = (InvalidSignature, OSError, TypeError, ValueError, RecursionError, OverflowError)


def _authorized(request: Request, user: AuthPrincipal = Depends(require_user)):
    if user.auth_mode not in {"bearer", "cookie"} or not user.session_id:
        raise HTTPException(403, "请用自己的账号登录。", headers=_HEADERS)
    if request.query_params:
        raise HTTPException(400, "请从手机应用检查更新。", headers=_HEADERS)


def _unverified():
    return HTTPException(503, "安装包信息无法核实，当前应用仍可使用。请稍后再检查。", headers=_HEADERS)


def _chunks(f, remaining):
    try:
        while remaining:
            chunk = f.read(min(256 * 1024, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk
    finally:
        f.close()


def build_client_update_router():
    router = APIRouter(prefix="/api/v1/update/client", dependencies=[Depends(_authorized)])

    @router.get("/android")
    def android_status():
        try:
            item = phone_releases.current()
        except _BAD_RELEASE:
            raise _unverified() from None
        if item is None:
            data = {"status": "unpublished"}
        elif not item.compatible:
            data = {"status": "incompatible"}
        else:
            data = {"status": "available", "release": item.public()}
        return JSONResponse(data, headers=_HEADERS)

    @router.get("/android/{digest}")
    def android_artifact(digest: str):
        if not phone_releases.HEX.fullmatch(digest):
            raise HTTPException(404, "请重新检查手机应用更新。", headers=_HEADERS)
        try:
            item = phone_releases.current()
            if not item or not item.compatible or item.data["sha256"] != digest:
                raise HTTPException(409, "手机安装包有变化，请重新检查。", headers=_HEADERS)
            f = item.verified_stream()
        except _BAD_RELEASE:
            raise _unverified() from None
        return StreamingResponse(
            _chunks(f, item.data["size"]),
            media_type="application/vnd.android.package-archive",
            headers={**_HEADERS, "Content-Length": str(item.data["size"]),
                     "Content-Disposition": 'attachment; filename="AVera-Android.apk"'},
            background=BackgroundTask(f.close),
        )

    return router
