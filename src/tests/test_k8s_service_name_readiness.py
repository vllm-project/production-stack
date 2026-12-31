"""Service-name discovery must follow Endpoints readiness, not only Service events.

A Service object does not change when the pods behind it become ready or
unready, so the Service watch delivers no event for those transitions.
Readiness is read from the Endpoints object, which is only consulted when a
Service event arrives.

The real __init__ loads a kubeconfig and starts a watcher thread, so the
instance is built with __new__ and the watcher is driven by the test.
"""

import threading
import time
from unittest.mock import MagicMock

from vllm_router.service_discovery import K8sServiceNameServiceDiscovery


def _service(name):
    svc = MagicMock()
    svc.metadata.name = name
    svc.spec.selector = {"model": "m"}
    return svc


class _Cluster:
    def __init__(self):
        self.ready = {}
        self.services = {}
        self.events = []
        self.lock = threading.Lock()

    def push(self, event_type, name):
        with self.lock:
            self.events.append((event_type, name))

    def stream(self, *args, **kwargs):
        # Replay like a watch that stays connected: yield queued events, then
        # block until the discovery is stopped.
        while discovery_running[0]:
            with self.lock:
                pending, self.events = self.events, []
            for event_type, name in pending:
                yield {"type": event_type, "object": self.services[name]}
            time.sleep(0.01)


discovery_running = [True]


def _make(cluster):
    d = K8sServiceNameServiceDiscovery.__new__(K8sServiceNameServiceDiscovery)
    d.namespace = "test-ns"
    d.port = "8000"
    d.label_selector = None
    d.available_engines = {}
    d.available_engines_lock = threading.Lock()
    d.watcher_timeout_seconds = 0
    d.health_check_timeout_seconds = 1
    d.running = True
    d.k8s_api = MagicMock()
    d.k8s_watcher = MagicMock()
    d.k8s_watcher.stream = cluster.stream
    d._check_service_ready = lambda name, ns: cluster.ready.get(name, False)
    d._get_model_names = lambda name: ["m"]
    d._get_model_info = lambda name: {}
    d._get_model_label = lambda svc: "m"
    d._check_engine_sleep_mode = lambda name: False
    # Present only with the fix; harmless on main.
    d.known_services = {}
    d.known_services_lock = threading.Lock()
    d.readiness_refresh_interval = 0.2
    return d


def _run(d):
    t = threading.Thread(target=d._watch_engines, daemon=True)
    t.start()
    refresh = getattr(d, "_refresh_service_readiness", None)
    if refresh is not None:
        threading.Thread(target=refresh, daemon=True).start()
    return t


def _wait(pred, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.02)
    return pred()


def _stop(d, t):
    d.running = False
    discovery_running[0] = False
    t.join(timeout=2)


def test_service_not_ready_when_first_seen_is_added_once_ready():
    discovery_running[0] = True
    c = _Cluster()
    c.services["svc-a"] = _service("svc-a")
    c.ready["svc-a"] = False
    d = _make(c)
    t = _run(d)
    try:
        c.push("ADDED", "svc-a")
        time.sleep(0.3)
        assert "svc-a" not in d.available_engines
        # Pods behind the Service become ready. The Service itself is unchanged,
        # so the Service watch delivers nothing.
        c.ready["svc-a"] = True
        assert _wait(
            lambda: "svc-a" in d.available_engines
        ), "service became ready but was never added"
    finally:
        _stop(d, t)


def test_service_whose_pods_disappear_is_removed():
    discovery_running[0] = True
    c = _Cluster()
    c.services["svc-b"] = _service("svc-b")
    c.ready["svc-b"] = True
    d = _make(c)
    t = _run(d)
    try:
        c.push("ADDED", "svc-b")
        assert _wait(lambda: "svc-b" in d.available_engines)
        # All pods behind the Service go away; the Service object is unchanged.
        c.ready["svc-b"] = False
        assert _wait(
            lambda: "svc-b" not in d.available_engines
        ), "service lost all ready pods but is still routed"
    finally:
        _stop(d, t)
