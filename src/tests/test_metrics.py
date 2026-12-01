import asyncio

import pytest
from prometheus_client import REGISTRY, generate_latest

from vllm_router.routers import metrics_router as metrics_module
from vllm_router.services.metrics_service import request_latency_seconds
from vllm_router.stats.engine_stats import EngineStats
from vllm_router.stats.request_stats import RequestStatsMonitor, SingletonMeta


def test_records_both_status_labels():
    request_latency_seconds.labels(
        server="http://test-engine:8000", model="test-model", status="success"
    ).observe(0.5)
    request_latency_seconds.labels(
        server="http://test-engine:8000", model="test-model", status="error"
    ).observe(30.0)

    statuses_seen = {
        s.labels.get("status")
        for metric in request_latency_seconds.collect()
        for s in metric.samples
        if s.name == "vllm:request_latency_seconds_bucket"
        and s.labels.get("server") == "http://test-engine:8000"
    }

    assert {"success", "error"} <= statuses_seen


@pytest.fixture
def _initialized_monitor():
    SingletonMeta._instances.pop(RequestStatsMonitor, None)
    RequestStatsMonitor(sliding_window_size=10)
    yield
    SingletonMeta._instances.pop(RequestStatsMonitor, None)


SWAPPED_SCRAPE = """# HELP vllm:num_requests_swapped Number of requests swapped to CPU memory.
# TYPE vllm:num_requests_swapped gauge
vllm:num_requests_swapped{engine="0",model_name="m"} 3.0
"""


def test_metrics_exports_engine_reported_swapped_requests(
    monkeypatch, _initialized_monitor
):
    # vllm:num_requests_swapped used to be fed from a router-side counter
    # that nothing ever incremented, so the series was constant 0 (#1236).
    # It must reflect the engine-reported value from the scrape instead.
    stats = EngineStats.from_vllm_scrape(SWAPPED_SCRAPE)

    class _ScrapeBacked:
        def get_engine_stats(self):
            return {"http://ep1:8000": stats}

    class _EmptyDiscovery:
        def get_endpoint_info(self):
            return []

    monkeypatch.setattr(
        metrics_module, "get_engine_stats_scraper", lambda: _ScrapeBacked()
    )
    monkeypatch.setattr(
        metrics_module, "get_service_discovery", lambda: _EmptyDiscovery()
    )

    asyncio.run(metrics_module.metrics())

    output = generate_latest(REGISTRY).decode()
    assert 'vllm:num_requests_swapped{server="http://ep1:8000"} 3.0' in output


def test_prefill_requests_help_documents_router_side_counting():
    # The gauge counts router-side requests awaiting their first response
    # byte (mostly non-streaming in flight), not engine prefill (#1236).
    output = generate_latest(REGISTRY).decode()
    help_lines = [
        line
        for line in output.splitlines()
        if line.startswith("# HELP vllm:num_prefill_requests")
    ]
    assert help_lines, "vllm:num_prefill_requests HELP line missing"
    assert "first response byte" in help_lines[0]
