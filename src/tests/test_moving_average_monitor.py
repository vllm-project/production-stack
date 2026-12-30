from vllm_router.stats.request_stats import MovingAverageMonitor


def test_sum_and_average_follow_the_window():
    monitor = MovingAverageMonitor(sliding_window_size=5.0)
    for timestamp, value in enumerate([1.5, 2.5, 3.0, 4.0]):
        monitor.update(float(timestamp), value)
    assert monitor.get_sum() == 11.0
    assert monitor.get_average() == 2.75

    monitor.update_no_value(5.5)  # 1.5 expires
    assert monitor.get_sum() == 9.5

    monitor.update(6.5, 5.0)  # 2.5 expires
    assert monitor.get_sum() == 12.0
    assert monitor.get_average() == 4.0

    monitor.update_no_value(20.0)
    assert monitor.get_sum() == 0
    assert monitor.get_average() == -1
