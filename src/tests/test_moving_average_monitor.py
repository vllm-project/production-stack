import pytest

from vllm_router.stats.request_stats import MovingAverageMonitor

WINDOW = 5.0


def test_sum_and_average_follow_the_window():
    monitor = MovingAverageMonitor(WINDOW)
    for timestamp, value in enumerate([1.5, 2.5, 3.0, 4.0]):
        monitor.update(float(timestamp), value)
    assert monitor.get_sum() == 11.0
    assert monitor.get_average() == 2.75

    monitor.update_no_value(5.5)  # 1.5 expires, three values stay
    assert monitor.get_sum() == 9.5
    assert monitor.get_average() == pytest.approx(9.5 / 3)

    monitor.update_no_value(20.0)
    assert monitor.get_sum() == 0
    assert monitor.get_average() == -1


def test_large_values_leave_no_residue_once_the_window_turned_over():
    monitor = MovingAverageMonitor(WINDOW)
    monitor.update(0.0, 1e17)
    monitor.update(1.0, 0.1)
    monitor.update_no_value(WINDOW + 0.5)
    assert monitor.get_sum() == 0.1
