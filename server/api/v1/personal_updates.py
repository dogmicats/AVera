"""Personal changes and hydration of a tab's temporary, local selection."""
from __future__ import annotations

import json
from collections import defaultdict
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response
from pydantic import BaseModel, Field

from server.api.v1.router import get_ctx, require_user
from server.auth import AuthPrincipal
from server.context import AppContext
from server.domains.local_samples import SAMPLE_VERSION, potentially_local
from server.media.cloud_guard import get_cloud_mount_scope
from server.domains.personal_updates import PAGE_SIZE, record_seen, request_from_update, updates
from server.ingest.inventory import source_condition
from server.providers.base import compute_marks
from server.rbac import resolve_allowed_library_keys

Id = Annotated[int, Field(gt=0, le=2**53 - 1, strict=True)]


class Confirmation(BaseModel):
    ids: list[Id] = Field(min_length=1, max_length=PAGE_SIZE)


class Selection(BaseModel):
    ids: list[Id] = Field(max_length=24)


class SampleRequest(BaseModel):
    source_id: Id
    inline: bool = False
    verify: str | None = Field(default=None, pattern=r"^[a-f0-9]{24}$")


def _private_view(response: Response, user: AuthPrincipal = Depends(require_user)):
    response.headers["Cache-Control"] = "private, no-store"
    if user.auth_mode in ("cast", "scoped_token"):
        raise HTTPException(403, "请登录自己的账号查看。")
    return user


def selected_cards(ctx: AppContext, user: AuthPrincipal, ids: list[int]) -> list[dict]:
    ordered = list(dict.fromkeys(ids))
    if not ordered:
        return []
    allowed = resolve_allowed_library_keys(ctx, user)
    visible, params = source_condition(allowed)
    hidden = ctx.smart_groups.get_hidden_item_ids(scope="catalog", user_id=user.user_id)
    online, counts = set(), defaultdict(int)
    tags, sub, previews = defaultdict(set), set(), {}
    clouds = get_cloud_mount_scope(ctx.db)
    with ctx.db.catalog_db() as conn:
        for source in conn.execute(
            "SELECT cs.id,cs.item_id,cs.version_tags_json,cs.has_external_sub,cs.library_key,cs.is_online,"
            "cs.is_strm,cs.file_path,cs.provider,l.provider AS library_provider FROM catalog_sources cs "
            "LEFT JOIN libraries l ON l.library_key=cs.library_key "
            f"WHERE cs.item_id IN (SELECT value FROM json_each(?)) AND {visible} "
            "ORDER BY cs.file_size DESC,cs.id", (json.dumps(ordered), *params),
        ):
            tags[source["item_id"]].update(json.loads(source["version_tags_json"] or "[]"))
            iid = source["item_id"]
            counts[iid] += 1
            if source["is_online"]:
                online.add(iid)
            if source["is_online"] and potentially_local(source, clouds):
                previews.setdefault(source["item_id"], source)
            if source["has_external_sub"]:
                sub.add(source["item_id"])
        # Match the library's permission scope. Metadata-only entries are
        # browsable by an unrestricted account, but never grant a library.
        visible_ids = set(ordered if allowed is None else counts) - hidden
        rows = {r["id"]: dict(r) for r in conn.execute(
            "SELECT * FROM catalog_items WHERE id IN (SELECT value FROM json_each(?))", (json.dumps(sorted(visible_ids)),)
        )}
    with ctx.db.user_db() as users:
        saved = {r[0] for r in users.execute(
            "SELECT canonical_key FROM watch_later WHERE user_id=? AND canonical_key IN (SELECT value FROM json_each(?))",
            (user.user_id, json.dumps([r["canonical_key"] for r in rows.values()])),
        )}
    overrides = ctx.query_builder.load_overrides_map([r["canonical_key"] for r in rows.values()], user.user_id)
    result = []
    for iid in ordered:
        if iid not in rows:
            continue
        card = ctx.discovery._row_to_simple_card(rows[iid], sign_fn=ctx.sign_media_urls)
        ctx.query_builder.apply_overrides_to_card(card, overrides.get(card["canonical_key"]))
        card["marks"] = compute_marks(tags[iid], has_external_sub=iid in sub)
        # Do not load a remote poster from a private metadata override in this view.
        if not str(card.get("poster") or "").startswith("/api/"):
            card["poster"] = ""
        result.append({k: card[k] for k in ("id", "number", "title", "actors", "tags", "runtime", "marks", "poster")})
        result[-1].update(source_count=counts[iid], is_online=iid in online, watch_later=card["canonical_key"] in saved)
        if iid in previews:
            edition = previews[iid]
            result[-1]["preview_source_id"] = edition["id"]
            # No 4K label from a cloud copy above the stills of a different 720p cut.
            result[-1]["marks"] = compute_marks(
                json.loads(edition["version_tags_json"] or "[]"), has_external_sub=bool(edition["has_external_sub"]),
            )
    return result


def build_personal_updates_router():
    router = APIRouter(prefix="/api/v1/discovery", tags=["Discovery"])

    @router.get("/from-still/{item_id}/{still_index}")
    def from_still(item_id: Annotated[int, Path(gt=0, le=2**53 - 1)], still_index: Annotated[int, Path(ge=0)],
                   user: AuthPrincipal = Depends(_private_view), ctx: AppContext = Depends(get_ctx)):
        from server.domains.still_exploration import from_still as related
        return related(ctx, resolve_allowed_library_keys(ctx, user), item_id, still_index)

    @router.get("/updates")
    def changes(period: Literal["unread", "today"] = "unread", offset_min: int = Query(0, ge=-840, le=840),
                before: int = Query(0, ge=0, le=2**53 - 1), user: AuthPrincipal = Depends(_private_view),
                ctx: AppContext = Depends(get_ctx)):
        return updates(ctx, user.user_id, period=period, offset_min=offset_min, before=before)

    @router.post("/updates/seen")
    def confirm(body: Confirmation, user: AuthPrincipal = Depends(_private_view), ctx: AppContext = Depends(get_ctx)):
        return {"confirmed": record_seen(ctx.db, user.user_id, body.ids)}

    @router.post("/updates/{event_id}/want")
    def want(event_id: Annotated[int, Path(gt=0, le=2**53 - 1)], user: AuthPrincipal = Depends(_private_view), ctx: AppContext = Depends(get_ctx)):
        if not request_from_update(ctx, user.user_id, event_id):
            raise HTTPException(409, "这条动态已经变化，请刷新查看当前片源与关注状态。")
        return {"state": "wanted"}

    @router.post("/tonight")
    def tonight(body: Selection, user: AuthPrincipal = Depends(_private_view), ctx: AppContext = Depends(get_ctx)):
        return {"items": selected_cards(ctx, user, body.ids)}

    @router.post("/samples/{item_id}")
    def samples(item_id: Annotated[int, Path(gt=0, le=2**53 - 1)], body: SampleRequest,
                user: AuthPrincipal = Depends(_private_view), ctx: AppContext = Depends(get_ctx)):
        return ctx.local_samples.sample(user.user_id, item_id, body.source_id, body.verify, inline=body.inline)

    @router.get("/samples/{item_id}/{source_id}/{revision}/{second}.jpg")
    def frame(item_id: Annotated[int, Path(gt=0, le=2**53 - 1)],
              source_id: Annotated[int, Path(gt=0, le=2**53 - 1)],
              revision: Annotated[str, Path(pattern=r"^[a-f0-9]{24}$")], second: Annotated[int, Path(ge=0)],
              v: int = Query(0), user: AuthPrincipal = Depends(_private_view), ctx: AppContext = Depends(get_ctx)):
        image = ctx.local_samples.image(user.user_id, item_id, source_id, revision, second) if v == SAMPLE_VERSION else None
        headers = {"Cache-Control": "private, no-store"}
        if not image:
            raise HTTPException(404, "取样已过期或片源已变化，请重新取样。", headers=headers)
        return Response(image, media_type="image/jpeg", headers=headers)

    return router
