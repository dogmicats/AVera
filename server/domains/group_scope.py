"""Resolve a requested group before aggregating account-visible data."""
import json

from server.rbac import resolve_allowed_library_keys


def resolve_group_scope(ctx, principal, group_key):
    if not group_key.strip():
        return None, None
    group, _ = ctx.smart_groups.get_group_member_ids(group_key.strip())
    if not group or (group.get("visibility_mode") == "private" and not principal.is_admin):
        return set(), set()
    result = ctx.query_builder.query_items({"group_key": group_key.strip()}, user_id=principal.user_id,
                                           card_style="membership",
                                           allowed_library_keys=resolve_allowed_library_keys(ctx, principal))
    ids = {int(i) for i in result.get("items", ())}
    with ctx.db.catalog_db() as conn:
        keys = {r[0] for r in conn.execute("SELECT canonical_key FROM catalog_items WHERE id IN "
                                           "(SELECT value FROM json_each(?))", (json.dumps(list(ids)),))}
    return ids, keys
