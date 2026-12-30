from types import SimpleNamespace
from typing import Annotated

import aiohttp
import httpx
import pytest
from aiohttp import web
from fastapi import FastAPI, Request
from pydantic import BaseModel, Field, ValidationError

from vllm_router.routers.routing_logic import DisaggregatedPrefillOrchestratedRouter
from vllm_router.service_discovery import EndpointInfo
from vllm_router.services.request_service import request as request_service
from vllm_router.utils import SingletonABCMeta


# The vLLM 0.32.0 CompletionRequest prompt field union (and prompt_embeds)
# is mirrored here to verify router dispatch and error-status propagation
# without importing the GPU-serving package.
class _CompletionInputs(BaseModel):
    prompt: (
        list[Annotated[int, Field(ge=0)]]
        | list[list[Annotated[int, Field(ge=0)]]]
        | str
        | list[str]
        | None
    ) = None
    prompt_embeds: bytes | list[bytes] | None = None


@pytest.fixture
def isolated_router():
    router_cls = DisaggregatedPrefillOrchestratedRouter
    previous = SingletonABCMeta._instances.pop(router_cls, None)
    try:
        yield router_cls(["prefill"], ["decode"])
    finally:
        SingletonABCMeta._instances.pop(router_cls, None)
        if previous is not None:
            SingletonABCMeta._instances[router_cls] = previous


@pytest.fixture
async def serving_router(isolated_router, monkeypatch):
    calls = {"prefill": [], "decode": [], "prefill_ports": []}
    endpoints = []
    runners = []

    async def backend(role):
        async def complete(req):
            body = await req.json()
            calls[role].append((body, req.headers["X-Request-Id"]))
            if req.path == "/v1/completions":
                try:
                    _CompletionInputs.model_validate(body)
                except ValidationError:
                    return web.json_response(
                        {"error": "invalid completion inputs"}, status=400
                    )
            if role == "prefill":
                calls["prefill_ports"].append(req.url.port)
                return web.json_response(
                    {
                        "kv_transfer_params": {
                            "remote_block_ids": [0],
                            "do_remote_prefill": True,
                        }
                    }
                )
            if body.get("stream"):
                return web.Response(
                    body=b'data: {"choices": []}\n\ndata: [DONE]\n\n',
                    content_type="text/event-stream",
                )
            return web.json_response({"choices": []})

        app = web.Application()
        app.router.add_post("/v1/completions", complete)
        app.router.add_post("/v1/chat/completions", complete)
        runner = web.AppRunner(app)
        await runner.setup()
        runners.append(runner)
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = runner.addresses[0][1]
        return EndpointInfo(
            f"http://127.0.0.1:{port}", ["model"], role, 0.0, role, False
        )

    try:
        endpoints.extend(
            [
                await backend("prefill"),
                await backend("prefill"),
                await backend("decode"),
            ]
        )
        monkeypatch.setattr(
            request_service,
            "get_service_discovery",
            lambda: SimpleNamespace(get_endpoint_info=lambda: endpoints),
        )
        async with aiohttp.ClientSession() as backend_client:
            app = FastAPI()
            app.state.router = isolated_router
            app.state.aiohttp_client_wrapper = lambda: backend_client

            @app.post("/v1/{route:path}")
            async def inference(request: Request, route: str):
                return await request_service.route_general_request(
                    request, "/v1/" + route, None
                )

            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://router",
            ) as client:
                yield client, endpoints, calls
    finally:
        for runner in reversed(runners):
            await runner.cleanup()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fields",
    [
        {"prompt": ["alpha", "beta"]},
        {"prompt": [[1, 2], [3, 4]]},
        {"prompt_embeds": ["YQ==", "Yg=="]},
        {"prompt": "alpha", "prompt_embeds": "Yg=="},
    ],
)
@pytest.mark.parametrize("stream", [False, True])
async def test_batched_completions_use_only_decode(serving_router, fields, stream):
    client, endpoints, calls = serving_router
    body = {"model": "model", "max_tokens": 8, "stream": stream, **fields}
    response = await client.post(
        "/v1/completions", json=body, headers={"X-Request-Id": "batched"}
    )
    assert response.status_code == 200
    assert calls["prefill"] == []
    assert calls["decode"] == [(body, "batched")]
    if stream:
        assert response.headers["content-type"].startswith("text/event-stream")
        assert response.text.endswith("data: [DONE]\n\n")


@pytest.mark.asyncio
async def test_batched_completions_discard_single_prompt_kv(serving_router):
    client, endpoints, calls = serving_router
    body = {
        "model": "model",
        "prompt": ["alpha", "beta"],
        "max_tokens": 8,
        "kv_transfer_params": {"remote_block_ids": [0], "do_remote_prefill": True},
    }
    response = await client.post("/v1/completions", json=body)
    assert response.status_code == 200
    assert not calls["prefill"]
    assert calls["decode"][0][0] == {
        "model": "model",
        "prompt": ["alpha", "beta"],
        "max_tokens": 8,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [False, True])
async def test_batched_completions_dont_require_prefiller(serving_router, stream):
    client, endpoints, calls = serving_router
    endpoints[:] = [e for e in endpoints if e.model_label == "decode"]
    body = {
        "model": "model",
        "prompt": ["alpha", "beta"],
        "max_tokens": 8,
        "stream": stream,
    }
    response = await client.post("/v1/completions", json=body)
    assert response.status_code == 200
    assert not calls["prefill"]
    assert calls["decode"][0][0] == body
    # The ordinary single prompt path must still require both stages.
    response = await client.post("/v1/completions", json={**body, "prompt": "alpha"})
    assert response.status_code == 503


@pytest.mark.asyncio
async def test_batched_completions_preserve_prefill_distribution(serving_router):
    client, endpoints, calls = serving_router
    body = {"model": "model", "max_tokens": 8}
    # Interleaving batch requests must not send all actual prefill calls
    # to the same backend.
    for prompt in ("alpha", ["alpha", "beta"], "beta"):
        response = await client.post("/v1/completions", json={**body, "prompt": prompt})
        assert response.status_code == 200
    assert len(calls["prefill_ports"]) == 2
    assert len(set(calls["prefill_ports"])) == 2
    assert len(calls["decode"]) == 3


@pytest.mark.asyncio
async def test_batched_completions_require_decode_endpoint(serving_router):
    client, endpoints, calls = serving_router
    endpoints[:] = [e for e in endpoints if e.model_label == "prefill"]
    response = await client.post(
        "/v1/completions",
        json={
            "model": "model",
            "prompt": ["a", "b"],
            "max_tokens": 8,
        },
    )
    assert response.status_code == 503
    assert not calls["prefill"] and not calls["decode"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fields,path",
    [
        ({"prompt": "alpha", "n": 3}, "/v1/completions"),
        ({"prompt": [1, 2, 3]}, "/v1/completions"),
        ({"prompt": ["1", 2]}, "/v1/completions"),
        ({"prompt": [], "prompt_embeds": "YQ=="}, "/v1/completions"),
        ({"prompt": ["alpha"]}, "/v1/completions"),
        ({"prompt": [[1, 2, 3]]}, "/v1/completions"),
        ({"prompt_embeds": "YQ=="}, "/v1/completions"),
        ({"messages": [{"role": "user", "content": "alpha"}]}, "/v1/chat/completions"),
        (
            {
                "messages": [{"role": "user", "content": "alpha"}],
                "prompt": ["not", "a completions input"],
            },
            "/v1/chat/completions",
        ),
    ],
)
async def test_single_prompt_keeps_prefill_handoff(serving_router, fields, path):
    client, endpoints, calls = serving_router
    body = {"model": "model", "max_tokens": 8, **fields}
    response = await client.post(path, json=body, headers={"X-Request-Id": "one"})
    assert response.status_code == 200
    [(prefill, prefill_id)] = calls["prefill"]
    [(decode, decode_id)] = calls["decode"]
    assert prefill["max_tokens"] == 1
    assert prefill["kv_transfer_params"]["do_remote_decode"] is True
    assert decode == {
        **body,
        "kv_transfer_params": {
            "remote_block_ids": [0],
            "do_remote_prefill": True,
            "remote_host": "127.0.0.1",
        },
    }
    assert prefill_id == decode_id == "one"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fields",
    [
        {"prompt": ["mixed", 1]},
        {"prompt": [[1, 2], "mixed"]},
        {"prompt": 42},
        {"prompt_embeds": ["YQ==", 42]},
        {"prompt": [[1], [-1]]},
    ],
)
async def test_backend_rejects_malformed_completion_inputs(serving_router, fields):
    client, endpoints, calls = serving_router
    response = await client.post(
        "/v1/completions",
        json={
            "model": "model",
            "max_tokens": 8,
            **fields,
        },
    )
    # Router leaves validation to the backend, regardless of the chosen path.
    assert response.status_code == 400
    assert len(calls["prefill"]) + len(calls["decode"]) == 1
