# Copyright 2024-2025 The vLLM Production Stack Authors.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
import json

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Request,
)
from fastapi.responses import JSONResponse, Response

from vllm_router.dynamic_config import get_dynamic_config_watcher
from vllm_router.log import init_logger
from vllm_router.protocols import ModelCard, ModelList
from vllm_router.routers.routing_logic import (
    DisaggregatedPrefillOrchestratedRouter,
    DisaggregatedPrefillRouter,
)
from vllm_router.service_discovery import ServiceDiscovery, get_service_discovery
from vllm_router.services.request_service.request import (
    route_general_request,
    route_general_transcriptions,
    route_multipart_request,
    route_sleep_wakeup_request,
)
from vllm_router.stats.engine_stats import get_engine_stats_scraper
from vllm_router.version import __version__

try:
    # Semantic cache integration
    from vllm_router.experimental.semantic_cache_integration import (
        check_semantic_cache,
    )

    semantic_cache_available = True
except ImportError:
    semantic_cache_available = False

main_router = APIRouter()

logger = init_logger(__name__)


@main_router.post("/v1/chat/completions")
async def route_chat_completion(request: Request, background_tasks: BackgroundTasks):
    if semantic_cache_available:
        # Check if the request can be served from the semantic cache
        logger.debug("Received chat completion request, checking semantic cache")
        cache_response = await check_semantic_cache(request=request)

        if cache_response:
            logger.info("Serving response from semantic cache")
            return cache_response

    logger.debug("No cache hit, forwarding request to backend")
    return await route_general_request(
        request, "/v1/chat/completions", background_tasks
    )


@main_router.post("/v1/completions")
async def route_completion(request: Request, background_tasks: BackgroundTasks):
    return await route_general_request(request, "/v1/completions", background_tasks)


@main_router.post("/v1/embeddings")
async def route_embeddings(request: Request, background_tasks: BackgroundTasks):
    return await route_general_request(request, "/v1/embeddings", background_tasks)


@main_router.post("/pooling")
async def route_pooling(request: Request, background_tasks: BackgroundTasks):
    return await route_general_request(request, "/pooling", background_tasks)


@main_router.post("/tokenize")
async def route_tokenize(request: Request, background_tasks: BackgroundTasks):
    return await route_general_request(request, "/tokenize", background_tasks)


@main_router.post("/detokenize")
async def route_detokenize(request: Request, background_tasks: BackgroundTasks):
    return await route_general_request(request, "/detokenize", background_tasks)


@main_router.post("/v1/rerank")
async def route_v1_rerank(request: Request, background_tasks: BackgroundTasks):
    return await route_general_request(request, "/v1/rerank", background_tasks)


@main_router.post("/rerank")
async def route_rerank(request: Request, background_tasks: BackgroundTasks):
    return await route_general_request(request, "/rerank", background_tasks)


@main_router.post("/v1/score")
async def route_v1_score(request: Request, background_tasks: BackgroundTasks):
    return await route_general_request(request, "/v1/score", background_tasks)


@main_router.post("/score")
async def route_score(request: Request, background_tasks: BackgroundTasks):
    return await route_general_request(request, "/score", background_tasks)


@main_router.post("/v1/systemone")
async def route_v1_systemone(request: Request, background_tasks: BackgroundTasks):
    return await route_general_request(request, "/v1/systemone", background_tasks)


@main_router.post("/v1/decisions")
async def route_v1_decisions(request: Request, background_tasks: BackgroundTasks):
    return await route_general_request(request, "/v1/decisions", background_tasks)


@main_router.post("/sleep")
async def route_sleep(request: Request, background_tasks: BackgroundTasks):
    return await route_sleep_wakeup_request(request, "/sleep", background_tasks)


@main_router.post("/wake_up")
async def route_wake_up(request: Request, background_tasks: BackgroundTasks):
    return await route_sleep_wakeup_request(request, "/wake_up", background_tasks)


@main_router.get("/is_sleeping")
async def route_is_sleeping(request: Request, background_tasks: BackgroundTasks):
    return await route_sleep_wakeup_request(request, "/is_sleeping", background_tasks)


@main_router.get("/version")
async def show_version():
    ver = {"version": __version__}
    return JSONResponse(content=ver)


@main_router.get("/v1/models")
async def show_models(request: Request):
    """
    Returns a list of all models available in the stack.

    Args:
        None

    Returns:
        JSONResponse: A JSON response containing the list of models and their relationships.

    Raises:
        Exception: If there is an error in retrieving the endpoint information.
    """
    endpoints = get_service_discovery().get_endpoint_info()
    existing_models = set()
    model_cards = []

    for endpoint in endpoints:
        if not endpoint.model_info:
            continue

        for model_id, model_info in endpoint.model_info.items():
            if model_id in existing_models:
                continue

            model_card = ModelCard(**model_info.to_dict())
            model_cards.append(model_card)
            existing_models.add(model_id)

    # Append external provider models not already listed
    registry = getattr(request.app.state, "external_provider_registry", None)
    if registry is not None:
        for model_id in registry.get_all_external_model_ids():
            if model_id in existing_models:
                continue
            provider_name = registry.get_provider_name(model_id)
            model_cards.append(
                ModelCard(
                    id=model_id,
                    object="model",
                    owned_by=provider_name,
                )
            )
            existing_models.add(model_id)

    model_list = ModelList(data=model_cards)
    return JSONResponse(content=model_list.model_dump())


@main_router.get("/engines")
async def get_engine_instances():
    """
    Returns a list of all models available in the stack.

    Args:
        None

    Returns:
        JSONResponse: A JSON response containing the list of models and their relationships.

    Raises:
        Exception: If there is an error in retrieving the endpoint information.
    """
    endpoints = get_service_discovery().get_endpoint_info()
    existing_engines = set()
    engines_cards = []

    for endpoint in endpoints:
        if endpoint.Id in existing_engines:
            continue
        engine_card = {
            "engine_id": endpoint.Id,
            "serving_models": endpoint.model_names,
            "created": endpoint.added_timestamp,
        }

        engines_cards.append(engine_card)
        existing_engines.add(endpoint.Id)

    return JSONResponse(content=engines_cards)


def _component_failure(discovery: ServiceDiscovery) -> JSONResponse | None:
    if not discovery.get_health():
        return JSONResponse(
            content={"status": "Service discovery module is down."}, status_code=503
        )
    if not get_engine_stats_scraper().get_health():
        return JSONResponse(
            content={"status": "Engine stats scraper is down."}, status_code=503
        )
    return None


@main_router.get("/ready")
async def ready(request: Request) -> Response:
    """Check current routing eligibility without sending traffic or selecting a worker."""
    discovery = get_service_discovery()
    failure = _component_failure(discovery)
    if failure is not None:
        return failure

    endpoints = [
        ep for ep in discovery.get_endpoint_info() if ep.model_names and not ep.sleep
    ]
    router = getattr(request.app.state, "router", None)
    # Disaggregated routing runs before external provider lookup and needs both roles.
    if router is None:
        routable = False
    elif isinstance(
        router, (DisaggregatedPrefillRouter, DisaggregatedPrefillOrchestratedRouter)
    ):
        labels = {ep.model_label for ep in endpoints}
        routable = not labels.isdisjoint(
            router.prefill_model_labels or []
        ) and not labels.isdisjoint(router.decode_model_labels or [])
    else:
        registry = getattr(request.app.state, "external_provider_registry", None)
        routable = bool(endpoints) or (
            registry is not None and bool(registry.get_all_external_model_ids())
        )

    if not routable:
        return JSONResponse(
            content={"status": "No routable backends."}, status_code=503
        )
    return JSONResponse(content={"status": "ready"})


@main_router.get("/health")
async def health() -> Response:
    """
    Endpoint to check the health status of various components.

    This function verifies the health of the service discovery module and
    the engine stats scraper. If either component is down, it returns a
    503 response with the appropriate status message. If both components
    are healthy, it returns a 200 OK response.

    Returns:
        Response: A JSONResponse with status code 503 if a component is
        down, or a plain Response with status code 200 if all components
        are healthy.
    """

    failure = _component_failure(get_service_discovery())
    if failure is not None:
        return failure

    if get_dynamic_config_watcher() is not None:
        dynamic_config = get_dynamic_config_watcher().get_current_config()
        return JSONResponse(
            content={
                "status": "healthy",
                "dynamic_config": json.loads(dynamic_config.to_json_str()),
            },
            status_code=200,
        )
    else:
        return JSONResponse(content={"status": "healthy"}, status_code=200)


@main_router.post("/v1/audio/transcriptions")
async def route_v1_audio_transcriptions(
    request: Request, background_tasks: BackgroundTasks
):
    """Handles audio transcription requests."""
    return await route_general_transcriptions(
        request, "/v1/audio/transcriptions", background_tasks
    )


@main_router.post("/v1/responses")
async def route_v1_responses(request: Request, background_tasks: BackgroundTasks):
    return await route_general_request(request, "/v1/responses", background_tasks)


@main_router.post("/v1/audio/speech")
async def route_v1_audio_speech(request: Request, background_tasks: BackgroundTasks):
    return await route_general_request(request, "/v1/audio/speech", background_tasks)


@main_router.post("/v1/audio/translations")
async def route_v1_audio_translations(
    request: Request, background_tasks: BackgroundTasks
):
    return await route_multipart_request(
        request, "/v1/audio/translations", background_tasks
    )


@main_router.get("/v1/audio/voices")
async def route_v1_audio_voices(request: Request, background_tasks: BackgroundTasks):
    return await route_general_request(request, "/v1/audio/voices", background_tasks)


@main_router.post("/v1/images/generations")
async def route_v1_images_generations(
    request: Request, background_tasks: BackgroundTasks
):
    return await route_general_request(
        request, "/v1/images/generations", background_tasks
    )


@main_router.post("/v1/images/edits")
async def route_v1_images_edit(request: Request, background_tasks: BackgroundTasks):
    return await route_multipart_request(request, "/v1/images/edits", background_tasks)


@main_router.post("/v1/messages")
async def route_anthropic_messages(request: Request, background_tasks: BackgroundTasks):
    return await route_general_request(request, "/v1/messages", background_tasks)
