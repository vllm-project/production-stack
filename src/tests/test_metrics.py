from vllm_router.services.metrics_service import request_latency_seconds


def test_long_requests_fall_into_distinct_latency_buckets():
    latency = request_latency_seconds.labels(
        server="http://long-request-engine:8000", model="test-model", status="success"
    )

    def tail_counts():
        return {
            float(sample.labels["le"]): sample.value
            for sample in latency.collect()[0].samples
            if sample.name.endswith("_bucket") and float(sample.labels["le"]) >= 120
        }

    before = tail_counts()
    for seconds in (180, 600, 7200, 9000):
        latency.observe(seconds)

    assert {bound: count - before[bound] for bound, count in tail_counts().items()} == {
        120: 0,
        240: 1,
        480: 1,
        960: 2,
        1920: 2,
        7680: 3,
        float("inf"): 4,
    }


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
