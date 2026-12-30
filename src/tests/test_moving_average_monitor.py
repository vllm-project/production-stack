import random

import pytest

from vllm_router.stats.request_stats import MovingAverageMonitor

WINDOW = 5.0


@pytest.mark.parametrize("int_values", [True, False])
def test_running_sum_matches_the_window(int_values):
    """The running sum equals a fresh sum of the values still in the window."""
    rng = random.Random(0)
    monitor = MovingAverageMonitor(WINDOW)
    now, window = 0.0, []
    for _ in range(5000):
        # Mostly dense traffic, sometimes a gap that empties the window.
        now += rng.uniform(0, 2 * WINDOW) if rng.random() < 0.02 else rng.random() / 10
        if rng.random() < 0.3:
            monitor.update_no_value(now)
        else:
            window.append((now, 1 if int_values else rng.uniform(0, 100)))
            monitor.update(*window[-1])
        window = [(t, v) for t, v in window if t >= now - WINDOW]
        values = [v for _, v in window]
        if int_values:
            assert monitor.get_sum() == len(values)  # QPS counts stay exact
        assert monitor.get_sum() == pytest.approx(sum(values))
        assert monitor.get_average() == pytest.approx(
            sum(values) / len(values) if values else -1
        )


def test_large_values_leave_no_residue_once_the_window_turned_over():
    monitor = MovingAverageMonitor(WINDOW)
    monitor.update(0.0, 1e17)
    monitor.update(1.0, 0.1)
    monitor.update_no_value(WINDOW + 0.5)
    assert monitor.get_sum() == 0.1
    monitor.update_no_value(2 * WINDOW)
    assert monitor.get_sum() == 0
    assert monitor.get_average() == -1
