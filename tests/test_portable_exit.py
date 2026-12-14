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
