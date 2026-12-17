"""Administrator review. Site data never grants permission to execute a plugin."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from server.api.v1.router import get_ctx, require_admin
from server.auth import AuthPrincipal
from server.context import AppContext
from server.plugins.site_adapters import SITE_ID, SiteError
from server.plugins.site_updates import MAX_BYTES


class Check(BaseModel):
    model_config = ConfigDict(extra="forbid")
    address: str = Field(default="", max_length=360)
    content: str = Field(default="", max_length=MAX_BYTES)


class Subscription(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[0-9a-f]{24}$")
    fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    follow: StrictBool


class SiteVersion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    site: str = Field(pattern="^" + SITE_ID + "$")
    base: str = Field(pattern=r"^(builtin|[0-9a-f]{24})$")


class Covers(SiteVersion):
    action: Literal["scan", "allow", "remove"]
    origins: list[str] = Field(default_factory=list, max_length=4)
    receipt: str = Field(default="", pattern=r"^(?:[0-9a-f]{32})?$")


class Address(SiteVersion):
    origin: str = Field(min_length=1, max_length=280)
    receipt: str = Field(default="", pattern=r"^(?:[0-9a-f]{32})?$")


class Decision(SiteVersion):
    action: Literal["test", "apply", "dismiss", "pause", "resume", "rollback", "reset", "clear-address", "unpin"]
    digest: str = Field(default="", max_length=64)
    fingerprint: str = Field(default="", max_length=64)


def _admin(response: Response, principal: AuthPrincipal = Depends(require_admin)):
    response.headers["Cache-Control"] = "private, no-store"
    if principal.auth_mode not in ("cookie", "bearer") or not principal.is_admin:
        raise HTTPException(403, "请使用管理员账号登录后管理站点。")


def build_site_router():
    router = APIRouter(prefix="/api/v1/site-rules", tags=["site-rules"], dependencies=[Depends(_admin)])

    def run(ctx, fn=None, *args, **kwargs):
        try:
            message = fn(*args, **kwargs) if fn else ""
        except SiteError as exc:
            raise HTTPException(409, str(exc), headers={"Cache-Control": "no-store"}) from exc
        return dict(ctx.site_rules.read(), message=message)

    @router.get("")
    def status(ctx: AppContext = Depends(get_ctx)):
        return run(ctx)

    @router.post("/check")
    def check(body: Check, ctx: AppContext = Depends(get_ctx)):
        return run(ctx, ctx.site_rules.check, **body.model_dump())

    @router.post("/subscription")
    def subscription(body: Subscription, ctx: AppContext = Depends(get_ctx)):
        return run(ctx, ctx.site_rules.subscription, body.id, body.follow, body.fingerprint)

    @router.post("/covers")
    def covers(body: Covers, ctx: AppContext = Depends(get_ctx), user: AuthPrincipal = Depends(require_admin)):
        try:
            message, trial = ctx.site_rules.covers(user.user_id, **body.model_dump())
        except SiteError as exc:
            raise HTTPException(409, str(exc), headers={"Cache-Control": "no-store"}) from exc
        return dict(ctx.site_rules.read(), message=message, cover_trial=trial)

    @router.post("/address")
    def address(body: Address, ctx: AppContext = Depends(get_ctx)):
        try:
            message, trial = ctx.site_rules.address(**body.model_dump())
        except SiteError as exc:
            raise HTTPException(409, str(exc), headers={"Cache-Control": "no-store"}) from exc
        return dict(ctx.site_rules.read(), message=message, trial=trial)

    @router.post("/decide")
    def decide(body: Decision, ctx: AppContext = Depends(get_ctx)):
        if body.action in ("test", "apply", "dismiss"):
            return run(ctx, ctx.site_rules.review, **body.model_dump())
        return run(ctx, ctx.site_rules.control, body.site, body.base, body.action)

    return router
