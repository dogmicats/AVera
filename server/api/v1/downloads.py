"""Session-only download controls, never an arbitrary provider RPC relay."""
from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from server.api.v1.router import get_ctx, require_user
from server.auth import AuthPrincipal
from server.downloads import inboxes
from server.downloads.providers import Unavailable
from server.rbac import assert_can_download


class PrivateRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def wrapped(request: Request):
            try:
                response = await handle(request)
            except RequestValidationError:
                # Never echo a rejected input (link, folder, QR nonce) in a 422 response.
                response = JSONResponse({"detail": "请重新选择有效的条目。"}, status_code=422)
            except PermissionError:
                response = JSONResponse({"detail": "请用自己的账号查看下载权限。"}, status_code=403)
            except HTTPException as exc:
                response = JSONResponse({"detail": "请登录自己的账号并确认下载权限。"}, status_code=exc.status_code)
            except ValueError:
                response = JSONResponse({"detail": "选择或状态已变化，请刷新后核对原记录。"}, status_code=409)
            except Unavailable:
                response = JSONResponse({"detail": "原服务暂时无法确认，请检查启用状态和账号。"}, status_code=503)
            response.headers["Cache-Control"] = "private, no-store"
            response.headers["Pragma"] = "no-cache"
            response.headers["Referrer-Policy"] = "no-referrer"
            return response

        return wrapped


def _session(user: AuthPrincipal = Depends(require_user)):
    if not user.session_id or user.auth_mode not in ("cookie", "bearer"):
        raise PermissionError
    return user


def _writer(user: AuthPrincipal = Depends(_session)):
    assert_can_download(user)
    return user


class _Payload(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class WorkStatus(_Payload):
    number: str = Field(min_length=1, max_length=180)


class AlternateResource(_Payload):
    revision: int = Field(ge=1, le=2**53-1)
    choice: str = Field(default="", pattern="^(?:[a-f0-9]{32})?$")


class RotationPolicy(_Payload):
    provider: str = Field(min_length=1, max_length=120)
    revision: str = Field(min_length=32, max_length=64)
    enabled: bool = Field(strict=True)
    backup: bool = Field(strict=True)


class TaskAction(_Payload):
    action: Literal["pause", "resume", "cancel", "dismiss", "prioritize", "normalize", "check",
                    "confirm_arrival", "mark_arrived", "move_to_backup"]
    revision: int = Field(ge=1, le=2**53 - 1)


class ReviewBatch(_Payload):
    action: Literal["recheck_all", "confirm_arrivals", "dismiss_failed", "move_to_backup", "reconcile_owned"]


class CancelRemote(_Payload):
    revision: int = Field(ge=1, le=2**53 - 1)
    confirmation: str = Field(pattern="^[a-f0-9]{64}$")
    confirm: bool


class ConfirmArrival(_Payload):
    library_id: int = Field(gt=0, le=2**53 - 1)
    revision: str = Field(pattern="^[a-f0-9]{32}$")
    confirm: bool


class ChangeTargetItem(_Payload):
    task_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    revision: int = Field(ge=1, le=2**53 - 1)


class ConfirmTargetItem(ChangeTargetItem):
    proof: str = Field(pattern=r"^[0-9]{10}\.[a-f0-9]{64}$")


class PreviewTarget(_Payload):
    recover: bool = False
    provider: str = Field(min_length=1, max_length=120)
    folder_id: str = Field(min_length=1, max_length=120)
    items: list[ChangeTargetItem] = Field(min_length=1, max_length=50)


class ConfirmTarget(PreviewTarget):
    failure_confirmed: bool = False
    items: list[ConfirmTargetItem] = Field(min_length=1, max_length=50)
    confirm: Literal[True]


class AccountConnection(_Payload):
    endpoint: str = Field(min_length=1, max_length=320)
    username: str = Field(min_length=1, max_length=96)
    password: SecretStr = Field(min_length=1, max_length=512)
    otp: SecretStr = Field(default=SecretStr(""), max_length=16)
    driver: str = Field(min_length=1, max_length=40)
    confirm: bool
    revision: str = Field(min_length=1, max_length=100)


class LoginPoll(_Payload):
    login_id: str = Field(min_length=1, max_length=64)


class Parent(_Payload):
    parent_id: str = Field(min_length=1, max_length=120)


class Folder(_Payload):
    waiting_revision: str | None = Field(default=None, pattern="^[a-f0-9]{32}$")
    key: str = Field(min_length=1, max_length=120)
    folder_id: str = Field(min_length=1, max_length=120)


class OrderFolder(_Payload):
    revision: int = Field(ge=1, le=2**53 - 1)
    folder_id: str = Field(min_length=1, max_length=120)
    confirm: bool


class BatchChoice(_Payload):
    id: str = Field(pattern="^[0-9a-f]{32}$")
    revision: str = Field(pattern="^[0-9a-f]{32}$")
    provider: str = Field(max_length=100)
    duration: Literal["next", "always"]
    confirm: bool


class RoutePreference(_Payload):
    protocol: Literal["magnet", "ed2k"]
    provider: str = Field(max_length=49)
    previous: str = Field(max_length=49)


class LinkInput(_Payload):
    download_ticket: str = Field(default="", pattern=r"^(?:[0-9a-f]{32})?$")
    selected_uri: str = Field(min_length=1, max_length=8192)
    item_id: int | None = Field(default=None, ge=1, le=2**53 - 1)
    catalog_id: int | None = Field(default=None, ge=1, le=2**53 - 1)
    canonical_key: str = Field(default="", max_length=180)
    origin: Literal["manual", "sniff", "discovery", "creator", "drama"] = "manual"
    title: str = Field(default="", max_length=240)


class LinkIDs(_Payload):
    ids: list[Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]] = Field(min_length=1, max_length=50)


class LinkQuery(_Payload):
    q: str = Field(default="", max_length=128)
    limit: int = Field(default=30, ge=1, le=100)
    offset: int = Field(default=0, ge=0, le=2**31 - 1)


class SelectionDraft(_Payload):
    item_id: int | None = Field(default=None, ge=1, le=2**53 - 1)
    selected_uri: str = Field(default="", max_length=8192)
    link_id: str = Field(default="", pattern=r"^(?:[a-f0-9]{32})?$")
    folder_key: str = Field(default="", max_length=120)
    once_folder_id: str = Field(default="", max_length=120)
    provider: str = Field(min_length=1, max_length=49)
    use_route: bool = False
    selection_revision: str = Field(default="", pattern=r"^(?:[a-f0-9]{32})?$")


class PoolPick(SelectionDraft):
    plan_revision: str = Field(default="", pattern=r"^(?:[a-f0-9]{32})?$")
    confirm_history: bool = False


class PreviewList(_Payload):
    picks: list[SelectionDraft] = Field(min_length=1, max_length=50)


class DirectoryRule(_Payload):
    source: str = Field(default="", max_length=30)
    decision: str = Field(default="", max_length=30)
    purpose: str = Field(default="", max_length=30)
    marks: list[Annotated[str, Field(max_length=20)]] = Field(default_factory=list, max_length=12)
    key: str = Field(min_length=1, max_length=120)


class LibraryPair(_Payload):
    revision: str = Field(pattern=r"^[a-f0-9]{32}$")
    key: str = Field(min_length=1, max_length=120)
    library_id: int | None = Field(ge=1, le=2**53 - 1)


class FolderSettings(_Payload):
    revision: str = Field(pattern=r"^[a-f0-9]{32}$")
    action: Literal["rules", "add", "remove"]
    key: str = Field(default="", max_length=120)
    folder_id: str = Field(default="", max_length=120)
    label: str = Field(default="", max_length=36)
    rules: list[DirectoryRule] = Field(default_factory=list, max_length=25)


def build_downloads_router():
    router = APIRouter(prefix="/api/v1/downloads", tags=["downloads"], route_class=PrivateRoute)

    @router.get("")
    def list_downloads(tab: Literal["active", "review", "completed", "all"] = "active",
                       offset: int = Query(0, ge=0, le=10_000_000), limit: int = Query(30, ge=1, le=100),
                       queue: str = Query("", pattern="^(?:[a-f0-9]{32}|group-[a-z]+|review-(?:manual|waiting|failed))?$"),
                       me=Depends(_session), ctx=Depends(get_ctx)):
        return ctx.downloads.listing(me.user_id, tab=tab, limit=limit, offset=offset, queue=queue)

    @router.post("/work-status")
    def work_status(data: WorkStatus, me=Depends(_writer), ctx=Depends(get_ctx)):
        from server.downloads import queue
        with ctx.db.user_db() as c:
            queue.check_user(c, me.user_id)
            row = c.execute(
                "SELECT * FROM download_tasks WHERE user_id=? AND work_key=? AND state!='cancelled' "
                "ORDER BY state='completed',id DESC LIMIT 1", (me.user_id, queue.work_key(data.number))
            ).fetchone()
            if not row:
                return {"task": None}
            item = queue.present(dict(row), internal=False)
            return {"task": {key: item.get(key) for key in
                             ("state", "progress", "receipt_uncertain", "migration_hold", "paused")}}

    @router.post("/tasks/{task_id}/alternatives")
    def rotation_alternatives(task_id: str, data: AlternateResource, me=Depends(_writer), ctx=Depends(get_ctx)):
        from server.downloads.rotation import compare
        return compare(ctx.downloads,me.user_id,task_id,**data.model_dump())

    @router.post("/rotation")
    def rotation_policy(data: RotationPolicy, me=Depends(_writer), ctx=Depends(get_ctx)):
        from server.downloads.rotation import configure
        return configure(ctx.downloads, me.user_id, **data.model_dump())

    @router.get("/tasks/{task_id}/inventory-match")
    def current_match(task_id: str, me=Depends(_writer), ctx=Depends(get_ctx)):
        from server.downloads.reconcile import current_file
        return current_file(ctx.downloads, me.user_id, task_id)

    @router.post("/tasks/{task_id}/remote-cancel")
    def remote_cancel(task_id: str, data: CancelRemote, me=Depends(_writer), ctx=Depends(get_ctx)):
        from server.downloads.remote_cancel import request
        return request(ctx.downloads, me.user_id, task_id, **data.model_dump())

    @router.post("/batch-choice")
    def choose_for_batch(payload: BatchChoice, me=Depends(_writer), ctx=Depends(get_ctx)):
        from server.downloads.batches import change
        return change(ctx.downloads, me.user_id, **payload.model_dump())

    @router.get("/activity")
    def activity(details: bool = False, me=Depends(_session), ctx=Depends(get_ctx)):
        from server.downloads.activity import snapshot
        return snapshot(ctx, me.user_id, details=details)

    @router.get("/completed")
    def completed_downloads(offset: int = Query(0, ge=0, le=10_000_000), limit: int = Query(30, ge=1, le=100),
                            q: str = "", scope: Literal["all", "cloud", "local"] = "all",
                            me=Depends(_writer), ctx=Depends(get_ctx)):
        from server.downloads.completed import listing
        return listing(ctx, me.user_id, offset=offset, limit=limit, q=q, scope=scope)

    @router.get("/choices")
    def download_choices(me=Depends(_writer), ctx=Depends(get_ctx)):
        return ctx.downloads.choices(me.user_id)

    @router.post("/links/save")
    def save_link(data: LinkInput, me=Depends(_writer), ctx=Depends(get_ctx)):
        return ctx.downloads.links.save(me.user_id, **data.model_dump())

    @router.post("/links/list")
    def saved_links(data: LinkQuery, me=Depends(_writer), ctx=Depends(get_ctx)):
        return ctx.downloads.links.listing(me.user_id, data.q, data.offset, data.limit)

    @router.post("/links/copy")
    def copy_links(data: LinkIDs, me=Depends(_writer), ctx=Depends(get_ctx)):
        return ctx.downloads.links.copy(me.user_id, data.ids)

    @router.post("/links/remove")
    def remove_links(data: LinkIDs, me=Depends(_writer), ctx=Depends(get_ctx)):
        return ctx.downloads.links.remove(me.user_id, data.ids)

    @router.post("/routes")
    def update_download_route(data: RoutePreference, me=Depends(_writer), ctx=Depends(get_ctx)):
        return ctx.downloads.route(me.user_id, data.protocol, data.provider, data.previous)

    @router.post("/preview")
    def preview_selection(data: PreviewList, me=Depends(_writer), ctx=Depends(get_ctx)):
        return ctx.downloads.planning.preview(me.user_id, [item.model_dump() for item in data.picks],
                                              session=me.session_id)

    @router.get("/providers/{provider}/inboxes")
    def incoming_folders(provider: str, me=Depends(_writer), ctx=Depends(get_ctx)):
        return inboxes.manage(ctx.downloads, me.user_id, provider)

    @router.post("/providers/{provider}/inboxes")
    def pair_library(provider: str, data: LibraryPair, me=Depends(_writer), ctx=Depends(get_ctx)):
        return inboxes.manage(ctx.downloads, me.user_id, provider, data.model_dump())

    @router.get("/providers/{provider}/places")
    def list_places(provider: str, me=Depends(_writer), ctx=Depends(get_ctx)):
        return ctx.downloads.directories.preferences(me.user_id, provider)

    @router.post("/providers/{provider}/places")
    def edit_places(provider: str, data: FolderSettings, me=Depends(_writer), ctx=Depends(get_ctx)):
        return ctx.downloads.directories.preferences(me.user_id, provider, operation=data.model_dump(),
                                                     session=me.session_id)

    @router.post("/selections")
    def select_download(data: PoolPick, me=Depends(_writer), ctx=Depends(get_ctx)):
        return ctx.downloads.planning.select(me.user_id, session=me.session_id, **data.model_dump())

    @router.post("/retarget/preview")
    def preview_target(data: PreviewTarget, me=Depends(_writer), ctx=Depends(get_ctx)):
        from server.downloads.retarget import change_targets
        return change_targets(ctx.downloads, me.user_id, me.session_id, **data.model_dump())

    @router.post("/retarget/confirm")
    def confirm_target(data: ConfirmTarget, me=Depends(_writer), ctx=Depends(get_ctx)):
        from server.downloads.retarget import change_targets
        return change_targets(ctx.downloads, me.user_id, me.session_id, **data.model_dump())

    @router.get("/tasks/{task_id}/arrival")
    def read_arrival(task_id: str, me=Depends(_writer), ctx=Depends(get_ctx)):
        if not me.is_admin:
            raise PermissionError
        return inboxes.arrival(ctx.downloads, me.user_id, task_id)

    @router.post("/tasks/{task_id}/arrival")
    def pair_arrival(task_id: str, data: ConfirmArrival, me=Depends(_writer), ctx=Depends(get_ctx)):
        if not me.is_admin or not data.confirm:
            raise PermissionError
        return inboxes.arrival(ctx.downloads, me.user_id, task_id, data.model_dump())

    @router.post("/tasks/{task_id}/folder")
    def choose_once(task_id: str, data: OrderFolder, me=Depends(_writer), ctx=Depends(get_ctx)):
        if not data.confirm:
            raise ValueError
        return ctx.downloads.planning.assign(me.user_id, task_id, data.revision, data.folder_id, me.session_id)

    @router.post("/review/batch")
    @router.post("/review-batch", operation_id="review_batch_downloads_legacy")
    def review_batch(data: ReviewBatch, me=Depends(_writer), ctx=Depends(get_ctx)):
        return ctx.downloads.review_batch(me.user_id, data.action)

    @router.post("/tasks/{task_id}")
    def change_download(task_id: str, data: TaskAction, me=Depends(_writer), ctx=Depends(get_ctx)):
        return ctx.downloads.change(me.user_id, task_id, data.action, data.revision)

    @router.post("/receivers/{provider}/enable")
    def enable_adapter(provider: str, data: _Payload, me=Depends(_writer), ctx=Depends(get_ctx)):
        from server.downloads.upgrades import _operator
        _operator()
        if not me.is_admin or ctx.downloads.dispatch.upgrades_only:
            raise PermissionError
        return ctx.plugins.enable_receiver(provider)

    @router.post("/providers/{provider}/connect")
    def connect_account(provider: str, data: AccountConnection, request: Request,
                        me=Depends(_writer), ctx=Depends(get_ctx)):
        if not me.is_admin or not data.confirm or ctx.downloads.dispatch.upgrades_only:
            raise PermissionError
        loopback = ("127.0.0.1", "::1", "localhost")
        if request.url.scheme != "https" and not (request.client and request.client.host in loopback
                                                  and request.url.hostname in loopback):
            raise PermissionError
        return ctx.downloads.access.connect(me.user_id, provider, data)

    @router.post("/providers/{provider}/login")
    def provider_login(provider: str, data: _Payload, me=Depends(_writer), ctx=Depends(get_ctx)):
        return ctx.downloads.access.login(me.user_id, provider, me.session_id)

    @router.post("/providers/{provider}/login/poll")
    def provider_poll(provider: str, data: LoginPoll, me=Depends(_writer), ctx=Depends(get_ctx)):
        return ctx.downloads.access.login(me.user_id, provider, me.session_id, data.login_id)

    @router.post("/providers/{provider}/status")
    def provider_status(provider: str, data: _Payload, me=Depends(_writer), ctx=Depends(get_ctx)):
        return ctx.downloads.access.status(me.user_id, provider)

    @router.post("/providers/{provider}/folders")
    def provider_folders(provider: str, data: Parent, me=Depends(_writer), ctx=Depends(get_ctx)):
        return ctx.downloads.access.folders(me.user_id, provider, me.session_id, data.parent_id)

    @router.post("/providers/{provider}/destination")
    def provider_destination(provider: str, data: Folder, me=Depends(_writer), ctx=Depends(get_ctx)):
        return ctx.downloads.access.bind_folder(me.user_id, provider, me.session_id, data.key, data.folder_id,
                                                waiting_revision=data.waiting_revision)

    return router
