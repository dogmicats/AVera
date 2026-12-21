"""The tray must not keep the portable folder locked after playback stops."""
import asyncio
from types import SimpleNamespace

from deploy.windows.launcher import local_server


def test_socket_drain_has_a_bound_and_lifespan_shutdown_is_still_awaited():
    async def run():
        events = []

        class IdleSocket:
            def close(self):
                events.append("closed")

            async def wait_closed(self):
                events.append("drain")
                await asyncio.Event().wait()

        async def shutdown():
            await asyncio.sleep(0)
            events.append("app_stopped")

        server = local_server(object(), SimpleNamespace(host="127.0.0.1", port=8780))
        assert 0 < server.config.timeout_graceful_shutdown <= 10
        # Model an OS transport which never notifies the waiter. Only compress
        # the timer in this test. Exercise the version of uvicorn being shipped.
        server.config.timeout_graceful_shutdown = 0.2
        server.servers = [IdleSocket()]
        server.lifespan = SimpleNamespace(shutdown=shutdown)
        await asyncio.wait_for(server.shutdown(), timeout=2)
        assert events == ["closed", "drain", "app_stopped"]
        assert not server.force_exit

    asyncio.run(run())


def test_quitting_during_subtitle_lookup_stops_at_the_source_and_resumes(tmp_path, monkeypatch):
    import threading
    from server.app import create_app
    from server.config import AveraSettings
    from server.providers.base import upsert_catalog_item, upsert_catalog_source

    ctx = create_app(AveraSettings(
        db_dir=tmp_path / "db", assets_dir=tmp_path / "assets", plugins_dir=tmp_path / "plugins",
        discovery_enabled=False, sandbox_mode=True,
    )).state.ctx
    with ctx.db.catalog_db() as conn:
        for name in ("TEST-991", "TEST-992"):
            # An undecided, metadata-only item is intentionally excluded from background work.
            item = upsert_catalog_item(conn, canonical_key=name, number=name, title=name)
            upsert_catalog_source(conn, item_id=item, provider="local", library_key="test",
                                  file_path=str(tmp_path / (name + ".mp4")))
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE caretaker_jobs SET enabled=(job_id='subtitle_backfill'),schedule_mode='auto'")
    stop = threading.Event()
    calls = []

    def provider(name):
        def search(q):
            calls.append((name, q))
            if len(calls) == 1:
                stop.set()
            return []
        return SimpleNamespace(provider_id=name, enabled_by_default=True, search=search)

    monkeypatch.setattr(ctx.subtitles.providers, "all", lambda: [provider("one"), provider("two")])
    monkeypatch.setattr(ctx.subtitles, "extract_embedded_soft_sub", lambda ck: {})
    monkeypatch.setattr(ctx.subtitles, "discover_subtitles", lambda *a, **kw: [])
    assert ctx.caretaker.run_due_scheduled_jobs(stop_event=stop) == []
    assert calls == [("one", "TEST-991")]
    assert ctx.caretaker._get_job_cursor("subtitle_backfill") == 0
    with ctx.db.user_db() as conn:
        assert "TEST-991" not in ctx.subtitles._subtitle_cooldown_map(conn)
    stop.clear()
    result = ctx.caretaker.run_due_scheduled_jobs(stop_event=stop)
    assert result[0]["job_id"] == "subtitle_backfill" and result[0]["ok"]
    assert calls[1:] == [(p, ck) for ck in ("TEST-991", "TEST-992") for p in ("one", "two")]
    assert ctx.caretaker._get_job_cursor("subtitle_backfill") == 2
