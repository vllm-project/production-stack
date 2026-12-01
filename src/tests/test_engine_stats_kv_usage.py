from vllm_router.stats.engine_stats import EngineStats

SCRAPE = """# HELP vllm:num_requests_running Number of requests in model execution batches.
# TYPE vllm:num_requests_running gauge
vllm:num_requests_running{{engine="0",model_name="m"}} 3.0
# HELP {name} KV-cache usage. 1 means 100 percent usage.
# TYPE {name} gauge
{name}{{engine="0",model_name="m"}} 0.42
"""

SWAPPED_SCRAPE = """# HELP vllm:num_requests_swapped Number of requests swapped to CPU memory.
# TYPE vllm:num_requests_swapped gauge
vllm:num_requests_swapped{engine="0",model_name="m"} 2.0
"""


def test_kv_cache_usage_perc_is_read():
    stats = EngineStats.from_vllm_scrape(SCRAPE.format(name="vllm:kv_cache_usage_perc"))
    assert stats.gpu_cache_usage_perc == 0.42
    assert stats.num_running_requests == 3


def test_legacy_gpu_cache_usage_perc_is_still_read():
    stats = EngineStats.from_vllm_scrape(
        SCRAPE.format(name="vllm:gpu_cache_usage_perc")
    )
    assert stats.gpu_cache_usage_perc == 0.42


def test_num_requests_swapped_is_read():
    stats = EngineStats.from_vllm_scrape(SWAPPED_SCRAPE)
    assert stats.num_requests_swapped == 2
    # The scrape value is a float; the field contract is int.
    assert isinstance(stats.num_requests_swapped, int)


def test_num_requests_swapped_defaults_to_zero_when_absent():
    stats = EngineStats.from_vllm_scrape(SCRAPE.format(name="vllm:kv_cache_usage_perc"))
    assert stats.num_requests_swapped == 0
