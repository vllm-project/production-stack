import asyncio
import threading
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import FastAPI

import vllm_router.app as router_app


@pytest.mark.asyncio
@pytest.mark.parametrize("reloading", [False, True])
async def test_shutdown_drains_discovery_updates(monkeypatch, reloading):
    app = FastAPI()
    app.state.aiohttp_client_wrapper = Mock(stop=AsyncMock())
    app.state.otel_enabled = False
    loop = asyncio.get_running_loop()
    initial = Mock(spec=["close"])
    replacement = Mock(spec=["close"])
    current = Mock(return_value=initial)

    def close_with_pending_update():
        # The pod watcher waits for initialize_client_sessions on this loop
        # before it can exit. Bound the wait so a regression fails instead of hanging.
        done = threading.Event()
        loop.call_soon_threadsafe(done.set)
        assert done.wait(timeout=2)

    def finish_reload():
        # reconfigure_service_discovery closes the old instance before
        # publishing its replacement.
        initial.close()
        current.return_value = replacement

    initial.close.side_effect = close_with_pending_update
    watcher = Mock() if reloading else None
    if watcher is not None:
        watcher.close.side_effect = finish_reload
    monkeypatch.setattr(router_app, "get_dynamic_config_watcher", lambda: watcher)
    monkeypatch.setattr(router_app, "get_service_discovery", current)
    monkeypatch.setattr(router_app, "get_engine_stats_scraper", Mock())
    monkeypatch.setattr(router_app, "cleanup_routing_logic", Mock())

    async with router_app.lifespan(app):
        pass

    initial.close.assert_called_once_with()
    if reloading:
        replacement.close.assert_called_once_with()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["scraper", "watcher", "discovery"])
async def test_shutdown_continues_after_close_error(monkeypatch, caplog, failure):
    monkeypatch.setattr(router_app.logger, "propagate", True)  # caplog on pytest 8
    app = FastAPI()
    app.state.aiohttp_client_wrapper = Mock(stop=AsyncMock())
    app.state.otel_enabled = False
    registry = AsyncMock()
    app.state.external_provider_registry = registry
    components = {
        name: Mock(spec=["close"]) for name in ("scraper", "watcher", "discovery")
    }
    components[failure].close.side_effect = RuntimeError(failure)
    cleanup = Mock(side_effect=RuntimeError("later failure"))
    monkeypatch.setattr(
        router_app, "get_engine_stats_scraper", lambda: components["scraper"]
    )
    monkeypatch.setattr(
        router_app, "get_dynamic_config_watcher", lambda: components["watcher"]
    )
    monkeypatch.setattr(
        router_app, "get_service_discovery", lambda: components["discovery"]
    )
    monkeypatch.setattr(router_app, "cleanup_routing_logic", cleanup)

    with pytest.raises(RuntimeError, match=failure):
        async with router_app.lifespan(app):
            pass

    for component in components.values():
        component.close.assert_called_once_with()
    cleanup.assert_called_once_with()
    registry.close.assert_awaited_once_with()
    assert "later failure" in caplog.text
