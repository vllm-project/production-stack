from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from vllm_router.services.request_service import request as request_service


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "prefill_url, host",
    [
        ("http://prefill.svc:8000", "prefill.svc"),
        ("http://172.16.0.5:8000", "172.16.0.5"),
        ("http://[2001:db8::5]:8000", "2001:db8::5"),
    ],
)
async def test_decode_receives_prefill_host_without_port_or_brackets(prefill_url, host):
    request = MagicMock(headers={})
    request.json = AsyncMock(return_value={"model": "m", "prompt": "hello"})
    router = request.app.state.router
    router._find_endpoints.return_value = ([], [])
    router.select_prefill_endpoint.return_value.url = prefill_url
    router.select_decode_endpoint.return_value.url = "http://decoder:8000"

    prefill = MagicMock()
    prefill.__aenter__.return_value.status = 200
    prefill.__aenter__.return_value.json = AsyncMock(
        return_value={"kv_transfer_params": {"remote_port": 9851}}
    )
    decode = AsyncMock()
    decode.return_value.status = 200
    decode.return_value.read.return_value = b"{}"
    client = request.app.state.aiohttp_client_wrapper.return_value
    client.post.side_effect = [prefill, decode()]

    with patch.object(request_service, "get_service_discovery"):
        response = await request_service.route_orchestrated_disaggregated_request(
            request, "/v1/completions", None
        )

    assert response.status_code == 200
    assert client.post.call_args_list[0].args[0] == f"{prefill_url}/v1/completions"
    assert client.post.call_args.kwargs["json"]["kv_transfer_params"] == {
        "remote_host": host,
        "remote_port": 9851,
    }
