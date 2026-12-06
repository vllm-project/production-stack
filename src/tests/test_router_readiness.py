from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from vllm_router.external_providers.models import (
    ExternalModelConfig,
    ExternalProviderConfig,
)
from vllm_router.external_providers.registry import ExternalProviderManager
from vllm_router.routers.main_router import main_router
from vllm_router.routers.routing_logic import (
    DisaggregatedPrefillOrchestratedRouter,
    DisaggregatedPrefillRouter,
)
from vllm_router.service_discovery import StaticServiceDiscovery


@pytest.fixture
def probe(monkeypatch):
    app = FastAPI()
    app.include_router(main_router)
    app.state.router = Mock()
    discovery = StaticServiceDiscovery(
        app, ["http://a", "http://b"], ["m", "m"], model_labels=["prefill", "decode"]
    )
    stats = Mock()
    stats.get_health.return_value = True
    prefix = "vllm_router.routers.main_router"
    monkeypatch.setattr(f"{prefix}.get_service_discovery", lambda: discovery)
    monkeypatch.setattr(f"{prefix}.get_engine_stats_scraper", lambda: stats)
    monkeypatch.setattr(f"{prefix}.get_dynamic_config_watcher", lambda: None)
    with TestClient(app) as client:
        yield client, discovery, stats


def test_static_outage_and_recovery(probe):
    client, discovery, _ = probe
    assert client.get("/ready").status_code == 200
    discovery.unhealthy_endpoint_hashes = [
        discovery.get_model_endpoint_hash(url, "m") for url in discovery.urls
    ]
    assert client.get("/ready").status_code == 503
    assert client.get("/health").json() == {"status": "healthy"}
    discovery.unhealthy_endpoint_hashes.pop()
    assert client.get("/ready").status_code == 200


def test_sleeping_and_modelless_endpoints(probe, monkeypatch):
    client, discovery, _ = probe
    endpoints = discovery.get_endpoint_info()
    endpoints[0].sleep = True
    endpoints[1].model_names = []
    monkeypatch.setattr(discovery, "get_endpoint_info", lambda: endpoints)
    assert client.get("/ready").status_code == 503
    endpoints[0].sleep = False
    assert client.get("/ready").status_code == 200


def test_external_only(probe, monkeypatch):
    client, discovery, _ = probe
    monkeypatch.setattr(discovery, "get_endpoint_info", lambda: [])
    registry = ExternalProviderManager()
    client.app.state.external_provider_registry = registry
    assert client.get("/ready").status_code == 503
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    registry.register(
        ExternalProviderConfig(
            name="remote",
            type="openai",
            api_base="https://example.invalid",
            models=[ExternalModelConfig(id="external-model")],
        )
    )
    assert client.get("/ready").status_code == 200


@pytest.mark.parametrize("component", ["discovery", "stats"])
def test_unhealthy_component(probe, monkeypatch, component):
    client, discovery, stats = probe
    target = discovery if component == "discovery" else stats
    monkeypatch.setattr(target, "get_health", lambda: False)
    assert client.get("/health").status_code == 503
    assert client.get("/ready").status_code == 503


@pytest.mark.parametrize(
    "router_type", [DisaggregatedPrefillRouter, DisaggregatedPrefillOrchestratedRouter]
)
def test_disaggregated_requires_both_roles(probe, router_type):
    client, discovery, _ = probe
    router = Mock(spec=router_type)
    router.prefill_model_labels = ["prefill"]
    router.decode_model_labels = ["decode"]
    client.app.state.router = router
    assert client.get("/ready").status_code == 200
    for url in discovery.urls:
        discovery.unhealthy_endpoint_hashes = [
            discovery.get_model_endpoint_hash(url, "m")
        ]
        assert client.get("/ready").status_code == 503


def test_router_not_initialized(probe):
    client, _, _ = probe
    del client.app.state.router
    assert client.get("/ready").status_code == 503


def test_disaggregated_without_role_labels(probe):
    client, _, _ = probe
    router = Mock(spec=DisaggregatedPrefillRouter)
    router.prefill_model_labels = None
    router.decode_model_labels = ["decode"]
    client.app.state.router = router
    assert client.get("/ready").status_code == 503
