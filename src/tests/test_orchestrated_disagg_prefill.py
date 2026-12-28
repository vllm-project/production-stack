from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from vllm_router.routers.routing_logic import DisaggregatedPrefillOrchestratedRouter
from vllm_router.services.request_service.request import (
    route_orchestrated_disaggregated_request,
)
from vllm_router.utils import SingletonABCMeta

PREFILL_URL = "http://10.0.0.1:8000"
DECODE_URL = "http://10.0.0.2:8000"

# kv_transfer_params a NIXL prefiller returns for the first prompt of a request.
PREFILL_KV_PARAMS = {
    "do_remote_prefill": True,
    "do_remote_decode": False,
    "remote_block_ids": [1, 2],
    "remote_engine_id": "prefill-engine",
    "remote_request_id": "cmpl-req-1-0",
    "remote_host": "localhost",
    "remote_port": 5600,
}


class EndpointInfo:
    def __init__(self, url, model_label):
        self.url = url
        self.model_label = model_label


@pytest.fixture(autouse=True)
def cleanup_singletons():
    yield
    for cls in list(SingletonABCMeta._instances.keys()):
        del SingletonABCMeta._instances[cls]


def _build_client():
    prefill_resp = MagicMock()
    prefill_resp.status = 200
    prefill_resp.json = AsyncMock(
        return_value={"choices": [], "kv_transfer_params": dict(PREFILL_KV_PARAMS)}
    )
    prefill_ctx = MagicMock()
    prefill_ctx.__aenter__ = AsyncMock(return_value=prefill_resp)
    prefill_ctx.__aexit__ = AsyncMock(return_value=False)

    decode_resp = MagicMock()
    decode_resp.status = 200
    decode_resp.read = AsyncMock(return_value=b'{"choices": []}')

    async def decode_post():
        return decode_resp

    def post(url, **kwargs):
        if url.startswith(PREFILL_URL):
            return prefill_ctx
        return decode_post()

    client = MagicMock()
    client.post = MagicMock(side_effect=post)
    return client


async def _route(body):
    request = MagicMock()
    request.headers = {"X-Request-Id": "req-1"}
    request.json = AsyncMock(return_value=body)
    request.app.state.router = DisaggregatedPrefillOrchestratedRouter(
        ["prefill"], ["decode"]
    )
    client = _build_client()
    request.app.state.aiohttp_client_wrapper = MagicMock(return_value=client)

    service_discovery = MagicMock()
    service_discovery.get_endpoint_info.return_value = [
        EndpointInfo(PREFILL_URL, "prefill"),
        EndpointInfo(DECODE_URL, "decode"),
    ]
    with patch(
        "vllm_router.services.request_service.request.get_service_discovery",
        return_value=service_discovery,
    ):
        response = await route_orchestrated_disaggregated_request(
            request, "/v1/completions", MagicMock()
        )

    calls = {call.args[0]: call.kwargs["json"] for call in client.post.call_args_list}
    return response, calls


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "prompt_fields",
    [
        {"prompt": ["first prompt", "second prompt"]},
        {"prompt": [[1, 2, 3], [4, 5]]},
        {"prompt": "first prompt", "prompt_embeds": "ZW1iZWRz"},
    ],
)
async def test_multiple_prompts_skip_prefill(prompt_fields):
    # The prefill response carries the first prompt's kv_transfer_params only;
    # forwarding them would make the decoder load that KV for every prompt.
    body = {"model": "m", "max_tokens": 8, **prompt_fields}

    response, calls = await _route(body)

    assert response.status_code == 200
    assert f"{PREFILL_URL}/v1/completions" not in calls
    decode_body = calls[f"{DECODE_URL}/v1/completions"]
    assert decode_body == body
    assert "kv_transfer_params" not in decode_body


@pytest.mark.asyncio
@pytest.mark.parametrize("prompt", ["one prompt", [1, 2, 3], ["one prompt"]])
async def test_single_prompt_forwards_prefill_kv_params(prompt):
    body = {"model": "m", "max_tokens": 8, "prompt": prompt}

    response, calls = await _route(body)

    assert response.status_code == 200
    prefill_body = calls[f"{PREFILL_URL}/v1/completions"]
    assert prefill_body["max_tokens"] == 1
    assert prefill_body["kv_transfer_params"]["do_remote_decode"] is True
    decode_body = calls[f"{DECODE_URL}/v1/completions"]
    assert decode_body["kv_transfer_params"] == {
        **PREFILL_KV_PARAMS,
        "remote_host": "10.0.0.1",
    }
