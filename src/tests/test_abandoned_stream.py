import asyncio
import json
import time
from types import SimpleNamespace

import aiohttp
import pytest
from aiohttp import web
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.sdk.trace.sampling import ALWAYS_ON
from prometheus_client import REGISTRY
from starlette.requests import ClientDisconnect, Request

from vllm_router.experimental.otel import tracing as tracing_module
from vllm_router.routers.routing_logic import RoundRobinRouter
from vllm_router.service_discovery import EndpointInfo
from vllm_router.services.request_service import request as request_service
from vllm_router.stats.request_stats import RequestStatsMonitor, SingletonMeta
from vllm_router.utils import SingletonABCMeta


@pytest.fixture
async def router_and_backend(monkeypatch):
    old_router = SingletonABCMeta._instances.pop(RoundRobinRouter, None)
    old_monitor = SingletonMeta._instances.pop(RequestStatsMonitor, None)
    monitor = RequestStatsMonitor(sliding_window_size=10)
    router = RoundRobinRouter()
    router.max_instance_failover_reroute_attempts = 0
    allow_end = asyncio.Event()

    async def generate(req):
        body = await req.json()
        if body.get("fail"):
            return web.json_response({"error": "backend error"}, status=500)
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(req)
        await response.write(b"data: one\n\n")
        # Hold the response open until the test has observed disconnect handling.
        await allow_end.wait()
        try:
            await response.write(b"data: [DONE]\n\n")
            await response.write_eof()
        except (ConnectionError, RuntimeError):
            pass
        return response

    app = web.Application()
    app.router.add_post("/v1/chat/completions", generate)
    runner = web.AppRunner(app)
    await runner.setup()
    try:
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        url = f"http://127.0.0.1:{runner.addresses[0][1]}"
        endpoint = EndpointInfo(url, ["model"], "backend", 0.0, "label", False)
        monkeypatch.setattr(
            request_service,
            "get_service_discovery",
            lambda: SimpleNamespace(get_endpoint_info=lambda: [endpoint]),
        )
        monkeypatch.setattr(
            request_service, "is_request_rewriter_initialized", lambda: False
        )
        async with aiohttp.ClientSession() as backend:
            state = SimpleNamespace(
                router=router,
                engine_stats_scraper=SimpleNamespace(get_engine_stats=lambda: {}),
                request_stats_monitor=monitor,
                otel_enabled=False,
                semantic_cache_available=False,
                aiohttp_client_wrapper=lambda: backend,
            )
            yield state, url, monitor, allow_end
    finally:
        allow_end.set()
        await runner.cleanup()
        SingletonABCMeta._instances.pop(RoundRobinRouter, None)
        SingletonMeta._instances.pop(RequestStatsMonitor, None)
        if old_router is not None:
            SingletonABCMeta._instances[RoundRobinRouter] = old_router
        if old_monitor is not None:
            SingletonMeta._instances[RequestStatsMonitor] = old_monitor


def latency_count(url, status):
    return (
        REGISTRY.get_sample_value(
            "vllm:request_latency_seconds_count",
            {"server": url, "model": "model", "status": status},
        )
        or 0
    )


def new_request(state, spec="2.4", **fields):
    body = json.dumps({"model": "model", "stream": True, **fields}).encode()
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": spec},
        "method": "POST",
        "path": "/v1/chat/completions",
        "headers": [(b"content-type", b"application/json")],
        "query_string": b"",
        "client": ("127.0.0.1", 12345),
        "server": ("router", 80),
        "scheme": "http",
        "app": SimpleNamespace(state=state),
    }

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    return Request(scope, receive), body


def assert_request_released(monitor, url):
    stats = monitor.get_request_stats(time.time())[url]
    assert stats.in_prefill_requests == 0
    assert stats.in_decoding_requests == 0
    assert not monitor.request_start_time
    assert not monitor.first_token_time
    assert monitor.finished_requests[url] == 1


@pytest.mark.asyncio
async def test_direct_generator_close_reports_aborted(router_and_backend):
    state, url, monitor, allow_end = router_and_backend
    request, body = new_request(state)
    before = {s: latency_count(url, s) for s in ("success", "aborted")}
    stream = request_service.process_request(
        request, body, url, "id", "/v1/chat/completions", None
    )
    try:
        await anext(stream)
        await anext(stream)
    finally:
        await stream.aclose()
        allow_end.set()
    assert_request_released(monitor, url)
    assert latency_count(url, "success") == before["success"]
    assert latency_count(url, "aborted") == before["aborted"] + 1


@pytest.mark.asyncio
async def test_direct_generator_cancellation_reports_aborted(router_and_backend):
    state, url, monitor, allow_end = router_and_backend
    request, body = new_request(state)
    before = {s: latency_count(url, s) for s in ("success", "aborted")}
    stream = request_service.process_request(
        request, body, url, "id", "/v1/chat/completions", None
    )
    try:
        await anext(stream)  # response headers
        await anext(stream)  # first chunk; backend waits for allow_end
        waiting = asyncio.create_task(anext(stream))
        await asyncio.sleep(0)  # enter the upstream read
        waiting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiting
    finally:
        allow_end.set()
        await stream.aclose()
    assert_request_released(monitor, url)
    assert latency_count(url, "success") == before["success"]
    assert latency_count(url, "aborted") == before["aborted"] + 1


@pytest.mark.asyncio
@pytest.mark.parametrize("fail_at", ["header", "body"])
async def test_asgi_send_disconnect_releases_backend_before_return(
    router_and_backend, fail_at
):
    state, url, monitor, allow_end = router_and_backend
    request, body = new_request(state)
    before = {s: latency_count(url, s) for s in ("success", "aborted")}
    response = await request_service.route_general_request(
        request, "/v1/chat/completions", None
    )

    async def send(message):
        fail = "http.response.start" if fail_at == "header" else "http.response.body"
        if message["type"] == fail:
            raise OSError("client closed connection")

    try:
        with pytest.raises(ClientDisconnect):
            await response(request.scope, request.receive, send)
        assert_request_released(monitor, url)
        assert latency_count(url, "success") == before["success"]
        assert latency_count(url, "aborted") == before["aborted"] + 1
    finally:
        allow_end.set()
        await response.body_iterator.aclose()


@pytest.mark.asyncio
async def test_asgi_old_disconnect_during_send_releases_backend(router_and_backend):
    state, url, monitor, allow_end = router_and_backend
    request, body = new_request(state, spec="2.3")
    before = {s: latency_count(url, s) for s in ("success", "aborted")}
    response = await request_service.route_general_request(
        request, "/v1/chat/completions", None
    )
    sending_body = asyncio.Event()

    async def send(message):
        if message["type"] == "http.response.body":
            sending_body.set()
            await asyncio.Event().wait()

    async def receive():
        await sending_body.wait()
        return {"type": "http.disconnect"}

    try:
        await asyncio.wait_for(response(request.scope, receive, send), timeout=2)
        assert_request_released(monitor, url)
        assert latency_count(url, "success") == before["success"]
        assert latency_count(url, "aborted") == before["aborted"] + 1
    finally:
        allow_end.set()
        await response.body_iterator.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("fail", [False, True])
async def test_fully_sent_response_keeps_latency_status(router_and_backend, fail):
    state, url, monitor, allow_end = router_and_backend
    request, body = new_request(state, fail=fail)
    status = "error" if fail else "success"
    before = {s: latency_count(url, s) for s in ("success", "error", "aborted")}
    allow_end.set()
    response = await request_service.route_general_request(
        request, "/v1/chat/completions", None
    )
    sent = []

    async def send(message):
        sent.append(message)

    await response(request.scope, request.receive, send)
    assert sent[0]["status"] == (500 if fail else 200)
    assert sent[-1]["more_body"] is False
    assert_request_released(monitor, url)
    for key in before:
        assert latency_count(url, key) == before[key] + (key == status)


@pytest.mark.asyncio
@pytest.mark.parametrize("fail_send", [True, False])
async def test_cleanup_failure_preserves_original_response_outcome(
    router_and_backend, monkeypatch, fail_send
):
    state, url, monitor, allow_end = router_and_backend
    request, body = new_request(state)
    original = request_service.process_request
    close_calls = []

    class FailingClose:
        def __init__(self, stream):
            self.stream = stream

        def __aiter__(self):
            return self

        async def __anext__(self):
            return await anext(self.stream)

        async def aclose(self):
            close_calls.append(True)
            await self.stream.aclose()
            raise RuntimeError("injected upstream cleanup failure")

    monkeypatch.setattr(
        request_service,
        "process_request",
        lambda *args, **kwargs: FailingClose(original(*args, **kwargs)),
    )
    before_success = latency_count(url, "success")
    before_aborted = latency_count(url, "aborted")
    allow_end.set()
    response = await request_service.route_general_request(
        request, "/v1/chat/completions", None
    )

    async def send(message):
        if fail_send and message["type"] == "http.response.start":
            raise OSError("original downstream failure")

    try:
        if fail_send:
            # Starlette converts a transport OSError to ClientDisconnect.
            # An additional backend cleanup failure must not replace it.
            with pytest.raises(ClientDisconnect):
                await response(request.scope, request.receive, send)
        else:
            with pytest.raises(RuntimeError, match="injected upstream cleanup failure"):
                await response(request.scope, request.receive, send)
        assert close_calls == [True]
        assert_request_released(monitor, url)
        assert latency_count(url, "success") == before_success + (not fail_send)
        assert latency_count(url, "aborted") == before_aborted + fail_send
    finally:
        await response.body_iterator.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("disconnect", ["header", "body", "none"])
async def test_response_finishes_both_tracing_spans_once(
    router_and_backend, monkeypatch, disconnect
):
    state, url, monitor, allow_end = router_and_backend
    exporter = InMemorySpanExporter()
    provider = TracerProvider(sampler=ALWAYS_ON)
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(tracing_module, "_tracer", provider.get_tracer("router-test"))
    state.otel_enabled = True
    request, body = new_request(state)
    if disconnect == "none":
        allow_end.set()
    try:
        response = await request_service.route_general_request(
            request, "/v1/chat/completions", None
        )

        async def send(message):
            stage = {"header": "http.response.start", "body": "http.response.body"}.get(
                disconnect
            )
            if message["type"] == stage:
                raise OSError("client disconnected")

        try:
            if disconnect == "none":
                await response(request.scope, request.receive, send)
            else:
                with pytest.raises(ClientDisconnect):
                    await response(request.scope, request.receive, send)
            spans = {span.name: span for span in exporter.get_finished_spans()}
            assert len(exporter.get_finished_spans()) == len(spans) == 2
            assert set(spans) == {"process_request", "router /v1/chat/completions"}
            parent = spans["router /v1/chat/completions"]
            child = spans["process_request"]
            assert child.parent.span_id == parent.context.span_id
            if disconnect == "none":
                assert parent.attributes["http.status_code"] == 200
            else:
                assert parent.attributes.get("http.status_code") is None
            assert child.attributes["http.status_code"] == 200
            assert_request_released(monitor, url)
        finally:
            allow_end.set()
            await response.body_iterator.aclose()
    finally:
        provider.shutdown()
