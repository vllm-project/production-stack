"""CPU prefix-routing timings; no HTTP server, model, or GPU is involved.

Run on the base and proposed revisions with a fixed Python hash seed:
PYTHONHASHSEED=0 PYTHONPATH=src python src/tests/perftest/benchmark_prefix_lookup.py

Historical endpoints can include old workers or workers for other models. Only
the currently eligible pool should be returned, regardless of history size.
"""

import asyncio
import gc
import json
import platform
import statistics
import time
import tracemalloc

from fastapi import Request

from vllm_router.routers.routing_logic import (
    PrefixAwareRouter,
    cleanup_routing_logic,
)
from vllm_router.service_discovery import EndpointInfo


async def measure(operation):
    for _ in range(10):
        await operation()
    samples = []
    for _ in range(7):
        start = time.perf_counter_ns()
        for _ in range(30):
            await operation()
        samples.append((time.perf_counter_ns() - start) / 30 / 1000)

    # Measure allocation separately so tracing does not affect timings.
    gc.collect()
    tracemalloc.start()
    await operation()
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return {
        "median_us": statistics.median(samples),
        "samples_us": samples,
        "peak_bytes": peak,
    }


async def main():
    print(json.dumps({"python": platform.python_version()}))
    for chars in (4096, 32768):
        prompt = "x" * chars
        for historical, eligible in ((8, 8), (64, 8), (512, 8), (4096, 8), (512, 512)):
            cleanup_routing_logic()
            router = PrefixAwareRouter(prefix_min_match_length=128)
            urls = [f"http://worker-{i}" for i in range(historical)]
            for url in urls:
                await router.hashtrie.insert(prompt, url)
            available = set(urls[:eligible])
            endpoints = [
                EndpointInfo(
                    url=url,
                    model_names=["model"],
                    Id=url,
                    added_timestamp=0.0,
                    model_label="model",
                    sleep=False,
                )
                for url in urls[:eligible]
            ]
            request = Request({"type": "http", "headers": []})
            body = {"model": "model", "prompt": prompt}

            async def lookup():
                return await router.hashtrie.longest_prefix_match(prompt, available)

            async def route():
                return await router.route_request(endpoints, {}, {}, request, body)

            assert await lookup() == (chars, available)
            assert await route() in available
            for name, operation in (("lookup", lookup), ("route_request", route)):
                print(
                    json.dumps(
                        {
                            "chars": chars,
                            "historical_endpoints": historical,
                            "eligible_endpoints": eligible,
                            "operation": name,
                            **await measure(operation),
                        }
                    ),
                    flush=True,
                )


if __name__ == "__main__":
    asyncio.run(main())
