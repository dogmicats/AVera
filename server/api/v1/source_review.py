"""Personal file review, available to signed-in library administrators only."""
from __future__ import annotations

from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pydantic import BaseModel, ConfigDict, Field

from server.api.v1.personal_updates import _private_view
from server.api.v1.router import get_ctx
from server.auth import AuthPrincipal
from server.context import AppContext
from server.domains import source_review


class FileReviewChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    stamp: str = Field(pattern=r"^[a-f0-9]{32}$")
    action: Literal["keep", "ignore", "reset"]


class SelectedSource(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_id: int = Field(gt=0, le=2**53 - 1, strict=True)
    stamp: str = Field(pattern=r"^[a-f0-9]{32}$")


class ReviewBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["remove", "restore"]
    items: list[SelectedSource] = Field(min_length=1, max_length=30)


def _reviewer(user: AuthPrincipal = Depends(_private_view)):
    if not user.is_admin or user.auth_mode not in ("cookie", "bearer"):
        raise HTTPException(403, "请以片库管理员账号登录后核对文件。")
    return user


def build_source_review_router():
    router = APIRouter(prefix="/api/v1/source-review", tags=["source-review"])

    @router.get("")
    def index(group: Literal["pending", "kept", "ignored", "missing", "small", "removed"] = "pending",
              q: str = Query("", max_length=180), offset: int = Query(0, ge=0, le=10000000),
              ctx: AppContext = Depends(get_ctx), user: AuthPrincipal = Depends(_reviewer)):
        return source_review.listing(ctx, user, group, q, offset)

    @router.post("/batch")
    def batch(body: ReviewBatch, ctx: AppContext = Depends(get_ctx), user: AuthPrincipal = Depends(_reviewer)):
        return source_review.batch(ctx, user, body.action, body.items)

    @router.post("/{source_id}")
    def check(body: FileReviewChoice, source_id: int = Path(gt=0, le=2**53 - 1),
              ctx: AppContext = Depends(get_ctx), user: AuthPrincipal = Depends(_reviewer)):
        return source_review.decide(ctx, user, source_id, body.stamp, body.action)

    return router
