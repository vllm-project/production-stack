"""Compare text logging with the former per-record Formatter construction.

Run from the repository root with the router's dependencies installed:
    PYTHONPATH=src python src/tests/perftest/benchmark_logging.py

Reports microseconds per call, not inference latency or end-to-end throughput.
The handler case includes LogRecord creation, formatting, writing to /dev/null,
and flushing. Trial order alternates to reduce bias from machine load/drift.
"""

import argparse
import json
import logging
import os
import platform
import statistics
import timeit

from vllm_router.log import CustomFormatter


class UncachedFormatter(CustomFormatter):
    """The implementation before formatter reuse."""

    def format(self, record):
        log_fmt = self.FORMATS.get(record.levelno)
        formatter = logging.Formatter(log_fmt)
        return formatter.format(record)


def measure(runners, iterations, repeats):
    samples = {name: [] for name in runners}
    for run in runners.values():
        for _ in range(1000):
            run()
    for trial in range(repeats):
        names = list(runners)
        if trial % 2:
            names.reverse()
        for name in names:
            samples[name].append(
                timeit.timeit(runners[name], number=iterations) * 1e6 / iterations
            )
    medians = {name: statistics.median(times) for name, times in samples.items()}
    return {
        "samples_us": samples,
        "median_us": medians,
        "latency_reduction_percent": 100
        * (1 - medians["cached"] / medians["uncached"]),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iterations", type=int, default=50000)
    parser.add_argument("--repeats", type=int, default=10)
    args = parser.parse_args()
    if args.iterations <= 0 or args.repeats <= 0:
        parser.error("iterations and repeats must be positive")

    message = "Routing request %s to %s"
    message_args = ("request-1", "http://engine:8000")
    record = logging.LogRecord(
        "router", logging.INFO, "router.py", 42, message, message_args, None
    )
    formatters = {"uncached": UncachedFormatter(), "cached": CustomFormatter()}
    assert formatters["uncached"].format(record) == formatters["cached"].format(record)
    results = {"python": platform.python_version(), **vars(args)}
    results["format_only"] = measure(
        {name: lambda f=f: f.format(record) for name, f in formatters.items()},
        args.iterations,
        args.repeats,
    )
    with open(os.devnull, "w") as stream:
        loggers = {}
        for name, formatter in formatters.items():
            logger = logging.Logger("router", logging.INFO)
            handler = logging.StreamHandler(stream)
            handler.setFormatter(formatter)
            logger.addHandler(handler)
            loggers[name] = logger
        try:
            results["stream_handler"] = measure(
                {
                    name: lambda logger=logger: logger.info(message, *message_args)
                    for name, logger in loggers.items()
                },
                args.iterations,
                args.repeats,
            )
        finally:
            for logger in loggers.values():
                for handler in logger.handlers:
                    handler.close()
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
