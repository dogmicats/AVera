"""Account-bound, non-executable candidate pages. No generic plugin RPC."""
from __future__ import annotations

from typing import Literal, Any

from fastapi import APIRouter, Depends, Path
from pydantic import BaseModel, ConfigDict, Field

from server.api.v1.downloads import PrivateRoute, _session
from server.api.v1.router import get_ctx
from server.auth import AuthPrincipal
from server.context import AppContext
from server.plugins import candidates
from server.rbac import assert_can_download


class ReviewCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")
    owner: int = Field(gt=0, strict=True)
    revision: str = Field(pattern="^[a-f0-9]{32}$")
    action: Literal["browse", "decide", "manage", "save"]
    payload: dict[str, Any] = Field(default_factory=dict, max_length=4)


def _owner(user: AuthPrincipal = Depends(_session)):
    if not user.is_admin:
        raise PermissionError
    return user


def build_candidate_router():
    router = APIRouter(prefix="/api/v1/candidate-lists", tags=["candidate-lists"], route_class=PrivateRoute)

    @router.get("")
    def index(user: AuthPrincipal = Depends(_owner), ctx: AppContext = Depends(get_ctx)):
        return candidates.visible(ctx.plugins, user.user_id)

    @router.post("/{plugin_id}")
    def run(data: ReviewCommand, plugin_id: str = Path(pattern=r"^[a-z0-9][a-z0-9_-]{1,48}$"),
            user: AuthPrincipal = Depends(_owner), ctx: AppContext = Depends(get_ctx)):
        if user.user_id != data.owner:
            raise PermissionError
        if data.action == "save":
            assert_can_download(user)
        result = candidates.run(ctx, plugin_id, user.user_id, data.revision, data.action, data.payload)
        return {"ok":True, "result":result}

    return router
