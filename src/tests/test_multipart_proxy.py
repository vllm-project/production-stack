import asyncio
import time
from contextlib import AsyncExitStack, asynccontextmanager

import httpx
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from fastapi import FastAPI

import vllm_router.service_discovery as service_discovery_module
from vllm_router.aiohttp_client import AiohttpClientWrapper
from vllm_router.routers.main_router import main_router
from vllm_router.routers.routing_logic import (
    RoutingLogic,
    cleanup_routing_logic,
    initialize_routing_logic,
)
from vllm_router.service_discovery import (
    ServiceDiscoveryType,
    initialize_service_discovery,
)
from vllm_router.stats.engine_stats import (
    EngineStatsScraper,
    initialize_engine_stats_scraper,
)
from vllm_router.stats.request_stats import (
    RequestStatsMonitor,
)
from vllm_router.stats.request_stats import SingletonMeta as RequestStatsSingletonMeta
from vllm_router.stats.request_stats import (
    get_request_stats_monitor,
    initialize_request_stats_monitor,
)
from vllm_router.utils import SingletonMeta

AUDIO_MODEL = "openai/whisper-tiny"
IMAGE_MODEL = "image-edit-model"


@asynccontextmanager
async def multipart_backend(endpoint, handler):
    app = web.Application()
    app.router.add_post(endpoint, handler)

    async def metrics(_):
        return web.Response(text="")

    app.router.add_get("/metrics", metrics)

    async with TestServer(app) as server:
        yield str(server.make_url("/")).rstrip("/")


@asynccontextmanager
async def router_client(backend_url, model=AUDIO_MODEL):
    app = FastAPI()
    app.include_router(main_router)

    async with AsyncExitStack() as stack:
        service_discovery = initialize_service_discovery(
            ServiceDiscoveryType.STATIC,
            app=app,
            urls=[backend_url],
            models=[model],
        )
        stack.callback(
            setattr, service_discovery_module, "_global_service_discovery", None
        )
        stack.callback(service_discovery.close)

        engine_stats = initialize_engine_stats_scraper(1)
        stack.callback(SingletonMeta._instances.pop, EngineStatsScraper, None)
        stack.push_async_callback(asyncio.to_thread, engine_stats.close)

        request_stats = initialize_request_stats_monitor(10)
        stack.callback(
            RequestStatsSingletonMeta._instances.pop, RequestStatsMonitor, None
        )

        router = initialize_routing_logic(
            RoutingLogic.ROUND_ROBIN,
            max_instance_failover_reroute_attempts=0,
        )
        stack.callback(cleanup_routing_logic)

        aiohttp_client = AiohttpClientWrapper()
        aiohttp_client.start()
        stack.push_async_callback(aiohttp_client.stop)

        app.state.engine_stats_scraper = engine_stats
        app.state.request_stats_monitor = request_stats
        app.state.router = router
        app.state.aiohttp_client_wrapper = aiohttp_client
        app.state.otel_enabled = False

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://router"
        ) as client:
            yield client


@pytest.mark.asyncio
async def test_cancel_before_multipart_headers_releases_inflight_request():
    received = asyncio.Event()
    release = asyncio.Event()

    async def translate(request):
        await request.read()
        received.set()
        await release.wait()
        return web.json_response({"text": "translated"})

    endpoint = "/v1/audio/translations"
    async with multipart_backend(endpoint, translate) as backend_url:
        async with router_client(backend_url) as client:
            monitor = get_request_stats_monitor()
            task = asyncio.create_task(
                client.post(
                    endpoint,
                    data={"model": AUDIO_MODEL},
                    files={"file": ("speech.wav", b"fake-audio", "audio/wav")},
                )
            )
            try:
                await asyncio.wait_for(received.wait(), timeout=5)
                pending = monitor.get_request_stats(time.time())[backend_url]
                assert pending.in_prefill_requests == 1
            finally:
                task.cancel()
                release.set()
                await asyncio.gather(task, return_exceptions=True)

            assert task.cancelled()
            stats = monitor.get_request_stats(time.time())[backend_url]
            assert stats.in_prefill_requests == 0
            assert stats.finished_requests == 1


@pytest.mark.asyncio
async def test_audio_translation_accepts_standard_multipart_request():
    received = {}

    async def translate(request):
        form = await request.post()
        upload = form["file"]
        received.update(
            model=form["model"],
            filename=upload.filename,
            content_type=upload.content_type,
            content=upload.file.read(),
        )
        return web.json_response({"text": "translated"})

    async with multipart_backend("/v1/audio/translations", translate) as backend_url:
        async with router_client(backend_url) as client:
            response = await client.post(
                "/v1/audio/translations",
                data={"model": AUDIO_MODEL},
                files={"file": ("speech.wav", b"fake-audio", "audio/wav")},
            )

    assert response.status_code == 200
    assert response.json() == {"text": "translated"}
    assert received == {
        "model": AUDIO_MODEL,
        "filename": "speech.wav",
        "content_type": "audio/wav",
        "content": b"fake-audio",
    }


@pytest.mark.asyncio
async def test_audio_translation_preserves_plain_text_response():
    received = {}

    async def translate(request):
        form = await request.post()
        received["response_format"] = form["response_format"]
        return web.Response(text="translated text", content_type="text/plain")

    async with multipart_backend("/v1/audio/translations", translate) as backend_url:
        async with router_client(backend_url) as client:
            response = await client.post(
                "/v1/audio/translations",
                data={"model": AUDIO_MODEL, "response_format": "text"},
                files={"file": ("speech.wav", b"fake-audio", "audio/wav")},
            )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert response.text == "translated text"
    assert received == {"response_format": "text"}


@pytest.mark.asyncio
async def test_audio_transcription_preserves_plain_text_response():
    received = {}

    async def transcribe(request):
        form = await request.post()
        upload = form["file"]
        received.update(
            model=form["model"],
            response_format=form["response_format"],
            # absent by default so the backend auto-detects; None documents that
            language=form.get("language"),
            filename=upload.filename,
            content_type=upload.content_type,
            content=upload.file.read(),
        )
        return web.Response(text="transcribed text", content_type="text/plain")

    async with multipart_backend("/v1/audio/transcriptions", transcribe) as backend_url:
        async with router_client(backend_url) as client:
            response = await client.post(
                "/v1/audio/transcriptions",
                data={"model": AUDIO_MODEL, "response_format": "text"},
                files={"file": ("speech.wav", b"fake-audio", "audio/wav")},
            )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert response.text == "transcribed text"
    assert received == {
        "model": AUDIO_MODEL,
        "response_format": "text",
        "language": None,
        "filename": "speech.wav",
        "content_type": "audio/wav",
        "content": b"fake-audio",
    }


@pytest.mark.asyncio
async def test_image_edit_accepts_standard_multipart_request():
    received = {}

    async def edit_image(request):
        form = await request.post()
        upload = form["image"]
        received.update(
            model=form["model"],
            prompt=form["prompt"],
            filename=upload.filename,
            content_type=upload.content_type,
            content=upload.file.read(),
        )
        return web.json_response({"data": [{"url": "https://example.test/edit.png"}]})

    async with multipart_backend("/v1/images/edits", edit_image) as backend_url:
        async with router_client(backend_url, model=IMAGE_MODEL) as client:
            response = await client.post(
                "/v1/images/edits",
                data={"model": IMAGE_MODEL, "prompt": "add a hat"},
                files={"image": ("input.png", b"fake-image", "image/png")},
            )

    assert response.status_code == 200
    assert response.json() == {"data": [{"url": "https://example.test/edit.png"}]}
    assert received == {
        "model": IMAGE_MODEL,
        "prompt": "add a hat",
        "filename": "input.png",
        "content_type": "image/png",
        "content": b"fake-image",
    }
