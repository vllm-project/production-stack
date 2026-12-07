import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from fastapi import BackgroundTasks

from vllm_router.services.request_service.request import (
    route_disaggregated_prefill_request,
)


@pytest.mark.parametrize("status", [429, 503, 200, 201])
async def test_decode_response_metadata(status):
    """Prefill succeeds, then the decoder determines the HTTP response."""
    streaming = status == 200
    content_type = "text/event-stream" if streaming else "application/json"
    body = b"data: [DONE]\n\n" if streaming else b'{"result": 1}'

    send_body = asyncio.Event()

    async def backend(request):
        payload = await request.json()
        if payload["max_tokens"] == 1:
            return web.json_response({})
        if streaming:
            response = web.StreamResponse(headers={"Content-Type": content_type})
            await response.prepare(request)
            await send_body.wait()
            await response.write(body)
            return response
        return web.Response(
            status=status,
            body=body,
            content_type=content_type,
            headers={"Retry-After": "5"} if status == 429 else {},
        )

    app = web.Application()
    endpoint = "/v1/completions"
    app.router.add_post(endpoint, backend)
    async with (
        TestServer(app) as server,
        aiohttp.ClientSession(base_url=server.make_url("/")) as client,
    ):
        state = SimpleNamespace(prefill_client=client, decode_client=client)
        request = SimpleNamespace(
            app=SimpleNamespace(state=state),
            headers={"X-Request-Id": "test-id"},
            json=AsyncMock(return_value={"max_tokens": 16, "stream": streaming}),
        )
        # Headers must be returned even if the first token is still pending.
        try:
            async with asyncio.timeout(5):
                response = await route_disaggregated_prefill_request(
                    request, endpoint, BackgroundTasks()
                )
        finally:
            send_body.set()
        assert response.headers["X-Request-Id"] == "test-id"
        assert response.status_code == status
        if status >= 400:
            error = json.loads(response.body)["error"]
            assert error["type"] == "decoder_error"
            assert error["code"] == status
            if status == 429:
                assert response.headers["Retry-After"] == "5"
        else:
            assert response.headers["Content-Type"] == content_type
            assert b"".join([chunk async for chunk in response.body_iterator]) == body
