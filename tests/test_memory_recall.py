"""Search results must lead to a matching moment in the user's own edit."""
from test_local_samples import edition, sample
from test_personal_memory import MEM, item, play
from test_subscription_inventory import api, _catalog


def _search(c, q, **opts):
    result = c.post(f"{MEM}/search", json={"q": q}, **opts)
    assert result.is_success and "no-store" in result.headers["cache-control"]
    return result.json()["items"]


def _save(ctx, ck, name, sid, ms, text, year=2021, *, label="手记"):
    curator = ctx.search_curate
    pid = curator.create_moment_playlist(name)["id"]
    rid = curator.add_moment_item(pid, ck, ms, ms + 500, label=label, quote_text=text,
                                  file_key=f"f{sid}" if sid else "")["id"]
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE moment_playlist_items SET created_at=? WHERE id=?", (str(year), rid))
    return pid, rid


def test_older_exact_quote_beats_repeated_recent_cut_with_same_film(api, tmp_path, sample):
    c, ctx = api
    ck = "CUT-714"
    iid = _catalog(ctx, ck)
    a, _ = edition(api, tmp_path, iid, sample, "cut-one")
    b, _ = edition(api, tmp_path, iid, sample, "cut-two")
    _save(ctx, ck, "旅途", b, 3100, "雪停的那一分钟", 2019)
    one, entry = _save(ctx, ck, "火车", a, 1200, "车窗倒影", 2024)
    _save(ctx, ck, "海边", a, 1200, "另一句旁白", 2025)
    _save(ctx, ck, "清晨", a, 1200, "晨光", 2026)
    result, = _search(c, "雪停的那一分钟")
    assert result["match_kind"] == "segment" and result["moment_count"] == 4
    m, = result["moments"]
    assert m["source_id"] == b and m["ms"] == 3100 and "雪停" in m["matched_text"]
    assert play(c, iid, m)["ok"] and not play(c, iid, dict(m, source_id=a))["ok"]
    recent, = _search(c, ck)
    first, second = recent["moments"]
    assert first["source_id"] == a and first["playlist_count"] == 3
    assert second["source_id"] == b and "matched_text" not in second
    hit, = _search(c, "车窗倒影")
    row, = hit["moments"]
    assert row["playlist_count"] == 3 and row["id"] == entry and row["playlist_id"] == one
    assert len(item(c, iid)["moments"]) == 4
    ctx.search_curate.remove_moment_playlist_item(one, entry, user_id=1)
    assert not _search(c, "车窗倒影")
    assert len(item(c, iid)["moments"]) == 3 and _search(c, ck)[0]["moments"][0]["playlist_count"] == 2
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_sources SET is_online=0 WHERE id=?", (b,))
    offline, = _search(c, "雪停")
    target, = offline["moments"]
    assert target["status"] == "offline" and not target["source_id"] and target["ms"] == 3100
    assert not play(c, iid, m)["ok"]


def test_evaluation_is_work_level_even_if_a_moment_matches_too(api, tmp_path, sample):
    c, ctx = api
    ck = "CUT-735"
    iid = _catalog(ctx, ck)
    a, _ = edition(api, tmp_path, iid, sample, "cut-a")
    _save(ctx, ck, "旅行", a, 1200, "照在海边")
    note = ctx.media_exp.add_comment(ck, "晚霞洒在海边")
    ctx.media_exp.add_comment(ck, "整部作品的印象")
    work, = _search(c, "海边")
    assert work["match_kind"] == "comment" and work["match"] == "晚霞洒在海边"
    assert "照在海边" in work["moments"][0]["matched_text"]
    overall, = _search(c, "晚霞")
    assert overall["match_kind"] == "comment" and "matched_text" not in overall["moments"][0]
    ctx.media_exp.update_comment(ck, note["id"], "薄雾")
    assert not _search(c, "晚霞")
    hit, = _search(c, "海边")
    assert hit["match_kind"] == "segment" and "照在海边" in hit["match"]


def test_same_times_on_different_edits_and_unassigned_records_stay_distinct(api, tmp_path, sample):
    c, ctx = api
    ck = "CUT-777"
    iid = _catalog(ctx, ck)
    a, _ = edition(api, tmp_path, iid, sample, "cut-red")
    b, _ = edition(api, tmp_path, iid, sample, "cut-blue")
    for name, sid in (("东", a), ("西", b)):
        _save(ctx, ck, name, sid, 1100, "只是同一时点")
        _save(ctx, ck, name + "旧", None, 1100, "旧记录")
    cuts = _search(c, "同一时点")[0]["moments"]
    assert {m["source_id"] for m in cuts} == {a, b}
    assert all("playlist_count" not in m for m in cuts)
    old = _search(c, "旧记录")[0]["moments"]
    assert len(old) == 2 and all(not m["source_id"] and m["status"] == "unknown" for m in old)


def test_dont_invent_matches_across_fields_and_keep_the_original_words(api, tmp_path, sample):
    c, ctx = api
    ck = "CUT-903"
    iid = _catalog(ctx, ck)
    sid, _ = edition(api, tmp_path, iid, sample, "reel")
    _save(ctx, ck, "旧车站", sid, 1100, "又见天光", label="接下来")
    assert not _search(c, "接下来 又见") and not _search(c, "天光 旧车站")
    for term, original in (("见天", "又见天光"), ("旧车", "旧车站"), ("接下", "接下来")):
        result, = _search(c, term)
        target, = result["moments"]
        assert result["match"] == original == target["matched_text"]
        assert target["body"] == "接下来" and target["ms"] == 1100
    long_term = "木" * 120 + "临水"
    ctx.media_exp.add_annotation(ck, body="起点" * 25 + long_term + "结束" * 14, t_ms=1350, file_key=f"f{sid}")
    hit, = _search(c, long_term)
    assert hit["match_kind"] == "annotation" and long_term in hit["match"]
    assert hit["moments"][0]["ms"] == 1350 and play(c, iid, hit["moments"][0])["ok"]


def test_retired_access_neither_matches_nor_contributes_playlist_counts(api, tmp_path, sample):
    from test_source_clues import viewer
    c, ctx = api
    ck = "CUT-945"
    iid = _catalog(ctx, ck)
    a, _ = edition(api, tmp_path, iid, sample, "allowed")
    b, _ = edition(api, tmp_path, iid, sample, "blocked")
    other = viewer(c)
    with ctx.db.user_db() as conn:
        uid = conn.execute("SELECT id FROM users WHERE username='viewer'").fetchone()[0]
    path = "/api/v1/collections/moments"
    for i, sid in enumerate((a, b, b)):
        pid = c.post(path, json={"name": f"专属片单{i}"}, headers=other).json()["id"]
        res = c.post(f"{path}/{pid}/items", json=dict(canonical_key=ck, start_ms=1200, end_ms=1700,
                                                       label="暮色" if sid == a else "另一份", file_key=f"f{sid}"),
                     headers=other)
        assert res.is_success
    assert not _search(c, "另一份")
    assert _search(c, "另一份", headers=other)[0]["moments"][0]["playlist_count"] == 2
    with ctx.db.user_db() as conn:
        conn.execute("""UPDATE users SET allowed_library_ids_json='["allowed"]' WHERE id=?""", (uid,))
    assert not _search(c, "另一份", headers=other) and not _search(c, "专属片单1", headers=other)
    remaining, = _search(c, "暮色", headers=other)[0]["moments"]
    assert remaining["source_id"] == a and "playlist_count" not in remaining


def test_private_group_stays_out_of_record_search_but_keeps_the_detail(api, tmp_path, sample):
    c, ctx = api
    ck = "CUT-909"
    iid = _catalog(ctx, ck)
    sid, _ = edition(api, tmp_path, iid, sample, "reel")
    _save(ctx, ck, "日落", sid, 1200, "银杏叶落下")
    assert _search(c, "银杏")[0]["item_id"] == iid
    with ctx.db.catalog_db() as conn:
        gid = conn.execute("INSERT INTO smart_groups(group_key,name,visibility_mode,created_at,updated_at) "
                           "VALUES('private-recall','个人','private','1','1')").lastrowid
        conn.execute("INSERT INTO group_members(group_id,item_id) VALUES(?,?)", (gid, iid))
    assert not _search(c, "银杏")
    assert not _search(c, ck)
    assert c.get(MEM).json()["total"] == 0
    assert item(c, iid)["moments"][0]["source_id"] == sid
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE smart_groups SET visibility_mode='hide_home' WHERE id=?", (gid,))
    assert _search(c, "银杏")[0]["moments"][0]["source_id"] == sid
