from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from vllm_router.routers import main_router as main_router_module
from vllm_router.routers.routing_logic import DisaggregatedPrefillOrchestratedRouter
from vllm_router.service_discovery import EndpointInfo
from vllm_router.services.request_service import request as request_service
from vllm_router.utils import SingletonABCMeta


@pytest.mark.asyncio
@pytest.mark.parametrize("has_endpoints", [True, False])
@pytest.mark.parametrize(
    "path", ["/v1/completions", "/v1/chat/completions", "/v1/embeddings"]
)
@pytest.mark.parametrize(
    "payload,detail",
    [
        (b"[]", "JSON object"),
        (b'"hello"', "JSON object"),
        (b"null", "JSON object"),
        (b"42", "JSON object"),
        (b"true", "JSON object"),
        (b"{", "valid JSON"),
        (b'{"x":"\xff"}', "valid JSON"),
        (b"", "valid JSON"),
    ],
)
async def test_orchestrated_rejects_invalid_json_before_dispatch(
    monkeypatch, has_endpoints, path, payload, detail
):
    cls = DisaggregatedPrefillOrchestratedRouter
    old = SingletonABCMeta._instances.pop(cls, None)
    router = cls(["prefill"], ["decode"])
    calls = []

    def discover():
        calls.append("discovery")
        if not has_endpoints:
            return []
        return [
            EndpointInfo("http://127.0.0.1:1", ["model"], "P", 0.0, "prefill", False),
            EndpointInfo("http://127.0.0.1:2", ["model"], "D", 0.0, "decode", False),
        ]

    def backend():
        calls.append("backend")
        raise AssertionError("invalid request must not reach a backend")

    monkeypatch.setattr(
        request_service,
        "get_service_discovery",
        lambda: SimpleNamespace(get_endpoint_info=discover),
    )
    monkeypatch.setattr(main_router_module, "semantic_cache_available", False)
    app = FastAPI()
    app.include_router(main_router_module.main_router)
    app.state.router = router
    app.state.aiohttp_client_wrapper = backend
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
            base_url="http://router",
        ) as client:
            response = await client.post(
                path,
                content=payload,
                headers={
                    "content-type": "application/json",
                    "X-Request-Id": "invalid-json",
                },
            )
        assert response.status_code == 400
        expected = "a JSON object" if detail == "JSON object" else "valid JSON"
        assert response.json() == {
            "error": f"Invalid request: request body must be {expected}."
        }
        assert response.headers["X-Request-Id"] == "invalid-json"
        assert calls == []
        assert router.prefill_idx == router.decode_idx == 0
    finally:
        SingletonABCMeta._instances.pop(cls, None)
        if old is not None:
            SingletonABCMeta._instances[cls] = old
